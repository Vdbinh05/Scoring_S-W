"""Campaign 22 Task 22C TDD test suite:
- Owner-scoped My Question Bank CRUD (`GET/POST /api/v2/questions`, `GET/PATCH/DELETE /api/v2/questions/{id}`).
- Filtering (`source`, `skill`, `task`, `module`, `include_archived`, `q`, `limit`, `cursor`) & backward-compat default.
- Cross-field validation (Writing Academic/GT/Task2, Speaking Part 1/2/3 ordered items, Part 2 no subquestions,
  tags limit, per-user cap `max_custom_questions_per_user`, `Idempotency-Key` replay/409).
- Anti-BOLA (`404` for another user's questions/media), catalog read-only (`403 catalog_question_read_only`).
- Edit/reorder (preserving `question_item_id` + bumping `version_num`), archive/restore, delete leaving
  historical attempts, `prompt_snapshot`, and scoring evidence 100% intact.
- Media reference safety: visual asset reuse across 2 saved questions + 2 attempts with 1 disk blob;
  deleting saved question keeps visual asset & history; `DELETE /api/v2/writing/visual-assets/{id}` blocks `409`
  while referenced by an active queued/processing job and cleanly detaches once terminal.
- Privacy export (`metadata_only` + `custom_questions_count` + `custom_questions` including archived,
  422 on full media archive) and account erasure with simulated unlink failure -> `pending_cleanup` ->
  worker recovery leaves Owner B's questions and media 100% untouched.
"""
from __future__ import annotations

import io
import json
import socket
import struct
import uuid
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import PrivacyReceipt, SpeakingAudioArtifact, UserQuestion, WritingVisualAsset
from app.main import create_app
from app.security import sha256_hex
from app.worker import create_worker_from_settings
from sqlalchemy import select

from services.storage.image_guards import synthesize_minimal_png

SYNTH = "synthetic_input; not an accuracy measurement"
ORIGIN = "http://127.0.0.1:3000"


