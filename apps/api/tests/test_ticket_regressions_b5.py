"""Dedicated regression tests for Milestone B5 tickets `BE-TKT-008`, `BE-TKT-009`, and `BE-TKT-010`."""
from __future__ import annotations

import base64
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentJob, Submission
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.security import sha256_hex
from sqlalchemy import select

from services.byok.vault import ByokVaultService
from services.quota.manager import QuotaError, QuotaManager
from services.scoring.writing_composite import evaluate_gt_task1_register
from services.worker.runner import AssessmentWorker


@pytest.mark.security
async def test_regression_be_tkt_008_cross_user_usage_event_key_and_auth_halt_isolated(
    test_env: dict[str, Any],
) -> None:
    """BE-TKT-008:
    1) User B (`budget_limit=0`) cannot replay User A's `usage_event_key` or charge User A's ledger.
    2) Retrying a reservation in state `provider_auth_halted` raises clean `QuotaError('provider_auth_halted')` without mutating ledger or crashing on UNIQUE constraint.
    """
    app = test_env["app"]
    u_a = test_env["accounts"]["learner1@example.invalid"]
    u_b = test_env["accounts"]["learner2@example.invalid"]
    qm = QuotaManager(app.state.session_factory)

    ledger_a = await qm.ensure_ledger(
        stable_resource_key="groq:org-a",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=u_a["user_id"],
        budget_limit=5,
    )
    ledger_b = await qm.ensure_ledger(
        stable_resource_key="groq:org-b",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=u_b["user_id"],
        budget_limit=0,
    )

    ha = await qm.reserve(
        ledger_id=ledger_a,
        user_id=u_a["user_id"],
        usage_event_key="shared-key-1",
        amount=1,
    )
    assert ha.ledger_id == ledger_a

    # 1. Cross-user & cross-ledger `usage_event_key` replay MUST fail with `usage_event_key_conflict`!
    with pytest.raises(QuotaError) as exc_bola:
        await qm.reserve(
            ledger_id=ledger_b,
            user_id=u_b["user_id"],
            usage_event_key="shared-key-1",
            amount=1,
        )
    assert exc_bola.value.code == "usage_event_key_conflict"

    # Same user, different ledger also rejected
    ledger_a_tts = await qm.ensure_ledger(
        stable_resource_key="groq:org-a",
        modality_meter="tts_audio",
        period_bucket="2026-12-07",
        user_id=u_a["user_id"],
        budget_limit=5,
    )
    with pytest.raises(QuotaError) as exc_cross_ledger:
        await qm.reserve(
            ledger_id=ledger_a_tts,
            user_id=u_a["user_id"],
            usage_event_key="shared-key-1",
            amount=1,
        )
    assert exc_cross_ledger.value.code == "usage_event_key_conflict"

    # 2. `provider_auth_halted` retry raises clean `QuotaError('provider_auth_halted')` with zero ledger leak!
    h_halt = await qm.reserve(
        ledger_id=ledger_a,
        user_id=u_a["user_id"],
        usage_event_key="ev-401-halt",
        amount=1,
    )
    halted_state = await qm.reconcile_failure_or_crash(h_halt.reservation_id, auth_rejected_401_403=True)
    assert halted_state == "provider_auth_halted"

    snap_before = await qm.get_ledger_snapshot(ledger_a)
    with pytest.raises(QuotaError) as exc_halt:
        await qm.reserve(
            ledger_id=ledger_a,
            user_id=u_a["user_id"],
            usage_event_key="ev-401-halt",
            amount=1,
        )
    assert exc_halt.value.code == "provider_auth_halted"
    snap_after = await qm.get_ledger_snapshot(ledger_a)
    assert snap_after == snap_before


