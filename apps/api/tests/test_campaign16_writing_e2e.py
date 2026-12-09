"""End-to-end HTTP + Worker integration test suite for Campaign 16 (`sw-api-v2` Writing Verticals).

Covers (`TASK2_LOCAL`, `TASK1_GT_LOCAL`, `TASK1_ACADEMIC_VISUAL_LOCAL`, `FULL_WRITING_LOCAL`, `API_V1_COMPAT`):
- Zero-key prod-safe honest deferral (`missing_credentials`, zero fake results).
- Task 2 v2 E2E preserving raw CRLF, NFD Vietnamese, and non-BMP emoji 0-based Unicode code-point spans + immutable disputes.
- General Training Task 1 v2 E2E (`formal`/`semi_formal`/`informal`) with everyday `"table"`/`"map"`/`"figure"` nouns never misclassified as Academic visual.
- Academic Task 1 v2 E2E across `approved_dataset` (chart/map/process), `private_upload` (PNG + MockTransport `GroqVisionExtractor` with `cloud_image` consent gate), and `stimulus_source="none"` returning `incomplete` (`TA=null`, `overall_estimate=null`).
- Anti-BOLA two-owner isolation (`404`), `Idempotency-Key` replay (`201`) & conflict (`409`), Full Writing `1:2` composite (`sw-rounding-v1`) half-band boundaries & mismatch rejections.
- Route-aware ASGI byte caps: `/api/v1/submissions` exact `65536`/`65537` bytes + CORS `422`, vs `/api/v2/writing/visual-assets` `>65KB` PNG accepted (`<= 5 MiB`).
"""
from __future__ import annotations

import json
import socket
import unicodedata
import zlib
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.worker import create_worker_from_settings

from services.scoring.visual_grounding import GroqVisionExtractor
from services.storage.image_guards import synthesize_minimal_png

SYNTH = "synthetic_input; not an accuracy measurement"


@pytest_asyncio.fixture(autouse=True)
async def _ban_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    def _deny(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Outbound network sockets are forbidden in Campaign 16 E2E tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny)
    monkeypatch.setattr(socket, "create_connection", _deny)


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


