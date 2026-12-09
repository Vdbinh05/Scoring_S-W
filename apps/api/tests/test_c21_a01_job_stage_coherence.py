"""Campaign 21-LQ T15 (`C20-A-01` P2) tests for atomic terminal/deferred job stage & substage coherence.

Uses strictly local SQLite (0 external sockets).

Verifies:
1. BYOK disconnect cancelling queued/deferred jobs atomically sets `pipeline_stage="terminal"`,
   coherent terminal substages (`asr_status`/`pa_status` never left `"pending"`/`"running"`),
   and stamps `OutboxEvent.dispatched_at`.
2. Stale lease reaper (`reconcile_stale_leases`):
   - Final-attempt expiry (`state="failed"`, `reason_code="lease_expired_max_attempts"`) atomically
     sets `pipeline_stage="terminal"`, coherent terminal substages, and stamps outbox.
   - Expired processing job with disconnected BYOK (`state="cancelled"`, `reason_code="byok_disconnected"`)
     atomically sets `pipeline_stage="terminal"`, coherent terminal substages, and stamps outbox.
   - Recoverable expiry (`state="deferred"`, `reason_code="lease_expired_reconciled"`) sets
     `pipeline_stage="queued"` (NOT stale `"rubric_scoring"`), coherent deferred substages, and
     resets `OutboxEvent.dispatched_at=None` for the next retry attempt.
3. Route DTO serializer (`_job_v2_dto` / `GET /api/v2/jobs/{job_id}`) also normalizes legacy
   terminal rows so `succeeded`/`failed`/`cancelled` never expose an active progress stage or
   `"pending"`/`"running"` substages.
"""
from __future__ import annotations

import base64
import socket
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentJob, OutboxEvent, Submission
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.security import sha256_hex
from sqlalchemy import select

from services.byok.vault import ByokVaultService
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.worker.runner import AssessmentWorker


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
        raise AssertionError(f"External sockets are forbidden in T15 tests (attempted {address!r}).")

    def _deny_create_connection(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"External sockets are forbidden in T15 tests (attempted {args!r}).")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