@pytest.mark.security
async def test_regression_be_tkt_009_worker_enforces_byok_disconnect_and_owner_isolation(
    tmp_path: Path,
) -> None:
    """BE-TKT-009:
    1) A `deferred` or stale-lease-reconciled job referencing a `disconnected` BYOK connection is cancelled (`byok_disconnected`), never executed.
    2) A job referencing another user's `byok_connection_id` fails immediately (`cross_user_key_borrowing_forbidden`).
    """
    master_bytes = os.urandom(32)
    master_b64 = base64.b64encode(master_bytes).decode("ascii")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'tkt009.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        BYOK_MASTER_KEY_B64=master_b64,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    u_a = accounts["learner1@example.invalid"]
    u_b = accounts["learner2@example.invalid"]

    vault = ByokVaultService(master_key_bytes=master_bytes)
    async with app.state.session_factory() as db, db.begin():
        view_b = await vault.store_azure_connection(
            db,
            user_id=u_b["user_id"],
            region="eastus",
            resource_slug="userb-f0",
            endpoint_url="https://eastus.stt.speech.microsoft.com",
            plaintext_api_key="az_speech_secret_user_b_0000111122223333",
        )
        conn_b_id = view_b.connection_id

    now = utc_now()
    past = now - timedelta(minutes=5)
    job_stale_disc = uuid7_str()
    job_deferred_disc = uuid7_str()
    job_cross_user = uuid7_str()

    async with app.state.session_factory() as db, db.begin():
        for uid, jid, jstate, lease_exp in (
            (u_b["user_id"], job_stale_disc, "processing", past),
            (u_b["user_id"], job_deferred_disc, "deferred", None),
            (u_a["user_id"], job_cross_user, "queued", None),  # User A pointing at User B's connection!
        ):
            sid = uuid7_str()
            aid = uuid7_str()
            txt = "[synthetic_input; not an accuracy measurement] BYOK worker guard test."
            db.add(
                Submission(
                    id=sid,
                    user_id=uid,
                    skill="writing",
                    task="task2",
                    mode="daily",
                    prompt=txt,
                    answer=txt,
                    answer_sha256=sha256_hex(txt),
                    answer_code_points=len(txt),
                    consent_cloud_text=False,
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                Assessment(
                    id=aid,
                    user_id=uid,
                    submission_id=sid,
                    is_materialized=False,
                    limitations_json="[]",
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                AssessmentJob(
                    id=jid,
                    user_id=uid,
                    assessment_id=aid,
                    byok_connection_id=conn_b_id,
                    state=jstate,
                    attempt_count=1 if jstate == "processing" else 0,
                    max_attempts=3,
                    lease_owner="crashed-worker" if jstate == "processing" else None,
                    lease_expires_at=lease_exp,
                    reconciled_count=0,
                    created_at=now,
                    updated_at=now,
                )
            )

    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=app.state.examiner_resolver,
        retriever=app.state.retriever,
    )

    # 1. User A's job referencing User B's active BYOK connection MUST fail (`cross_user_key_borrowing_forbidden`)!
    res_cross = await worker.process_one(target_job_id=job_cross_user)
    assert res_cross.final_state == "failed"
    assert res_cross.reason_code == "cross_user_key_borrowing_forbidden"

    # 2. User B disconnects `conn_b_id` (cancels `job_deferred_disc`, while `job_stale_disc` was `processing`)
    async with app.state.session_factory() as db, db.begin():
        await vault.disconnect_connection(db, connection_id=conn_b_id, acting_user_id=u_b["user_id"])
        # Also simulate a job entering `deferred` after disconnect
        j_def = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_deferred_disc))).scalar_one()
        assert j_def.state == "cancelled"
        j_def.state = "deferred"
        j_def.reason_code = None

    # 3. `reconcile_stale_leases` cancels `job_stale_disc` with `byok_disconnected` instead of re-queueing!
    reconciled = await worker.reconcile_stale_leases()
    assert reconciled == 1
    async with app.state.session_factory() as db:
        j_stale = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_stale_disc))).scalar_one()
        assert j_stale.state == "cancelled" and j_stale.reason_code == "byok_disconnected"

    # 4. `process_one` on `job_deferred_disc` cancels immediately with `byok_disconnected` (never `succeeded`)!
    res_disc = await worker.process_one(target_job_id=job_deferred_disc)
    assert res_disc.final_state == "cancelled"
    assert res_disc.reason_code == "byok_disconnected"

    await app.state.engine.dispose()


@pytest.mark.unit
def test_regression_be_tkt_010_gt_task1_register_formal_semi_formal_and_informal() -> None:
    """BE-TKT-010: Textbook GT Task 1 formal, semi-formal ('Dear Mr. Nguyen' + 'I am writing to'), and informal ('Dear Alex,' + 'Warm wishes') letters."""
    # 1. Textbook semi-formal letter using "I am writing to" + "Dear Mr. Nguyen" + "Yours sincerely"
    semi = evaluate_gt_task1_register(
        answer=(
            "Dear Mr. Nguyen,\n"
            "I am writing to request permission to host a quiet weekend book club meeting in the ground-floor lounge.\n"
            "Yours sincerely,\n"
            "Minh"
        ),
        expected_register="semi_formal",
    )
    assert semi.detected_register == "semi_formal"
    assert semi.matches_expected is True

    # 2. Textbook informal letter without contractions (`Dear Alex,\n... Warm wishes`)
    inf = evaluate_gt_task1_register(
        answer=(
            "Dear Alex,\n"
            "Thank you so much for inviting me to visit your seaside cottage next month.\n"
            "Warm wishes,\n"
            "Minh"
        ),
        expected_register="informal",
    )
    assert inf.detected_register == "informal"
    assert inf.matches_expected is True

    # 3. Textbook formal letter (`Dear Sir or Madam` + `Yours faithfully`)
    formal = evaluate_gt_task1_register(
        answer=(
            "Dear Sir or Madam,\n"
            "I am writing to report a damaged luggage item from yesterday's flight.\n"
            "Yours faithfully,\n"
            "Minh Tran"
        ),
        expected_register="formal",
    )
    assert formal.detected_register == "formal"
    assert formal.matches_expected is True