@pytest_asyncio.fixture(autouse=True)
async def _ban_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_connect = socket.socket.connect
    orig_socketpair = socket.socketpair
    allow_self_pipe = False

    def _safe_socketpair(*args: Any, **kwargs: Any) -> Any:
        nonlocal allow_self_pipe
        allow_self_pipe = True
        try:
            return orig_socketpair(*args, **kwargs)
        finally:
            allow_self_pipe = False

    def _deny_connect(self: socket.socket, address: Any) -> Any:
        if allow_self_pipe:
            return orig_connect(self, address)
        raise AssertionError(f"Outbound sockets forbidden in 22C tests: {address!r}")

    def _deny_create_connection(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Outbound sockets forbidden in 22C tests!")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


def _csrf_headers(csrf: str, *, idem_key: str | None = None) -> dict[str, str]:
    return {
        "X-CSRF-Token": csrf,
        "Idempotency-Key": idem_key or str(uuid.uuid4()),
        "Origin": ORIGIN,
    }


def _synth_wav(duration_ms: int = 1200, sample_rate: int = 16000) -> bytes:
    n_frames = max(1, int(sample_rate * duration_ms / 1000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)
    return buf.getvalue()


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    res = await client.post(
        "/api/v2/auth/login",
        json={"email": email, "password": password},
        headers={"X-CSRF-Token": pre},
    )
    assert res.status_code == 200, res.text
    return str(res.json()["csrf_token"])


# ==============================================================================
# 1. Owner-Scoped CRUD, Filters, Pagination, Anti-BOLA, Catalog Read-Only, Cap & Idempotency
# ==============================================================================


@pytest.mark.integration
async def test_c22_22c_question_bank_crud_filters_bola_catalog_cap_and_idempotency(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c22_22c_crud.sqlite3').as_posix()}"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "media",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        MAX_CUSTOM_QUESTIONS_PER_USER=6,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u_a = accounts["learner1@example.invalid"]
        u_b = accounts["learner2@example.invalid"]

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as client_a,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as client_b,
        ):
            csrf_a = await _login_v2(client_a, u_a["email"], u_a["password"])
            csrf_b = await _login_v2(client_b, u_b["email"], u_b["password"])

            # Verify the default catalog with its original response envelope.
            profile = client_a.headers.pop("X-SW-API-Profile")
            legacy_list = (await client_a.get("/api/v2/questions")).json()
            assert set(legacy_list) == {"items"}
            assert len(legacy_list["items"]) == 4
            client_a.headers["X-SW-API-Profile"] = profile

            # The extended catalog also contains four items before any saved questions exist.
            base_list = (await client_a.get("/api/v2/questions")).json()
            assert len(base_list["items"]) == 4
            assert all(item["source"] == "catalog" for item in base_list["items"])

            # Catalog PATCH/DELETE must return 403 catalog_question_read_only
            cat_id = base_list["items"][0]["question_id"]
            cat_patch = await client_a.patch(
                f"/api/v2/questions/{cat_id}",
                headers=_csrf_headers(csrf_a),
                json={"title": "Attempted Catalog Mutate"},
            )
            assert cat_patch.status_code == 403, cat_patch.text
            assert cat_patch.json()["error"]["code"] == "catalog_question_read_only"

            cat_del = await client_a.delete(
                f"/api/v2/questions/{cat_id}",
                headers={"X-CSRF-Token": csrf_a, "Origin": ORIGIN},
            )
            assert cat_del.status_code == 403, cat_del.text
            assert cat_del.json()["error"]["code"] == "catalog_question_read_only"

            # Upload visual owned by A
            png_bytes = synthesize_minimal_png(64, 48)
            up_a = await client_a.post(
                "/api/v2/writing/visual-assets",
                headers=_csrf_headers(csrf_a),
                files={"file": ("bar.png", png_bytes, "image/png")},
                data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
            )
            assert up_a.status_code == 201, up_a.text
            vis_a = str(up_a.json()["visual_asset_id"])

            # Owner B cannot create a custom question referencing Owner A's visual asset (404 anti-BOLA)
            bola_create = await client_b.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_b),
                json={
                    "title": "Stolen Visual Question",
                    "skill": "writing",
                    "task": "task1",
                    "module": "academic",
                    "prompt": f"[{SYNTH}] Summarise stolen visual.",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": vis_a,
                },
            )
            assert bola_create.status_code == 404, bola_create.text

            # Speaking Part 2 rejects ordered subquestions with 422 part2_cue_card_no_subquestions
            bad_p2 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Invalid Part 2",
                    "skill": "speaking",
                    "task": "part2",
                    "prompt": f"[{SYNTH}] Describe a memorable journey.",
                    "speaking_context": {
                        "questions": [{"position": 1, "text": "Subquestion 1"}],
                    },
                },
            )
            assert bad_p2.status_code == 422, bad_p2.text
            assert bad_p2.json()["error"]["code"] == "part2_cue_card_no_subquestions"

            # Create 6 custom questions for Owner A (Writing T1 Academic+visual, T1 GT, T2; Speaking P1, P2, P3)
            w_t1_acad_payload = {
                "title": "  Solar Bar Chart Custom ",
                "skill": "writing",
                "task": "task1",
                "module": "academic",
                "task_subtype": "academic_visual_report",
                "prompt": f"  [{SYNTH}] Summarise solar adoption across regions. ",
                "stimulus_source": "private_upload",
                "visual_asset_id": vis_a,
                "tags": ["solar", "bar_chart"],
            }
            r_w1 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a, idem_key="q-create-w1"),
                json=w_t1_acad_payload,
            )
            assert r_w1.status_code == 201, r_w1.text
            w1 = r_w1.json()
            assert w1["source"] == "custom"
            assert w1["prompt"] == w_t1_acad_payload["prompt"]
            assert w1["title"] == w_t1_acad_payload["title"]
            assert w1["visual_asset_id"] == vis_a
            assert w1["stimulus_kind"] == "bar_chart"
            assert w1["version_num"] == 1
            assert w1["is_archived"] is False

            # Idempotency replay unchanged -> exact same question_id; changed payload -> 409
            r_w1_replay = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a, idem_key="q-create-w1"),
                json=w_t1_acad_payload,
            )
            assert r_w1_replay.status_code == 201
            assert r_w1_replay.json()["question_id"] == w1["question_id"]

            r_w1_conflict = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a, idem_key="q-create-w1"),
                json={**w_t1_acad_payload, "title": "Changed Title"},
            )
            assert r_w1_conflict.status_code == 409

            # GT Task 1
            r_w_gt = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "GT Library Letter",
                    "skill": "writing",
                    "task": "task1",
                    "module": "general_training",
                    "prompt": f"[{SYNTH}] Write to the librarian about evening hours.",
                    "gt_letter_context": {
                        "purpose": "Request extended evening opening hours",
                        "required_bullets": ["Explain why", "Suggest hours", "Offer feedback"],
                        "expected_register": "semi_formal",
                    },
                    "tags": ["letter", "community"],
                },
            )
            assert r_w_gt.status_code == 201, r_w_gt.text

            # Writing Task 2
            r_w2 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Remote Work Essay",
                    "skill": "writing",
                    "task": "task2",
                    "module": "academic",
                    "prompt": f"[{SYNTH}] Discuss advantages and disadvantages of remote work.",
                    "tags": ["work", "essay"],
                },
            )
            assert r_w2.status_code == 201, r_w2.text

            # Speaking Part 1 ordered set (auto-generated question_item_id on item 2)
            r_s1 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Part 1 Hometown Set",
                    "skill": "speaking",
                    "task": "part1",
                    "prompt": f"[{SYNTH}] Hometown daily life questions.",
                    "speaking_context": {
                        "questions": [
                            {"question_item_id": "p1_q1", "position": 1, "text": "Where do you live now?"},
                            {"position": 2, "text": "What do you enjoy most about your neighborhood?"},
                        ]
                    },
                    "tags": ["hometown"],
                },
            )
            assert r_s1.status_code == 201, r_s1.text
            s1 = r_s1.json()
            assert len(s1["speaking_context"]["questions"]) == 2
            q1_id = s1["speaking_context"]["questions"][0]["question_item_id"]
            q2_id = s1["speaking_context"]["questions"][1]["question_item_id"]
            assert q1_id == "p1_q1"
            assert q2_id.startswith("q_") and len(q2_id) >= 6

            # Speaking Part 2 cue card
            r_s2 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Part 2 Book Cue Card",
                    "skill": "speaking",
                    "task": "part2",
                    "prompt": f"[{SYNTH}] Describe a book that influenced your thinking.",
                    "speaking_context": {
                        "cue_card_topic": "A book that shaped your perspective",
                        "cue_card_bullets": ["What it was", "When you read it", "Why it mattered"],
                        "preparation_seconds": 60,
                    },
                    "tags": ["books"],
                },
            )
            assert r_s2.status_code == 201, r_s2.text

            # Speaking Part 3 with topic_context + ordered questions
            r_s3 = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Part 3 Reading Habits",
                    "skill": "speaking",
                    "task": "part3",
                    "prompt": f"[{SYNTH}] Reading habits in digital society.",
                    "speaking_context": {
                        "topic_context": "Follow-up to Part 2 cue card on influential books",
                        "questions": [
                            {"question_item_id": "p3_q1", "position": 1, "text": "How have e-books changed reading habits?"},
                            {"question_item_id": "p3_q2", "position": 2, "text": "Should schools fund public libraries more?"},
                        ],
                    },
                    "tags": ["books", "society"],
                },
            )
            assert r_s3.status_code == 201, r_s3.text

            # 7th custom question hits MAX_CUSTOM_QUESTIONS_PER_USER=6 -> 422 custom_question_limit_reached
            r_cap = await client_a.post(
                "/api/v2/questions",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Over Cap",
                    "skill": "writing",
                    "task": "task2",
                    "module": "academic",
                    "prompt": f"[{SYNTH}] Should fail limit.",
                },
            )
            assert r_cap.status_code == 422, r_cap.text
            assert r_cap.json()["error"]["code"] == "custom_question_limit_reached"

            # Owner B sees ZERO of Owner A's custom questions & gets 404 on GET/PATCH/DELETE
            b_custom = (await client_b.get("/api/v2/questions", params={"source": "custom"})).json()
            assert b_custom["items"] == []
            assert (await client_b.get(f"/api/v2/questions/{w1['question_id']}")).status_code == 404
            assert (
                await client_b.patch(
                    f"/api/v2/questions/{w1['question_id']}",
                    headers=_csrf_headers(csrf_b),
                    json={"title": "B Hack"},
                )
            ).status_code == 404
            assert (
                await client_b.delete(
                    f"/api/v2/questions/{w1['question_id']}",
                    headers={"X-CSRF-Token": csrf_b, "Origin": ORIGIN},
                )
            ).status_code == 404

            # Filters: source, skill, task, module, q (title/prompt/tags), limit + cursor pagination
            only_custom = (await client_a.get("/api/v2/questions", params={"source": "custom"})).json()
            assert len(only_custom["items"]) == 6
            only_catalog = (await client_a.get("/api/v2/questions", params={"source": "catalog"})).json()
            assert len(only_catalog["items"]) == 4
            spk_p3 = (
                await client_a.get(
                    "/api/v2/questions",
                    params={"source": "custom", "skill": "speaking", "task": "part3"},
                )
            ).json()
            assert len(spk_p3["items"]) == 1 and spk_p3["items"][0]["question_id"] == r_s3.json()["question_id"]
            q_tag = (await client_a.get("/api/v2/questions", params={"source": "custom", "q": "BOOKS"})).json()
            assert len(q_tag["items"]) == 2
            gt_only = (
                await client_a.get(
                    "/api/v2/questions",
                    params={"source": "custom", "skill": "writing", "module": "general_training"},
                )
            ).json()
            assert len(gt_only["items"]) == 1

            # Cursor pagination over all 10 items (4 catalog + 6 custom) in pages of 3
            seen_ids: list[str] = []
            cur: str | None = None
            while True:
                params: dict[str, Any] = {"limit": 3}
                if cur is not None:
                    params["cursor"] = cur
                page = (await client_a.get("/api/v2/questions", params=params)).json()
                seen_ids.extend(it["question_id"] for it in page["items"])
                if not page["has_more"]:
                    assert page["next_cursor"] is None
                    break
                assert page["next_cursor"] is not None
                cur = page["next_cursor"]
            assert len(seen_ids) == 10 and len(set(seen_ids)) == 10

            # PATCH reorder + add new question + archive/restore preserves question_item_id and bumps version_num
            patched_s1 = await client_a.patch(
                f"/api/v2/questions/{s1['question_id']}",
                headers=_csrf_headers(csrf_a),
                json={
                    "title": "Part 1 Hometown Reordered",
                    "speaking_context": {
                        "questions": [
                            {"question_item_id": q2_id, "position": 1, "text": "What do you enjoy most about your neighborhood?"},
                            {"question_item_id": q1_id, "position": 2, "text": "Where do you live now?"},
                            {"position": 3, "text": "How long have you lived there?"},
                        ]
                    },
                    "is_archived": True,
                },
            )
            assert patched_s1.status_code == 200, patched_s1.text
            ps1 = patched_s1.json()
            assert ps1["version_num"] == 2
            assert ps1["is_archived"] is True and ps1["archived_at"] is not None
            assert [q["question_item_id"] for q in ps1["speaking_context"]["questions"][:2]] == [q2_id, q1_id]
            assert ps1["speaking_context"]["questions"][2]["question_item_id"].startswith("q_")

            # Archived question hidden by default, visible with include_archived=true
            active_custom = (await client_a.get("/api/v2/questions", params={"source": "custom"})).json()
            assert len(active_custom["items"]) == 5
            all_custom = (
                await client_a.get("/api/v2/questions", params={"source": "custom", "include_archived": "true"})
            ).json()
            assert len(all_custom["items"]) == 6

            # Restore archived question
            restored = await client_a.patch(
                f"/api/v2/questions/{s1['question_id']}",
                headers=_csrf_headers(csrf_a),
                json={"is_archived": False},
            )
            assert restored.status_code == 200
            assert restored.json()["version_num"] == 3
            assert restored.json()["is_archived"] is False and restored.json()["archived_at"] is None
    finally:
        await app.state.engine.dispose()