async def _seed_job(
    session_factory: Any,
    *,
    user_id: str,
    skill: str,
    task: str,
    state: str,
    pipeline_stage: str,
    asr_status: str,
    pa_status: str,
    attempt_count: int = 0,
    max_attempts: int = 3,
    byok_connection_id: str | None = None,
    lease_owner: str | None = None,
    lease_expires_at: Any = None,
    outbox_dispatched_at: Any = None,
) -> str:
    now = utc_now()
    sub_id = uuid7_str()
    ass_id = uuid7_str()
    job_id = uuid7_str()
    ans = "[synthetic_input] Sample learner answer text."
    async with session_factory() as db:
        db.add(
            Submission(
                id=sub_id,
                user_id=user_id,
                skill=skill,
                task=task,
                mode="daily",
                prompt="[synthetic_input] Prompt text.",
                answer=ans,
                answer_sha256=sha256_hex(ans),
                answer_code_points=len(ans),
                consent_cloud_text=False,
                consent_cloud_image=False,
                consent_cloud_audio=False,
                locale="en",
                created_at=now,
            )
        )
        await db.flush()
        db.add(
            Assessment(
                id=ass_id,
                submission_id=sub_id,
                user_id=user_id,
                is_materialized=False,
                created_at=now,
            )
        )
        await db.flush()
        db.add(
            AssessmentJob(
                id=job_id,
                assessment_id=ass_id,
                user_id=user_id,
                byok_connection_id=byok_connection_id,
                state=state,
                pipeline_stage=pipeline_stage,
                asr_status=asr_status,
                pa_status=pa_status,
                attempt_count=attempt_count,
                max_attempts=max_attempts,
                lease_owner=lease_owner,
                lease_expires_at=lease_expires_at,
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            OutboxEvent(
                job_id=job_id,
                event_type="assessment.requested",
                payload_json="{}",
                dispatched_at=outbox_dispatched_at,
                created_at=now,
            )
        )
        await db.commit()
    return job_id


@pytest.mark.integration
async def test_c21_a01_byok_disconnect_reconcile_stale_leases_and_legacy_dto_coherence(
    tmp_path: Path,
) -> None:
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_a01.sqlite3').as_posix()}"
    master_key = b"c21-a01-synthetic-master-32bytes"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=tmp_path / "media",
        BYOK_MASTER_KEY_B64=base64.b64encode(master_key).decode("ascii"),
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        u1 = next(u for u in users if u["email"] == "learner1@example.invalid")
        uid = u1["user_id"]

        vault = ByokVaultService(master_key_bytes=master_key)
        async with app.state.session_factory() as db:
            byok_view = await vault.store_azure_connection(
                db,
                user_id=uid,
                region="southeastasia",
                resource_slug="c21-a01-f0",
                endpoint_url="https://southeastasia.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1",
                plaintext_api_key="synthetic_azure_key_c21_a01_0001",
            )
            await db.commit()
        byok_id = byok_view.connection_id

        t_now = utc_now()
        t_expired = t_now - timedelta(seconds=60)

        # 1. Queued writing job & deferred speaking job attached to BYOK
        j_queued_wr = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="writing",
            task="task2",
            state="queued",
            pipeline_stage="queued",
            asr_status="not_applicable",
            pa_status="not_applicable",
            byok_connection_id=byok_id,
        )
        j_def_spk = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="speaking",
            task="part1",
            state="deferred",
            pipeline_stage="queued",
            asr_status="pending",
            pa_status="pending",
            byok_connection_id=byok_id,
        )
        # Processing speaking job attached to BYOK whose lease is expired
        j_proc_byok = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="speaking",
            task="part1",
            state="processing",
            pipeline_stage="asr_transcribing",
            asr_status="pending",
            pa_status="pending",
            attempt_count=1,
            max_attempts=3,
            byok_connection_id=byok_id,
            lease_owner="dead-worker-byok:nonce1",
            lease_expires_at=t_expired,
            outbox_dispatched_at=t_expired,
        )

        # Disconnect BYOK -> cancels queued/deferred jobs atomically with pipeline_stage="terminal"
        async with app.state.session_factory() as db:
            _, cancelled_cnt = await vault.disconnect_connection(
                db,
                connection_id=byok_id,
                acting_user_id=uid,
            )
            await db.commit()
        assert cancelled_cnt == 2

        async with app.state.session_factory() as db:
            for jid, exp_asr, exp_pa in [
                (j_queued_wr, "not_applicable", "not_applicable"),
                (j_def_spk, "withheld", "withheld"),
            ]:
                jrow = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
                ob = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == jid))).scalar_one()
                assert jrow.state == "cancelled"
                assert jrow.reason_code == "byok_disconnected"
                assert jrow.pipeline_stage == "terminal", f"Expected terminal, got {jrow.pipeline_stage}"
                assert jrow.asr_status == exp_asr
                assert jrow.pa_status == exp_pa
                assert ob.dispatched_at is not None

        # 2. Stale lease reaper cases:
        # (a) Final attempt expired (max_attempts reached) -> terminal + coherent substages + outbox stamped
        j_max_exp = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="speaking",
            task="part1",
            state="processing",
            pipeline_stage="rubric_scoring",
            asr_status="pending",
            pa_status="pending",
            attempt_count=3,
            max_attempts=3,
            lease_owner="dead-worker-max:nonce2",
            lease_expires_at=t_expired,
            outbox_dispatched_at=None,
        )
        # (b) Recoverable lease expiry (attempt 1/3) -> deferred + stage="queued" + substages="deferred" + outbox undispatched
        j_rec_exp = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="speaking",
            task="part1",
            state="processing",
            pipeline_stage="rubric_scoring",
            asr_status="pending",
            pa_status="pending",
            attempt_count=1,
            max_attempts=3,
            lease_owner="dead-worker-rec:nonce3",
            lease_expires_at=t_expired,
            outbox_dispatched_at=t_expired,
        )

        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
            private_storage_dir=tmp_path / "media",
        )
        reaped = await worker.reconcile_stale_leases(now=t_now)
        assert reaped == 3

        async with app.state.session_factory() as db:
            # Final attempt failed
            jm = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_max_exp))).scalar_one()
            ob_m = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_max_exp))).scalar_one()
            assert jm.state == "failed"
            assert jm.reason_code == "lease_expired_max_attempts"
            assert jm.pipeline_stage == "terminal", jm.pipeline_stage
            assert jm.asr_status not in {"pending", "running"}
            assert jm.pa_status not in {"pending", "running"}
            assert ob_m.dispatched_at is not None

            # Processing BYOK job cancelled on reap
            jb = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_proc_byok))).scalar_one()
            ob_b = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_proc_byok))).scalar_one()
            assert jb.state == "cancelled"
            assert jb.reason_code == "byok_disconnected"
            assert jb.pipeline_stage == "terminal", jb.pipeline_stage
            assert jb.asr_status not in {"pending", "running"}
            assert jb.pa_status not in {"pending", "running"}
            assert ob_b.dispatched_at is not None

            # Recoverable deferred job
            jr = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_rec_exp))).scalar_one()
            ob_r = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_rec_exp))).scalar_one()
            assert jr.state == "deferred"
            assert jr.reason_code == "lease_expired_reconciled"
            assert jr.pipeline_stage == "queued", jr.pipeline_stage
            assert jr.asr_status == "deferred"
            assert jr.pa_status == "deferred"
            assert ob_r.dispatched_at is None

        # 3. Legacy terminal rows normalized by GET /api/v2/jobs/{job_id} DTO serializer
        j_legacy_cancelled = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="speaking",
            task="part1",
            state="cancelled",
            pipeline_stage="queued",
            asr_status="pending",
            pa_status="pending",
        )
        j_legacy_failed = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="writing",
            task="task2",
            state="failed",
            pipeline_stage="rubric_scoring",
            asr_status="not_applicable",
            pa_status="not_applicable",
        )
        j_legacy_succeeded = await _seed_job(
            app.state.session_factory,
            user_id=uid,
            skill="writing",
            task="task2",
            state="succeeded",
            pipeline_stage="rubric_scoring",
            asr_status="not_applicable",
            pa_status="not_applicable",
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
            login = await client.post(
                "/api/v2/auth/login",
                json={"email": u1["email"], "password": u1["password"]},
                headers={"X-CSRF-Token": csrf_pre},
            )
            assert login.status_code == 200, login.text

            for jid in (j_legacy_cancelled, j_legacy_failed, j_legacy_succeeded):
                resp = await client.get(f"/api/v2/jobs/{jid}")
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["pipeline_stage"] == "terminal", body
                assert body["asr_status"] not in {"pending", "running"}, body
                assert body["pa_status"] not in {"pending", "running"}, body
    finally:
        await app.state.engine.dispose()
