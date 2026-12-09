"""Campaign 21-LQ T13 (`C20-PRIV-01` P1) tests for durable privacy erasure pending receipt & recovery.

Uses strictly local SQLite and local tmp_path private storage (0 external sockets).

Verifies:
1. When media unlink fails (e.g., `PermissionError`), `POST /api/v2/privacy/delete` MUST NOT return
   `status="erased"`; it returns `status="pending_cleanup"` with a durable owner-scoped `PrivacyReceipt`
   (`receipt_kind="delete"`, `status="pending"`) storing typed pending targets (`kind`, `asset_id`,
   `object_key`, `path`, `owner_id_sha256`, `attempts`, `last_error`).
2. Durable worker recovery consumer (`reconcile_pending_privacy_deletions` / `reconcile_stale_leases`):
   - Keeps receipt `pending` with incremented `attempts` & `last_error` while storage still fails.
   - Once storage recovers (including after worker restart), unlinks ONLY the target owner's pending
     files (never touching another user's files or paths escaping storage root), marks the `delete`
     receipt and linked `media_delete_compensation` receipts `completed` with reconciled counts and
     timestamp, and subsequent sweeps are idempotent no-ops.
3. All-clear erasure (no unlink errors) continues returning `status="erased"` with receipt `completed`.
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
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import PrivacyReceipt, SpeakingAudioArtifact, WritingVisualAsset
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.security import sha256_hex
from sqlalchemy import select

from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.storage.image_guards import synthesize_minimal_png
from services.worker.runner import AssessmentWorker

ORIGIN = "http://127.0.0.1:3000"


@pytest.fixture(autouse=True)
def _block_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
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
        raise AssertionError(f"External sockets are forbidden in T13 tests (attempted {address!r}).")

    def _deny_create_connection(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"External sockets are forbidden in T13 tests (attempted {args!r}).")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


def _synth_wav(duration_ms: int = 1200, sample_rate: int = 16000) -> bytes:
    n_frames = max(1, int(sample_rate * duration_ms / 1000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)
    return buf.getvalue()


def _csrf_headers(csrf: str) -> dict[str, str]:
    return {
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(uuid.uuid4()),
        "Origin": ORIGIN,
    }


@pytest.mark.integration
async def test_c21_priv01_storage_unlink_failure_returns_pending_cleanup_and_recovers_idempotently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_priv01.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_PRIVACY_SELF_SERVICE=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        BYOK_MASTER_KEY_B64=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        u1 = next(u for u in users if u["email"] == "learner1@example.invalid")
        u2 = next(u for u in users if u["email"] == "learner2@example.invalid")

        png_bytes = synthesize_minimal_png(64, 48)
        wav_bytes = _synth_wav(1200)

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c1,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c2,
        ):
            # Log in learner1 and upload visual + audio assets
            csrf1_pre = (await c1.get("/api/v2/auth/csrf")).json()["csrf_token"]
            l1 = await c1.post(
                "/api/v2/auth/login",
                json={"email": u1["email"], "password": u1["password"]},
                headers={"X-CSRF-Token": csrf1_pre},
            )
            assert l1.status_code == 200, l1.text
            csrf1 = l1.json()["csrf_token"]

            v1 = await c1.post(
                "/api/v2/writing/visual-assets",
                headers=_csrf_headers(csrf1),
                files={"file": ("chart1.png", png_bytes, "image/png")},
                data={"metadata_json": json.dumps({"source": "user_upload"})},
            )
            assert v1.status_code == 201, v1.text
            a1 = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf1),
                files={"file": ("part1.wav", wav_bytes, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert a1.status_code == 201, a1.text

            # Log in learner2 and upload visual + audio assets (must remain untouched!)
            csrf2_pre = (await c2.get("/api/v2/auth/csrf")).json()["csrf_token"]
            l2 = await c2.post(
                "/api/v2/auth/login",
                json={"email": u2["email"], "password": u2["password"]},
                headers={"X-CSRF-Token": csrf2_pre},
            )
            assert l2.status_code == 200, l2.text
            csrf2 = l2.json()["csrf_token"]

            v2 = await c2.post(
                "/api/v2/writing/visual-assets",
                headers=_csrf_headers(csrf2),
                files={"file": ("chart2.png", png_bytes, "image/png")},
                data={"metadata_json": json.dumps({"source": "user_upload"})},
            )
            assert v2.status_code == 201, v2.text
            a2 = await c2.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf2),
                files={"file": ("part2.wav", wav_bytes, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert a2.status_code == 201, a2.text

            async with app.state.session_factory() as db:
                u1_vis = (
                    await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == u1["user_id"]))
                ).scalar_one()
                u1_aud = (
                    await db.execute(select(SpeakingAudioArtifact).where(SpeakingAudioArtifact.user_id == u1["user_id"]))
                ).scalar_one()
                u2_vis = (
                    await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == u2["user_id"]))
                ).scalar_one()
                u2_aud = (
                    await db.execute(select(SpeakingAudioArtifact).where(SpeakingAudioArtifact.user_id == u2["user_id"]))
                ).scalar_one()

            u1_vis_path = (priv_dir / "visual" / u1_vis.object_key).resolve()
            u1_aud_path = (priv_dir / "audio" / u1_aud.object_key).resolve()
            u2_vis_path = (priv_dir / "visual" / u2_vis.object_key).resolve()
            u2_aud_path = (priv_dir / "audio" / u2_aud.object_key).resolve()
            assert u1_vis_path.is_file() and u1_aud_path.is_file()
            assert u2_vis_path.is_file() and u2_aud_path.is_file()

            # Simulate storage unlink failure for learner1's files
            blocked_paths = {u1_vis_path, u1_aud_path}
            orig_unlink = Path.unlink
            storage_failing = True

            def _failing_unlink(self: Path, missing_ok: bool = False) -> None:
                if storage_failing and self.resolve() in blocked_paths:
                    raise PermissionError(f"Simulated locked storage on {self.name}")
                orig_unlink(self, missing_ok=missing_ok)

            monkeypatch.setattr(Path, "unlink", _failing_unlink)

            del_resp = await c1.post(
                "/api/v2/privacy/delete",
                headers=_csrf_headers(csrf1),
                json={"current_password": u1["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert del_resp.status_code == 200, del_resp.text
            del_body = del_resp.json()
            assert del_body["status"] == "pending_cleanup", del_body
            assert del_body["purged_private_artifacts"] == 0
            assert del_body["pending_storage_compensations"] == 2
            assert del_body["session_revoked"] is True

            # Session is revoked immediately even while storage cleanup is pending
            assert (await c1.get("/api/v2/auth/me")).status_code == 401
            assert u1_vis_path.is_file() and u1_aud_path.is_file()

            # Verify durable owner-scoped pending PrivacyReceipt
            u1_sha = sha256_hex(u1["user_id"])
            async with app.state.session_factory() as db:
                del_receipt = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == del_body["erasure_receipt_id"]))
                ).scalar_one()
                assert del_receipt.receipt_kind == "delete"
                assert del_receipt.status == "pending"
                assert del_receipt.user_id_sha256 == u1_sha
                details = json.loads(del_receipt.details_json)
                assert details["erasure_status"] == "pending_cleanup"
                assert len(details["pending_targets"]) == 2
                for t in details["pending_targets"]:
                    assert t["kind"] in {"visual_asset", "audio_artifact"}
                    assert t["asset_id"]
                    assert t["object_key"]
                    assert t["path"]
                    assert t["owner_id_sha256"] == u1_sha
                    assert t["attempts"] == 1
                    assert "PermissionError" in str(t["last_error"])

            # Worker sweep while storage is STILL failing -> stays pending, increments attempts
            worker_1 = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
                private_storage_dir=priv_dir,
            )
            sweep_fail = await worker_1.reconcile_pending_privacy_deletions()
            assert sweep_fail.checked_receipts >= 1
            assert sweep_fail.completed_receipts == 0
            assert sweep_fail.remaining_pending >= 1
            assert u1_vis_path.is_file() and u1_aud_path.is_file()

            async with app.state.session_factory() as db:
                del_receipt_retry = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == del_body["erasure_receipt_id"]))
                ).scalar_one()
                assert del_receipt_retry.status == "pending"
                d_retry = json.loads(del_receipt_retry.details_json)
                assert all(t["attempts"] >= 2 for t in d_retry["pending_targets"])
                assert all("PermissionError" in str(t["last_error"]) for t in d_retry["pending_targets"])

            # Storage recovers -> fresh restarted worker runs standard reconcile_stale_leases() sweep
            storage_failing = False
            worker_restarted = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
                private_storage_dir=priv_dir,
            )
            await worker_restarted.reconcile_stale_leases()

            # learner1's pending files are now unlinked; learner2's files are 100% untouched!
            assert not u1_vis_path.exists()
            assert not u1_aud_path.exists()
            assert u2_vis_path.is_file()
            assert u2_aud_path.is_file()

            async with app.state.session_factory() as db:
                del_done = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == del_body["erasure_receipt_id"]))
                ).scalar_one()
                assert del_done.status == "completed"
                d_done = json.loads(del_done.details_json)
                assert d_done["erasure_status"] == "erased"
                assert d_done["purged_private_artifacts"] == 2
                assert d_done["pending_storage_compensations"] == 0
                assert d_done.get("completed_at") is not None

                comp_rows = (
                    await db.execute(
                        select(PrivacyReceipt).where(
                            PrivacyReceipt.user_id_sha256 == u1_sha,
                            PrivacyReceipt.receipt_kind == "media_delete_compensation",
                        )
                    )
                ).scalars().all()
                assert len(comp_rows) == 2
                assert all(r.status == "completed" for r in comp_rows)

            # Subsequent sweep is a pure idempotent no-op
            sweep_idem = await worker_restarted.reconcile_pending_privacy_deletions()
            assert sweep_idem.checked_receipts == 0
            assert sweep_idem.unlinked_files == 0
            assert sweep_idem.remaining_pending == 0
            assert u2_vis_path.is_file() and u2_aud_path.is_file()
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_priv01_all_clear_erasure_and_cross_owner_path_guard(tmp_path: Path) -> None:
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_priv01_ok.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_PRIVACY_SELF_SERVICE=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        BYOK_MASTER_KEY_B64=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        u1 = next(u for u in users if u["email"] == "learner1@example.invalid")
        u2 = next(u for u in users if u["email"] == "learner2@example.invalid")

        png_bytes = synthesize_minimal_png(64, 48)
        outside_file = tmp_path / "outside_secret.txt"
        outside_file.write_text("must-not-delete", encoding="utf-8")

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c1,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as c2,
        ):
            csrf1 = (
                await c1.post(
                    "/api/v2/auth/login",
                    json={"email": u1["email"], "password": u1["password"]},
                    headers={"X-CSRF-Token": (await c1.get("/api/v2/auth/csrf")).json()["csrf_token"]},
                )
            ).json()["csrf_token"]
            csrf2 = (
                await c2.post(
                    "/api/v2/auth/login",
                    json={"email": u2["email"], "password": u2["password"]},
                    headers={"X-CSRF-Token": (await c2.get("/api/v2/auth/csrf")).json()["csrf_token"]},
                )
            ).json()["csrf_token"]

            assert (
                await c1.post(
                    "/api/v2/writing/visual-assets",
                    headers=_csrf_headers(csrf1),
                    files={"file": ("u1.png", png_bytes, "image/png")},
                    data={"metadata_json": json.dumps({"source": "user_upload"})},
                )
            ).status_code == 201
            assert (
                await c2.post(
                    "/api/v2/writing/visual-assets",
                    headers=_csrf_headers(csrf2),
                    files={"file": ("u2.png", png_bytes, "image/png")},
                    data={"metadata_json": json.dumps({"source": "user_upload"})},
                )
            ).status_code == 201

            async with app.state.session_factory() as db:
                u2_vis = (
                    await db.execute(select(WritingVisualAsset).where(WritingVisualAsset.user_id == u2["user_id"]))
                ).scalar_one()
            u2_vis_path = (priv_dir / "visual" / u2_vis.object_key).resolve()
            assert u2_vis_path.is_file()

            # 1. Positive control: all-clear erasure still returns status="erased" & completed receipt
            del_ok = await c1.post(
                "/api/v2/privacy/delete",
                headers=_csrf_headers(csrf1),
                json={"current_password": u1["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert del_ok.status_code == 200, del_ok.text
            body = del_ok.json()
            assert body["status"] == "erased"
            assert body["purged_private_artifacts"] == 1
            assert body["pending_storage_compensations"] == 0

            async with app.state.session_factory() as db:
                rec_ok = (
                    await db.execute(select(PrivacyReceipt).where(PrivacyReceipt.id == body["erasure_receipt_id"]))
                ).scalar_one()
                assert rec_ok.status == "completed"

                # 2. Adversarial pending receipt targeting another owner's asset & path traversal -> REFUSED
                bad_id = uuid7_str()
                db.add(
                    PrivacyReceipt(
                        id=bad_id,
                        user_id_sha256=sha256_hex(u1["user_id"]),
                        receipt_kind="delete",
                        status="pending",
                        details_json=json.dumps(
                            {
                                "erasure_status": "pending_cleanup",
                                "purged_private_artifacts": 0,
                                "pending_storage_compensations": 2,
                                "attempts": 1,
                                "pending_targets": [
                                    {
                                        "kind": "visual_asset",
                                        "storage_subdir": "visual",
                                        "object_key": u2_vis.object_key,
                                        "path": f"visual/{u2_vis.object_key}",
                                        "asset_id": u2_vis.id,
                                        "owner_id_sha256": sha256_hex(u1["user_id"]),
                                        "attempts": 1,
                                        "last_error": "simulated",
                                        "resolved": False,
                                    },
                                    {
                                        "kind": "visual_asset",
                                        "storage_subdir": "visual",
                                        "object_key": "../../outside_secret.txt",
                                        "path": "../../outside_secret.txt",
                                        "asset_id": "escape-attempt",
                                        "owner_id_sha256": sha256_hex(u1["user_id"]),
                                        "attempts": 1,
                                        "last_error": "simulated",
                                        "resolved": False,
                                    },
                                ],
                            }
                        ),
                        created_at=utc_now(),
                    )
                )
                await db.commit()

            worker = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
                private_storage_dir=priv_dir,
            )
            res = await worker.reconcile_pending_privacy_deletions()
            assert res.completed_receipts == 0
            assert res.unlinked_files == 0
            assert u2_vis_path.is_file(), "Cleanup consumer must NEVER unlink another user's active media!"
            assert outside_file.is_file(), "Cleanup consumer must NEVER escape configured private storage root!"
    finally:
        await app.state.engine.dispose()