# ==============================================================================
# 2. Snapshot Immutability + Visual Reuse (Single Disk Blob) + Media Reference Safety
# ==============================================================================


@pytest.mark.integration
async def test_c22_22c_snapshot_immutability_media_reuse_and_active_job_delete_guard(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c22_22c_media.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
    )
    app = create_app(cfg)
    worker, w_eng = create_worker_from_settings(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u_a = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}
        ) as client_a:
            csrf_a = await _login_v2(client_a, u_a["email"], u_a["password"])

            # Upload 1 visual asset & verify exactly 1 file exists on disk
            png_bytes = synthesize_minimal_png(48, 36)
            up = await client_a.post(
                "/api/v2/writing/visual-assets",
                headers=_csrf_headers(csrf_a),
                files={"file": ("shared_chart.png", png_bytes, "image/png")},
                data={"metadata_json": json.dumps({"stimulus_kind": "line_graph"})},
            )
            assert up.status_code == 201, up.text
            vis_id = str(up.json()["visual_asset_id"])
            vis_sha = str(up.json()["sha256"])

            # Reuse same visual asset across 2 saved Writing questions (zero storage duplication!)
            q_w1 = (
                await client_a.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "title": "Shared Chart Q1",
                        "skill": "writing",
                        "task": "task1",
                        "module": "academic",
                        "prompt": f"[{SYNTH}] Version 1 prompt for shared chart Q1.",
                        "stimulus_source": "private_upload",
                        "visual_asset_id": vis_id,
                    },
                )
            ).json()
            q_w2 = (
                await client_a.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "title": "Shared Chart Q2",
                        "skill": "writing",
                        "task": "task1",
                        "module": "academic",
                        "prompt": f"[{SYNTH}] Prompt for shared chart Q2.",
                        "stimulus_source": "private_upload",
                        "visual_asset_id": vis_id,
                    },
                )
            ).json()
            visual_files = list((priv_dir / "visual").glob("vis_*"))
            assert len(visual_files) == 1, f"Expected 1 disk blob, found {visual_files}"

            # Practice Q1 & score it
            sub1 = (
                await client_a.post(
                    "/api/v2/writing/submissions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "module": "academic",
                        "task": "task1",
                        "task_subtype": "academic_visual_report",
                        "mode": "daily",
                        "custom_question_id": q_w1["question_id"],
                        "answer": f"[{SYNTH}] Overall, the line graph displays upward growth across both series.",
                        "consent": {"cloud_text": False, "cloud_image": False},
                    },
                )
            ).json()
            ass1 = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers=_csrf_headers(csrf_a),
                    json={"submission_id": sub1["submission_id"]},
                )
            ).json()
            assert (await worker.process_one()).final_state == "succeeded"

            # Practice Q2 and leave its assessment QUEUED -> DELETE visual asset MUST fail 409 visual_asset_in_use!
            sub2 = (
                await client_a.post(
                    "/api/v2/writing/submissions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "module": "academic",
                        "task": "task1",
                        "task_subtype": "academic_visual_report",
                        "mode": "daily",
                        "custom_question_id": q_w2["question_id"],
                        "answer": f"[{SYNTH}] Overall, the second report compares regional curves clearly.",
                        "consent": {"cloud_text": False, "cloud_image": False},
                    },
                )
            ).json()
            await client_a.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf_a),
                json={"submission_id": sub2["submission_id"]},
            )
            del_blocked = await client_a.delete(
                f"/api/v2/writing/visual-assets/{vis_id}",
                headers={"X-CSRF-Token": csrf_a, "Origin": ORIGIN},
            )
            assert del_blocked.status_code == 409, del_blocked.text
            assert del_blocked.json()["error"]["code"] == "visual_asset_in_use"
            assert visual_files[0].is_file()

            # Drain Q2 job, then edit/archive/delete Q1 -> visual asset AND Q2 AND Q1 history stay 100% intact!
            assert (await worker.process_one()).final_state == "succeeded"

            await client_a.patch(
                f"/api/v2/questions/{q_w1['question_id']}",
                headers=_csrf_headers(csrf_a),
                json={"title": "Edited Q1 Title", "prompt": f"[{SYNTH}] Mutated Q1 prompt.", "is_archived": True},
            )
            del_q1 = await client_a.delete(
                f"/api/v2/questions/{q_w1['question_id']}",
                headers={"X-CSRF-Token": csrf_a, "Origin": ORIGIN},
            )
            assert del_q1.status_code == 200, del_q1.text
            assert del_q1.json()["deleted"] is True

            # Visual asset still exists on disk and on Q2!
            assert (await client_a.get(f"/api/v2/writing/visual-assets/{vis_id}")).status_code == 200
            assert visual_files[0].is_file()
            assert (await client_a.get(f"/api/v2/questions/{q_w2['question_id']}")).json()["visual_asset_id"] == vis_id

            # Historical Q1 submission & assessment keep exact original prompt_snapshot & visual sha256!
            snap1 = (await client_a.get(f"/api/v2/submissions/{sub1['submission_id']}")).json()
            assert snap1["prompt"] == q_w1["prompt"]
            assert snap1["prompt_snapshot"]["title"] == "Shared Chart Q1"
            assert snap1["prompt_snapshot"]["visual_asset_sha256"] == vis_sha
            ass1_body = (await client_a.get(f"/api/v2/assessments/{ass1['assessment_id']}")).json()
            assert ass1_body["prompt_snapshot"]["prompt"] == q_w1["prompt"]
            assert ass1_body["prompt_snapshot"]["visual_asset_sha256"] == vis_sha

            # Create Speaking Part 1 saved question, submit single-question attempt, edit & delete question -> history intact!
            q_spk = (
                await client_a.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "title": "Speaking Hobbies Set",
                        "skill": "speaking",
                        "task": "part1",
                        "prompt": f"[{SYNTH}] Hobbies and weekends.",
                        "speaking_context": {
                            "questions": [
                                {"question_item_id": "hb_1", "position": 1, "text": "What hobbies do you enjoy on weekends?"},
                                {"question_item_id": "hb_2", "position": 2, "text": "Did you have different hobbies as a child?"},
                            ]
                        },
                    },
                )
            ).json()
            wav_bytes = _synth_wav(1200)
            aud = await client_a.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf_a),
                files={"file": ("hb1.wav", wav_bytes, "audio/wav")},
                data={
                    "part": "part1",
                    "source_recording": "synthetic_fixture",
                    "custom_question_id": q_spk["question_id"],
                    "question_item_id": "hb_1",
                },
            )
            assert aud.status_code == 201, aud.text
            aud_id = str(aud.json()["audio_artifact_id"])

            sub_spk = (
                await client_a.post(
                    "/api/v2/speaking/submissions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "task": "part1",
                        "assessment_scope": "single_question",
                        "custom_question_id": q_spk["question_id"],
                        "parts": [
                            {
                                "part": "part1",
                                "question_item_id": "hb_1",
                                "audio_artifact_id": aud_id,
                            }
                        ],
                        "consent": {"cloud_text": False, "cloud_audio": False},
                    },
                )
            ).json()
            ass_spk = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers=_csrf_headers(csrf_a),
                    json={"submission_id": sub_spk["submission_id"]},
                )
            ).json()
            assert (await worker.process_one()).final_state == "succeeded"

            # Edit & delete saved Speaking question -> audio binary + historical assessment remain 100% intact
            await client_a.patch(
                f"/api/v2/questions/{q_spk['question_id']}",
                headers=_csrf_headers(csrf_a),
                json={"title": "Renamed Hobbies", "is_archived": True},
            )
            assert (
                await client_a.delete(
                    f"/api/v2/questions/{q_spk['question_id']}",
                    headers={"X-CSRF-Token": csrf_a, "Origin": ORIGIN},
                )
            ).status_code == 200
            assert (await client_a.get(f"/api/v2/speaking/audio-artifacts/{aud_id}")).status_code == 200
            ass_spk_after = (await client_a.get(f"/api/v2/assessments/{ass_spk['assessment_id']}")).json()
            assert ass_spk_after["assessment_scope"] == "single_question"
            assert ass_spk_after["question_item_id"] == "hb_1"
            assert ass_spk_after["prompt_snapshot"]["title"] == "Speaking Hobbies Set"
            assert ass_spk_after["prompt_snapshot"]["prompt"] == "What hobbies do you enjoy on weekends?"
            assert ass_spk_after["overall_estimate"] is None

            # Now that all jobs are terminal, deleting vis_id succeeds and detaches Q2 cleanly
            del_vis_ok = await client_a.delete(
                f"/api/v2/writing/visual-assets/{vis_id}",
                headers={"X-CSRF-Token": csrf_a, "Origin": ORIGIN},
            )
            assert del_vis_ok.status_code == 200, del_vis_ok.text
            assert (await client_a.get(f"/api/v2/questions/{q_w2['question_id']}")).json()["visual_asset_id"] is None
    finally:
        await w_eng.dispose()
        await app.state.engine.dispose()