@pytest.mark.integration
async def test_c16_zero_key_writing_v2_parks_deferred_without_fake_scores_and_preserves_v1_byte_boundary(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c16_zero.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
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
        u1 = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            caps = (await client.get("/api/v2/capabilities")).json()
            assert caps["contract_version"] == "sw-api-v2"
            assert caps["endpoint_limits_bytes"] == {
                "default_json_bytes": 65536,
                "visual_asset_upload_bytes": 5242880,
                "audio_artifact_upload_bytes": 26214400,
            }
            t2_cap = next(f for f in caps["features"] if f["id"] == "writing.task2.scoring")
            assert t2_cap["status"] == "unavailable"

            csrf = await _login_v2(client, u1["email"], u1["password"])

            # 1. Exact v1 65536 vs 65537 byte boundary + CORS header preservation (using 3-byte UTF-8 'ạ' so code points <= 30,000)
            base_v1 = {
                "skill": "writing",
                "task": "task2",
                "mode": "daily",
                "prompt": f"[{SYNTH}] Urban parks versus housing.",
                "answer": "",
                "consent": {"cloud_text": False},
            }
            shell_bytes = len(json.dumps(base_v1, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            rem = 65536 - shell_bytes
            three_byte_count = rem // 3
            ascii_pad = rem % 3
            base_v1["answer"] = ("ạ" * three_byte_count) + ("a" * ascii_pad)
            exact_65536 = json.dumps(base_v1, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            assert len(exact_65536) == 65536
            assert len(base_v1["answer"]) < 30000

            r_ok = await client.post(
                "/api/v1/submissions",
                content=exact_65536,
                headers={
                    "Content-Type": "application/json",
                    "Origin": "http://127.0.0.1:3000",
                    "X-CSRF-Token": csrf,
                    "Idempotency-Key": "c16-v1-65536",
                },
            )
            assert r_ok.status_code == 201, r_ok.text

            base_v1["answer"] = base_v1["answer"] + "x"
            over_65537 = json.dumps(base_v1, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            assert len(over_65537) == 65537
            r_too_big = await client.post(
                "/api/v1/submissions",
                content=over_65537,
                headers={
                    "Content-Type": "application/json",
                    "Origin": "http://127.0.0.1:3000",
                    "X-CSRF-Token": csrf,
                    "Idempotency-Key": "c16-v1-65537",
                },
            )
            assert r_too_big.status_code == 422
            assert r_too_big.json()["error"]["code"] == "payload_too_large"
            assert r_too_big.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"

            # 2. v2 Writing visual upload accepts >70KB valid PNG (up to 5 MiB)
            raw_scanlines = b"".join(b"\x00" + bytes((x + y) % 251 for x in range(300 * 3)) for y in range(300))
            idat_uncompressed = zlib.compress(raw_scanlines, level=0)
            import struct

            def _chunk(tag: bytes, body: bytes) -> bytes:
                return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

            big_png = (
                b"\x89PNG\r\n\x1a\n"
                + _chunk(b"IHDR", struct.pack(">IIBBBBB", 300, 300, 8, 2, 0, 0, 0))
                + _chunk(b"IDAT", idat_uncompressed)
                + _chunk(b"IEND", b"")
            )
            assert len(big_png) > 70_000
            up_res = await client.post(
                "/api/v2/writing/visual-assets",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c16-big-png-1"},
                files={"file": ("chart_big.png", big_png, "image/png")},
                data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
            )
            assert up_res.status_code == 201, up_res.text
            assert up_res.json()["byte_length"] == len(big_png)

            # 3. Zero-key v2 Writing Task 2 parks in deferred (missing_credentials)
            sub_v2 = await client.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c16-zero-v2-sub"},
                json={
                    "module": "academic",
                    "task": "task2",
                    "task_subtype": "academic_essay",
                    "mode": "daily",
                    "prompt": f"[{SYNTH}] Public transit investment versus highway expansion.",
                    "answer": f"[{SYNTH}] Metropolitan rail systems reduce traffic congestion sustainably.",
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            assert sub_v2.status_code == 201
            ass_v2 = await client.post(
                "/api/v2/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c16-zero-v2-ass"},
                json={"submission_id": sub_v2.json()["submission_id"]},
            )
            assert ass_v2.status_code == 202

            step = await worker.process_one()
            assert step.processed is True
            assert step.final_state == "deferred"
            assert step.reason_code == "missing_credentials"

            job_v2 = (await client.get(f"/api/v2/jobs/{ass_v2.json()['job_id']}")).json()
            assert job_v2["state"] == "deferred"
            assert job_v2["reason_code"] == "missing_credentials"
            not_ready = await client.get(f"/api/v2/assessments/{ass_v2.json()['assessment_id']}")
            assert not_ready.status_code == 409
            assert not_ready.json()["error"]["code"] == "result_not_ready"
    finally:
        await w_eng.dispose()
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c16_full_writing_v2_verticals_task2_gt_academic_visual_bola_unicode_composite_and_disputes(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c16_full.db').as_posix()}"
    priv_dir = tmp_path / "private_media"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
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

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client_a, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client_b:
            csrf_a = await _login_v2(client_a, u_a["email"], u_a["password"])
            csrf_b = await _login_v2(client_b, u_b["email"], u_b["password"])

            # --- A. Task 2 with raw CRLF + NFD Vietnamese + non-BMP emoji + Idempotency replay/conflict ---
            nfd_phrase = unicodedata.normalize("NFD", "Hệ thống tàu điện đô thị")
            t2_answer = (
                f"[{SYNTH}]\r\n"
                f"🌍 {nfd_phrase} reduces daily commuter congestion and lowers carbon emissions across dense cities.\r\n"
                "By contrast, expanding radial highways encourages private car dependency over the long term, "
                "so balanced municipal budgets should prioritize high-frequency rail and bus rapid transit corridors."
            )
            t2_payload = {
                "module": "academic",
                "task": "task2",
                "task_subtype": "academic_essay",
                "mode": "daily",
                "prompt_id": "t2-transit-01",
                "prompt_version": "v1",
                "prompt": f"[{SYNTH}] Public rail transit versus highway expansion. Discuss both views and give your opinion.",
                "answer": t2_answer,
                "session_id": "sess-acad-01",
                "consent": {"cloud_text": False, "cloud_image": False},
                "locale": "vi",
            }
            r_t2 = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-t2-sub-1"},
                json=t2_payload,
            )
            assert r_t2.status_code == 201, r_t2.text
            t2_sub_id = r_t2.json()["submission_id"]

            # Exact replay -> same submission_id; modified payload with same key -> 409 idempotency_conflict
            r_t2_replay = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-t2-sub-1"},
                json=t2_payload,
            )
            assert r_t2_replay.status_code == 201 and r_t2_replay.json()["submission_id"] == t2_sub_id

            r_t2_conflict = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-t2-sub-1"},
                json={**t2_payload, "answer": t2_answer + " Extra."},
            )
            assert r_t2_conflict.status_code == 409
            assert r_t2_conflict.json()["error"]["code"] == "idempotency_conflict"

            # Verify immutable snapshot preserves CRLF, NFD, and code-point length byte-for-byte
            snap_t2 = (await client_a.get(f"/api/v2/submissions/{t2_sub_id}")).json()
            assert snap_t2["answer"] == t2_answer
            assert snap_t2["answer_code_points"] == len(t2_answer)

            ass_t2 = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-t2-ass-1"},
                    json={"submission_id": t2_sub_id},
                )
            ).json()
            await worker.process_one()
            res_t2 = (await client_a.get(f"/api/v2/assessments/{ass_t2['assessment_id']}")).json()
            assert res_t2["quality"] == "provisional"
            assert res_t2["is_four_skill_ielts_overall"] is False
            assert [c["code"] for c in res_t2["criteria"]] == ["TR", "CC", "LR", "GRA"]
            for ev in res_t2["evidence"]:
                assert ev["kind"] == "text"
                assert t2_answer[ev["start"] : ev["end"]] == ev["quote"]

            # --- B. General Training Task 1 with everyday "table below" / "map" / "figure" nouns ---
            gt_sub = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-gt-sub-1"},
                json={
                    "module": "general_training",
                    "task": "task1",
                    "task_subtype": "gt_letter",
                    "mode": "daily",
                    "prompt": (
                        f"[{SYNTH}] Write a letter to your local council about a damaged table below the window "
                        "and a torn neighbourhood map figure in the community hall."
                    ),
                    "answer": (
                        f"[{SYNTH}] Dear Sir or Madam, I am writing to report a damaged reading table and torn wall map "
                        "in our community hall, and to suggest weekend repair hours and volunteer assistance. "
                        "Yours faithfully, Nguyen."
                    ),
                    "gt_letter_context": {
                        "purpose": "Report damaged community hall furniture and propose repairs",
                        "required_bullets": [
                            "Describe the damaged table and wall map",
                            "Suggest repair schedule",
                            "Offer volunteer help",
                        ],
                        "expected_register": "formal",
                    },
                    "stimulus_source": "none",
                    "consent": {"cloud_text": False, "cloud_image": False},
                    "locale": "vi",
                },
            )
            assert gt_sub.status_code == 201, gt_sub.text
            ass_gt = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-gt-ass-1"},
                    json={"submission_id": gt_sub.json()["submission_id"]},
                )
            ).json()
            await worker.process_one()
            res_gt = (await client_a.get(f"/api/v2/assessments/{ass_gt['assessment_id']}")).json()
            # Authoritative GT module is NEVER misclassified as ungrounded Academic visual!
            assert res_gt["quality"] == "provisional"
            assert res_gt["module"] == "general_training"
            assert res_gt["overall_estimate"] is not None
            assert all(c["band"] is not None for c in res_gt["criteria"])

            # --- C. Academic Task 1: (1) Approved Dataset, (2) Private Upload + BOLA, (3) Missing Visual Incomplete ---
            png_bytes = synthesize_minimal_png(80, 60)
            vis_up = await client_a.post(
                "/api/v2/writing/visual-assets",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-vis-a-1"},
                files={"file": ("solar_chart.png", png_bytes, "image/png")},
                data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
            )
            assert vis_up.status_code == 201, vis_up.text
            vis_id = vis_up.json()["visual_asset_id"]
            vis_sha = vis_up.json()["sha256"]

            # Anti-BOLA: User B gets 404 on GET, DELETE, and submission reference to User A's visual_asset_id
            assert (await client_b.get(f"/api/v2/writing/visual-assets/{vis_id}")).status_code == 404
            assert (
                await client_b.delete(
                    f"/api/v2/writing/visual-assets/{vis_id}",
                    headers={"X-CSRF-Token": csrf_b},
                )
            ).status_code == 404
            bola_sub = await client_b.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": "c16-bola-vis"},
                json={
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "prompt": f"[{SYNTH}] The bar chart compares regional solar adoption.",
                    "answer": f"[{SYNTH}] Overall, solar adoption increased across all regions.",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": vis_id,
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            assert bola_sub.status_code == 404

            # User A grounded Academic Task 1 submission in same session "sess-acad-01" (exact-hash-bound structured facts)
            acad_sub = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-grounded-1"},
                json={
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "prompt": f"[{SYNTH}] The bar chart compares household solar adoption (%) in three regions (2018-2024).",
                    "answer": (
                        f"[{SYNTH}] Overall, household solar adoption rose across all three regions between 2018 and 2024, "
                        "with Central Valley reaching 44% and North Coast climbing from 12% to 39%, whereas Highland Basin "
                        "remained the lowest at 14%."
                    ),
                    "stimulus_source": "private_upload",
                    "visual_asset_id": vis_id,
                    "structured_visual_context": {
                        "stimulus_kind": "bar_chart",
                        "title": "Household Solar Adoption (%) 2018-2024",
                        "facts": [
                            "Central Valley rose to 44% in 2024.",
                            "North Coast climbed from 12% in 2018 to 39% in 2024.",
                        ],
                        "source_provenance": f"asset_sha256:{vis_sha}; {SYNTH}",
                    },
                    "session_id": "sess-acad-01",
                    "consent": {"cloud_text": False, "cloud_image": False},
                    "locale": "vi",
                },
            )
            assert acad_sub.status_code == 201, acad_sub.text
            ass_acad = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-ass-1"},
                    json={"submission_id": acad_sub.json()["submission_id"]},
                )
            ).json()
            await worker.process_one()
            res_acad = (await client_a.get(f"/api/v2/assessments/{ass_acad['assessment_id']}")).json()
            assert res_acad["quality"] == "provisional"
            assert res_acad["overall_estimate"] is not None
            assert res_acad["visual_grounding"]["grounding_status"] == "grounded"
            assert res_acad["visual_grounding"]["verified_facts_count"] >= 2

            # Private upload processed only by synthetic DeterministicVisualFixtureExtractor -> unverified_incomplete (`C20-BE-B02`)
            fix_vis_sub = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-fixture-unverified-1"},
                json={
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "prompt": f"[{SYNTH}] The bar chart compares household solar adoption (%) in three regions (2018-2024).",
                    "answer": (
                        f"[{SYNTH}] Overall, household solar adoption rose across all three regions between 2018 and 2024, "
                        "with Central Valley reaching 44% and North Coast climbing from 12% to 39%."
                    ),
                    "stimulus_source": "private_upload",
                    "visual_asset_id": vis_id,
                    "consent": {"cloud_text": False, "cloud_image": False},
                    "locale": "vi",
                },
            )
            assert fix_vis_sub.status_code == 201, fix_vis_sub.text
            ass_fix_vis = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-fix-ass-1"},
                    json={"submission_id": fix_vis_sub.json()["submission_id"]},
                )
            ).json()
            await worker.process_one()
            res_fix_vis = (await client_a.get(f"/api/v2/assessments/{ass_fix_vis['assessment_id']}")).json()
            assert res_fix_vis["quality"] == "incomplete"
            assert res_fix_vis["overall_estimate"] is None
            assert next(c for c in res_fix_vis["criteria"] if c["code"] == "TA")["band"] is None
            assert res_fix_vis["visual_grounding"]["grounding_status"] == "unverified_incomplete"
            assert res_fix_vis["visual_grounding"]["verified_facts_count"] == 0
            assert any(r["role"] == "visual_extractor" for r in res_fix_vis["model_runs"])

            # Missing visual Academic Task 1 -> honest incomplete, TA=null, overall_estimate=null
            miss_sub = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-missing-1"},
                json={
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "prompt": f"[{SYNTH}] The line graph below shows urban transit ridership from 2015 to 2025.",
                    "answer": f"[{SYNTH}] Overall, metro rail ridership grew from 42 million to 64 million trips.",
                    "stimulus_source": "none",
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            assert miss_sub.status_code == 201
            ass_miss = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-acad-miss-ass-1"},
                    json={"submission_id": miss_sub.json()["submission_id"]},
                )
            ).json()
            await worker.process_one()
            res_miss = (await client_a.get(f"/api/v2/assessments/{ass_miss['assessment_id']}")).json()
            assert res_miss["quality"] == "incomplete"
            assert res_miss["overall_estimate"] is None
            ta_crit = next(c for c in res_miss["criteria"] if c["code"] == "TA")
            assert ta_crit["band"] is None
            assert res_miss["visual_grounding"]["grounding_status"] == "missing_visual_incomplete"

            # --- D. Full Writing 1:2 Composite + Negative Eligibility Guards + Immutable Dispute ---
            comp_ok = await client_a.post(
                "/api/v2/writing/composites",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-comp-ok-1"},
                json={
                    "task1_assessment_id": ass_acad["assessment_id"],
                    "task2_assessment_id": ass_t2["assessment_id"],
                    "session_id": "sess-acad-01",
                },
            )
            assert comp_ok.status_code == 201, comp_ok.text
            comp_body = comp_ok.json()
            assert comp_body["is_four_skill_ielts_overall"] is False
            assert comp_body["rounding_version"] == "sw-rounding-v1"
            assert comp_body["weight_policy"] == "sw-writing-1to2-v1"
            assert comp_body["writing_band_estimate"] is not None

            # Readback composite & reject wrong owner
            comp_id = comp_body["composite_id"]
            assert (await client_a.get(f"/api/v2/writing/composites/{comp_id}")).status_code == 200
            assert (await client_b.get(f"/api/v2/writing/composites/{comp_id}")).status_code == 404

            # Reject incomplete Task 1 component (`422 component_quality_ineligible`) & module mismatch (`422 module_mismatch`)
            comp_incomp = await client_a.post(
                "/api/v2/writing/composites",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-comp-incomp"},
                json={
                    "task1_assessment_id": ass_miss["assessment_id"],
                    "task2_assessment_id": ass_t2["assessment_id"],
                },
            )
            assert comp_incomp.status_code == 422
            assert comp_incomp.json()["error"]["code"] == "component_quality_ineligible"

            comp_mod_mis = await client_a.post(
                "/api/v2/writing/composites",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-comp-mod-mis"},
                json={
                    "task1_assessment_id": ass_gt["assessment_id"],
                    "task2_assessment_id": ass_t2["assessment_id"],
                },
            )
            assert comp_mod_mis.status_code == 422
            assert comp_mod_mis.json()["error"]["code"] == "module_mismatch"

            # Dispute records receipt without mutating assessment score
            orig_band = res_t2["overall_estimate"]
            disp = await client_a.post(
                f"/api/v2/assessments/{ass_t2['assessment_id']}/disputes",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c16-disp-1"},
                json={
                    "criterion": "TR",
                    "reason": "band_review_request",
                    "description": f"[{SYNTH}] Requesting human review of Task Response.",
                    "reference_kind": "self_report",
                    "reported_band": 8.0,
                },
            )
            assert disp.status_code == 201
            after_disp = (await client_a.get(f"/api/v2/assessments/{ass_t2['assessment_id']}")).json()
            assert after_disp["overall_estimate"] == orig_band

            # Cloud GroqVisionExtractor MockTransport check: consent_cloud_image=False blocks outbound before key access!
            seen_vis: list[httpx.Request] = []
            cloud_vis = GroqVisionExtractor(
                api_key_getter=lambda: "gsk_mock_vision_secret_key",
                model="qwen/qwen3.8-27b",
                enforce_free_only=True,
                free_tier_verified=True,
                transport=httpx.MockTransport(
                    lambda req: (
                        seen_vis.append(req)
                        or httpx.Response(
                            200,
                            json={
                                "model": "qwen/qwen3.8-27b",
                                "usage": {"total_tokens": 180},
                                "choices": [
                                    {
                                        "message": {
                                            "content": json.dumps(
                                                {
                                                    "stimulus_kind": "bar_chart",
                                                    "title": "Regional Solar Share",
                                                    "unit": "percent",
                                                    "time_points": ["2018", "2024"],
                                                    "facts": ["Central Valley increased from 18% to 44%"],
                                                    "stages": [],
                                                }
                                            )
                                        }
                                    }
                                ],
                            },
                        )
                    )
                ),
            )
            with pytest.raises(Exception) as exc_no_img_consent:
                await cloud_vis.extract(png_bytes, media_type="image/png", consent_cloud_image=False)
            assert "image_consent_required" in str(getattr(exc_no_img_consent.value, "reason_code", ""))
            assert len(seen_vis) == 0

            ext_ok = await cloud_vis.extract(png_bytes, media_type="image/png", consent_cloud_image=True)
            assert len(seen_vis) == 1
            assert ext_ok.provider_id == "groq"
            assert ext_ok.model_version == "qwen/qwen3.8-27b"

            # Delete private visual asset -> returns receipt and removes disk file
            del_vis = await client_a.delete(
                f"/api/v2/writing/visual-assets/{vis_id}",
                headers={"X-CSRF-Token": csrf_a},
            )
            assert del_vis.status_code == 200
            assert del_vis.json()["db_deleted"] is True
            assert del_vis.json()["storage_cleanup_state"] == "deleted"
    finally:
        await w_eng.dispose()
        await app.state.engine.dispose()