# ==============================================================================
# 3. Privacy Export (metadata_only + custom_questions) & Account Erasure Recovery
# ==============================================================================


@pytest.mark.integration
async def test_c22_22c_privacy_export_custom_questions_and_erasure_pending_cleanup_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c22_22c_priv.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_PRIVACY_SELF_SERVICE=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app = create_app(cfg)
    worker, w_eng = create_worker_from_settings(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u_a = accounts["learner1@example.invalid"]
        u_b = accounts["learner2@example.invalid"]

        png_bytes = synthesize_minimal_png(64, 48)
        wav_bytes = _synth_wav(1200)

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as client_a,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as client_b,
        ):
            csrf_a = await _login_v2(client_a, u_a["email"], u_a["password"])
            csrf_b = await _login_v2(client_b, u_b["email"], u_b["password"])

            # Owner A uploads visual + audio and creates 2 custom questions (1 active, 1 archived)
            v_a = (
                await client_a.post(
                    "/api/v2/writing/visual-assets",
                    headers=_csrf_headers(csrf_a),
                    files={"file": ("a.png", png_bytes, "image/png")},
                    data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
                )
            ).json()
            assert (
                await client_a.post(
                    "/api/v2/speaking/audio-artifacts",
                    headers=_csrf_headers(csrf_a),
                    files={"file": ("a.wav", wav_bytes, "audio/wav")},
                    data={"part": "part1", "source_recording": "synthetic_fixture"},
                )
            ).status_code == 201
            q_a1 = (
                await client_a.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "title": "A Active Custom Q",
                        "skill": "writing",
                        "task": "task1",
                        "module": "academic",
                        "prompt": f"[{SYNTH}] Owner A chart prompt.",
                        "stimulus_source": "private_upload",
                        "visual_asset_id": v_a["visual_asset_id"],
                    },
                )
            ).json()
            q_a2 = (
                await client_a.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_a),
                    json={
                        "title": "A Archived Custom Q",
                        "skill": "writing",
                        "task": "task2",
                        "module": "academic",
                        "prompt": f"[{SYNTH}] Owner A archived essay prompt.",
                    },
                )
            ).json()
            await client_a.patch(
                f"/api/v2/questions/{q_a2['question_id']}",
                headers=_csrf_headers(csrf_a),
                json={"is_archived": True},
            )

            # Owner B uploads visual and creates 1 custom question (MUST stay untouched after A's erasure!)
            v_b = (
                await client_b.post(
                    "/api/v2/writing/visual-assets",
                    headers=_csrf_headers(csrf_b),
                    files={"file": ("b.png", png_bytes, "image/png")},
                    data={"metadata_json": json.dumps({"stimulus_kind": "pie_chart"})},
                )
            ).json()
            q_b1 = (
                await client_b.post(
                    "/api/v2/questions",
                    headers=_csrf_headers(csrf_b),
                    json={
                        "title": "B Private Custom Q",
                        "skill": "writing",
                        "task": "task1",
                        "module": "academic",
                        "prompt": f"[{SYNTH}] Owner B chart prompt.",
                        "stimulus_source": "private_upload",
                        "visual_asset_id": v_b["visual_asset_id"],
                    },
                )
            ).json()

            # 3a. Privacy export for A includes both active & archived custom questions (zero cross-user leakage!)
            refuse_full = await client_a.post(
                "/api/v2/privacy/export?include_media=true",
                headers=_csrf_headers(csrf_a),
            )
            assert refuse_full.status_code == 422
            assert refuse_full.json()["error"]["code"] == "media_archive_export_unsupported"

            exp_res = await client_a.post(
                "/api/v2/privacy/export",
                headers=_csrf_headers(csrf_a),
            )
            assert exp_res.status_code == 200, exp_res.text
            assert exp_res.headers.get("x-privacy-export-scope") == "metadata_only"
            assert exp_res.headers.get("x-privacy-includes-media") == "false"
            assert exp_res.headers.get("x-privacy-full-media-archive-supported") == "false"
            exp_body = exp_res.json()
            assert exp_body["custom_questions_count"] == 2
            exported_qids = {q["question_id"] for q in exp_body["custom_questions"]}
            assert exported_qids == {q_a1["question_id"], q_a2["question_id"]}
            assert q_b1["question_id"] not in exported_qids
            assert all(q["created_at"].endswith("Z") or "+00:00" in q["created_at"] for q in exp_body["custom_questions"])

            async with app.state.session_factory() as db:
                exp_rec = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == exp_body["export_receipt_id"]))
                ).scalar_one()
                exp_det = json.loads(exp_rec.details_json)
                assert exp_det["export_scope"] == "metadata_only"
                assert exp_det["includes_uploaded_media"] is False
                assert exp_det["custom_questions_count"] == 2

            # 3b. Account erasure for A with simulated disk unlink failure -> pending_cleanup -> worker recovery
            async with app.state.session_factory() as db:
                a_vis = (
                    await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == u_a["user_id"]))
                ).scalar_one()
                a_aud = (
                    await db.execute(select(SpeakingAudioArtifact).where(SpeakingAudioArtifact.user_id == u_a["user_id"]))
                ).scalar_one()
                b_vis = (
                    await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == u_b["user_id"]))
                ).scalar_one()
            a_vis_path = (priv_dir / "visual" / a_vis.object_key).resolve()
            a_aud_path = (priv_dir / "audio" / a_aud.object_key).resolve()
            b_vis_path = (priv_dir / "visual" / b_vis.object_key).resolve()

            blocked = {a_vis_path, a_aud_path}
            orig_unlink = Path.unlink
            failing = True

            def _fail_unlink(self: Path, missing_ok: bool = False) -> None:
                if failing and self.resolve() in blocked:
                    raise PermissionError(f"Simulated lock on {self.name}")
                orig_unlink(self, missing_ok=missing_ok)

            monkeypatch.setattr(Path, "unlink", _fail_unlink)

            del_res = await client_a.post(
                "/api/v2/privacy/delete",
                headers=_csrf_headers(csrf_a),
                json={"current_password": u_a["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert del_res.status_code == 200, del_res.text
            del_body = del_res.json()
            assert del_body["status"] == "pending_cleanup"
            assert del_body["pending_storage_compensations"] == 2

            # A's UserQuestion DB rows are already erased immediately
            async with app.state.session_factory() as db:
                a_uqs = (
                    await db.execute(select(UserQuestion).where(UserQuestion.user_id == u_a["user_id"]))
                ).scalars().all()
                assert a_uqs == []
                del_rec = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == del_body["erasure_receipt_id"]))
                ).scalar_one()
                assert del_rec.status == "pending"
                assert del_rec.user_id_sha256 == sha256_hex(u_a["user_id"])

            # Storage recovers -> worker recovery unlinks A's files, marks completed, leaves B 100% untouched!
            failing = False
            sweep = await worker.reconcile_pending_privacy_deletions()
            assert sweep.completed_receipts >= 1
            assert sweep.unlinked_files == 2
            assert not a_vis_path.exists()
            assert not a_aud_path.exists()
            assert b_vis_path.is_file()

            # Owner B's custom question and visual asset are 100% intact!
            b_q_after = await client_b.get(f"/api/v2/questions/{q_b1['question_id']}")
            assert b_q_after.status_code == 200
            assert b_q_after.json()["visual_asset_id"] == v_b["visual_asset_id"]
            assert (await client_b.get(f"/api/v2/writing/visual-assets/{v_b['visual_asset_id']}")).status_code == 200
    finally:
        await w_eng.dispose()
        await app.state.engine.dispose()
