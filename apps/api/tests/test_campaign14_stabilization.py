"""Campaign 14 TDD regression suite (`C13-BE-01..04`, `C13-OPS-01`).

Covers:
- `C13-BE-01`: PostgreSQL 16 standard Alembic migration (`0004` 43-char revision ID) from empty DB,
  legacy `VARCHAR(32)` `0003` upgrade with synthetic row preservation, idempotent `0004` re-run,
  and `downgrade -> upgrade` round-trips without diagnostic pre-created tables or `stamp head`.
- `C13-BE-02`: True per-test PostgreSQL isolation (empty schema/DB for Alembic, full UUID hex emails).
- `C13-BE-03`: Deterministic two-order PostgreSQL lock/CAS verification for `commit_usage` vs
  `reconcile_failure_or_crash` and `mark_dispatch_started` vs `release_pre_dispatch` (eliminating
  SQLAlchemy ORM identity-map poisoning under `synchronize_session='evaluate'`), plus post-dispatch
  stale-lease unknown-usage retention (`20` synthetic units, zero blind retry).
- `C13-BE-04`: Versioned BYOK ciphertext (`v2:<b64>`), deterministic legacy `sw-byok-v1` read &
  controlled upgrade/rotation preserving row & quota, `byok_reconnect_required` on unverifiable
  legacy metadata, and atomic `RETURNING id` job cancellation -> `OutboxEvent` stamping on disconnect.
- `C13-OPS-01`: `sw-bench` CLI flag parity across runbooks/docs (`--output-json` / `--output-md`,
  never non-existent `--output-dir`).
"""
from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.db.models import (
    Assessment,
    AssessmentJob,
    ByokConnection,
    OutboxEvent,
    QuotaLedger,
    Submission,
    UsageEvent,
    User,
)
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.security import hash_password, sha256_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, text, update
from sqlalchemy.engine import make_url
from tests.test_postgres_skip_locked import (
    _build_scrubbed_child_env,
    validate_disposable_postgres_dsn,
)

from services.byok.vault import (
    ByokOwnershipError,
    ByokPolicyError,
    ByokTamperError,
    ByokVaultService,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.quota.manager import QuotaError, QuotaManager
from services.worker.runner import AssessmentWorker


@pytest_asyncio.fixture
async def fresh_disposable_pg_db() -> AsyncIterator[str]:
    """Provision a brand-new empty disposable PostgreSQL 16 database per test and drop it on teardown."""
    base_dsn = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    parsed = make_url(base_dsn)
    temp_db_name = f"sw_disp_test_c14_{uuid4().hex[:12]}"
    admin_url = parsed.set(database=parsed.database).render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db_name).render_as_string(hide_password=False)

    admin_engine = build_async_engine(admin_url)
    created_separate_db = False
    try:
        try:
            async with admin_engine.connect() as conn:
                autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit_conn.execute(text(f'CREATE DATABASE "{temp_db_name}"'))
                created_separate_db = True
        except Exception:
            # Fallback if test user lacks CREATEDB: reset public schema on validated disposable DB
            isolated_url = base_dsn
            async with admin_engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))

        yield isolated_url
    finally:
        if created_separate_db:
            async with admin_engine.connect() as conn:
                autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit_conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db_name}" WITH (FORCE)'))
        await admin_engine.dispose()


def _run_alembic(pg_url: str, *alembic_args: str) -> subprocess.CompletedProcess[str]:
    env = _build_scrubbed_child_env(pg_dsn=pg_url)
    env["DATABASE_URL"] = pg_url
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", *alembic_args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.mark.postgres
async def test_c14_be01_pg_alembic_fresh_0003_upgrade_legacy_0004_downgrade_and_row_preservation(
    fresh_disposable_pg_db: str,
) -> None:
    pg_url = fresh_disposable_pg_db
    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    try:
        # Verify database is genuinely empty before Alembic starts
        async with engine.connect() as conn:
            tbl_count = (
                await conn.execute(
                    text("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
                )
            ).scalar_one()
            assert int(tbl_count) == 0

        # 1. Upgrade to 0003 and explicitly enforce legacy VARCHAR(32) on alembic_version.version_num
        r_0003 = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "0003_quota_overage_decouple")
        assert r_0003.returncode == 0, r_0003.stderr

        async with engine.begin() as conn:
            await conn.execute(
                text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(32)")
            )

        # Seed synthetic rows (including overage ledger > budget_limit) using 0003-era SQL columns
        # (before 0005 columns such as `module` exist on `submissions`)
        uid = uuid7_str()
        sid = uuid7_str()
        now = utc_now()
        em = f"mig-{uuid4().hex}@example.invalid"
        ans = "[synthetic_input; not an accuracy measurement] Migration 0003->0004->0005 preservation check."
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash, role, locale, "
                    "is_active, created_at) "
                    "VALUES (:id, :email, :dname, :phash, 'user', 'en', true, :cat)"
                ),
                {
                    "id": uid,
                    "email": em,
                    "dname": "PG Migration Tester",
                    "phash": hash_password("TempPass123!"),
                    "cat": now,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
                    "answer_code_points, consent_cloud_text, locale, created_at) "
                    "VALUES (:id, :uid, 'writing', 'task2', 'daily', :prompt, :ans, :sha, :cp, false, 'en', :cat)"
                ),
                {
                    "id": sid,
                    "uid": uid,
                    "prompt": "[synthetic_input; not an accuracy measurement] Prompt.",
                    "ans": ans,
                    "sha": sha256_hex(ans),
                    "cp": len(ans),
                    "cat": now,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO quota_ledgers (stable_resource_key, modality_meter, period_bucket, user_id, "
                    "budget_limit, app_observed_usage, reserved_usage, unknown_reconcile_usage, active_in_flight, "
                    "max_concurrent, updated_at) "
                    "VALUES ('groq:writing', 'writing_text', '2026-12-08', :uid, 100, 125, 0, 0, 0, 2, :uat)"
                ),
                {"uid": uid, "uat": now},
            )

        # 2a. Upgrade 0003 (VARCHAR(32)) -> 0004 (43-char revision ID) via standard Alembic CLI
        r_0004 = await asyncio.to_thread(
            _run_alembic, pg_url, "upgrade", "0004_campaign12_integrity_and_speech_meters"
        )
        assert r_0004.returncode == 0, f"0003->0004 failed: {r_0004.stderr}"

        async with engine.connect() as conn:
            ver_0004 = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
            assert ver_0004 == "0004_campaign12_integrity_and_speech_meters"
            col_len = (
                await conn.execute(
                    text(
                        "SELECT character_maximum_length FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'alembic_version' "
                        "AND column_name = 'version_num'"
                    )
                )
            ).scalar_one()
            assert int(col_len) >= 128

        # 2b. Upgrade 0004 -> head (0005_sw_api_v2_verticals)
        r_head = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "head")
        assert r_head.returncode == 0, f"0004->head failed: {r_head.stderr}"

        async with engine.connect() as conn:
            ver_num = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
            assert ver_num == "0005_sw_api_v2_verticals"

        # Verify synthetic rows preserved + new speech_stt_audio meter accepted
        async with factory() as db, db.begin():
            preserved_sub = (await db.execute(select(Submission).where(Submission.id == sid))).scalar_one()
            assert preserved_sub.answer == ans
            db.add(
                QuotaLedger(
                    stable_resource_key="groq:stt",
                    modality_meter="speech_stt_audio",
                    period_bucket="2026-12-08",
                    user_id=uid,
                    budget_limit=3600,
                    app_observed_usage=10,
                    reserved_usage=0,
                    unknown_reconcile_usage=0,
                    active_in_flight=0,
                    max_concurrent=2,
                    updated_at=now,
                )
            )

        # 3. Idempotent upgrade head, downgrade 0003 -> upgrade head preserving (100, 125) overage,
        # pre-flight refusal on `downgrade base` while overage exists, and clean compatible `downgrade base -> upgrade head`
        r_idem = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "head")
        assert r_idem.returncode == 0, r_idem.stderr

        r_down_0003 = await asyncio.to_thread(_run_alembic, pg_url, "downgrade", "0003_quota_overage_decouple")
        assert r_down_0003.returncode == 0, r_down_0003.stderr
        async with engine.connect() as conn:
            ov_at_0003 = (
                await conn.execute(
                    text(
                        "SELECT budget_limit, app_observed_usage FROM quota_ledgers "
                        "WHERE stable_resource_key = 'groq:writing'"
                    )
                )
            ).one()
            assert tuple(int(x) for x in ov_at_0003) == (100, 125)

        r_reup = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "head")
        assert r_reup.returncode == 0, r_reup.stderr
        async with engine.connect() as conn:
            ov_at_head = (
                await conn.execute(
                    text(
                        "SELECT budget_limit, app_observed_usage FROM quota_ledgers "
                        "WHERE stable_resource_key = 'groq:writing'"
                    )
                )
            ).one()
            assert tuple(int(x) for x in ov_at_head) == (100, 125)

        r_down_base_refused = await asyncio.to_thread(_run_alembic, pg_url, "downgrade", "base")
        refused_out = f"{r_down_base_refused.stdout}\n{r_down_base_refused.stderr}"
        assert r_down_base_refused.returncode != 0
        assert "0003_quota_overage_decouple" in refused_out
        assert "CheckViolation" not in refused_out
        async with engine.connect() as conn:
            ov_after_refusal = (
                await conn.execute(
                    text(
                        "SELECT budget_limit, app_observed_usage FROM quota_ledgers "
                        "WHERE stable_resource_key = 'groq:writing'"
                    )
                )
            ).one()
            assert tuple(int(x) for x in ov_after_refusal) == (100, 125)

        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE quota_ledgers SET app_observed_usage = 80 "
                    "WHERE stable_resource_key = 'groq:writing'"
                )
            )

        r_down_base = await asyncio.to_thread(_run_alembic, pg_url, "downgrade", "base")
        assert r_down_base.returncode == 0, r_down_base.stderr

        r_fresh_head = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "head")
        assert r_fresh_head.returncode == 0, r_fresh_head.stderr
    finally:
        await engine.dispose()


@pytest.mark.postgres
async def test_c14_be03_pg_quota_commit_vs_reconcile_both_deterministic_orders_and_post_dispatch_fence(
    fresh_disposable_pg_db: str,
) -> None:
    pg_url = fresh_disposable_pg_db
    r_head = await asyncio.to_thread(_run_alembic, pg_url, "upgrade", "head")
    assert r_head.returncode == 0, r_head.stderr

    engine_a = build_async_engine(pg_url)
    engine_b = build_async_engine(pg_url)
    engine_lock = build_async_engine(pg_url)
    factory_a = build_session_factory(engine_a)
    factory_b = build_session_factory(engine_b)
    factory_lock = build_session_factory(engine_lock)

    qm_a = QuotaManager(factory_a)
    qm_b = QuotaManager(factory_b)
    uid = uuid7_str()
    now = utc_now()

    try:
        async with factory_a() as db, db.begin():
            db.add(
                User(
                    id=uid,
                    email=f"quota-{uuid4().hex}@example.invalid",
                    display_name="PG Quota Order Tester",
                    password_hash=hash_password("TempPass123!"),
                    role="user",
                    locale="en",
                    is_active=True,
                    created_at=now,
                )
            )

        # --- ORDER A: commit_usage wins lock after reconcile ALREADY loaded r_meta into its ORM identity map ---
        ledger_a = await qm_a.ensure_ledger(
            stable_resource_key=f"c14-order-a-{uuid4().hex[:8]}",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
            max_concurrent=4,
        )
        res_a = await qm_a.reserve(ledger_id=ledger_a, user_id=uid, usage_event_key=f"ev-a-{uuid4().hex[:8]}", amount=60)
        await qm_a.mark_dispatch_started(res_a.reservation_id)

        # Hold QuotaLedger FOR UPDATE in engine_lock while reconcile starts (loading stale 'reserved' into identity map)
        lock_held = asyncio.Event()
        release_lock = asyncio.Event()

        async def _hold_ledger_for_order_a() -> None:
            async with factory_lock() as lock_db, lock_db.begin():
                await lock_db.execute(
                    select(QuotaLedger.id).where(QuotaLedger.id == ledger_a).with_for_update()
                )
                lock_held.set()
                await release_lock.wait()

        holder_task = asyncio.create_task(_hold_ledger_for_order_a())
        await asyncio.wait_for(lock_held.wait(), timeout=5.0)

        # Start reconcile on engine_b; give it 80ms so line 602 SELECT executes and blocks on line 610 FOR UPDATE
        rec_task = asyncio.create_task(qm_b.reconcile_failure_or_crash(res_a.reservation_id))
        await asyncio.sleep(0.08)

        # Commit on engine_a? Wait: both engine_a and engine_b would compete on FOR UPDATE if holder releases,
        # so instead execute commit's exact DB transition inside the lock holder BEFORE releasing engine_b!
        # Even better: test BOTH real `qm_a.commit_usage` before `qm_b.reconcile_failure_or_crash` completes!
        # If engine_lock releases and engine_a commits while engine_b is blocked: let's lock QuotaReservation in holder,
        # OR simply have holder release ONLY after we verify how qm_a and qm_b serialize!
        # Wait: in PostgreSQL, lock queue order on QuotaLedger is FIFO! So if qm_a enters FOR UPDATE FIRST while holder
        # holds QuotaLedger, and 50ms later qm_b enters FOR UPDATE (AFTER qm_b already ran its initial unlocked SELECT
        # of QuotaReservation!), then when holder releases QuotaLedger, PostgreSQL wakes qm_a FIRST (Order A)!
        release_lock.set()
        await asyncio.wait_for(holder_task, timeout=5.0)
        _ = await asyncio.wait_for(rec_task, timeout=5.0)

        # Now run deterministic FIFO lock-queue Order A (qm_a queued first on FOR UPDATE, qm_b loads stale reserved & queues second):
        ledger_a2 = await qm_a.ensure_ledger(
            stable_resource_key=f"c14-fifo-a-{uuid4().hex[:8]}",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
            max_concurrent=4,
        )
        res_a2 = await qm_a.reserve(
            ledger_id=ledger_a2, user_id=uid, usage_event_key=f"ev-a2-{uuid4().hex[:8]}", amount=60
        )
        await qm_a.mark_dispatch_started(res_a2.reservation_id)

        lh_a = asyncio.Event()
        rl_a = asyncio.Event()

        async def _hold_a() -> None:
            async with factory_lock() as s, s.begin():
                await s.execute(select(QuotaLedger.id).where(QuotaLedger.id == ledger_a2).with_for_update())
                lh_a.set()
                await rl_a.wait()

        ht_a = asyncio.create_task(_hold_a())
        await asyncio.wait_for(lh_a.wait(), timeout=5.0)

        t_commit_first = asyncio.create_task(qm_a.commit_usage(res_a2.reservation_id, actual_units=80))
        await asyncio.sleep(0.06)  # qm_a is now #1 in PG lock wait queue for ledger_a2
        t_rec_second = asyncio.create_task(qm_b.reconcile_failure_or_crash(res_a2.reservation_id))
        await asyncio.sleep(0.06)  # qm_b ran initial SELECT ('reserved') and is now #2 in PG lock wait queue!

        rl_a.set()
        await asyncio.wait_for(ht_a, timeout=5.0)
        await asyncio.wait_for(t_commit_first, timeout=5.0)
        rec_state_after_commit = await asyncio.wait_for(t_rec_second, timeout=5.0)

        assert rec_state_after_commit == "committed"
        snap_a2 = await qm_a.get_ledger_snapshot(ledger_a2)
        assert snap_a2["app_observed_usage"] == 80
        assert snap_a2["overage_usage"] == 0  # 80 <= 100 budget, overage above 60 reserved recorded cleanly
        assert snap_a2["reserved_usage"] == 0
        assert snap_a2["unknown_reconcile_usage"] == 0
        assert snap_a2["active_in_flight"] == 0
        async with factory_a() as db:
            evs_a2 = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_a2))).scalars().all()
            assert len(evs_a2) == 1 and evs_a2[0].app_observed_units == 80

        # --- ORDER B: reconcile wins lock FIRST, commit_usage runs SECOND after loading stale 'reserved' ---
        ledger_b = await qm_a.ensure_ledger(
            stable_resource_key=f"c14-fifo-b-{uuid4().hex[:8]}",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
            max_concurrent=4,
        )
        res_b = await qm_a.reserve(
            ledger_id=ledger_b, user_id=uid, usage_event_key=f"ev-b-{uuid4().hex[:8]}", amount=60
        )
        await qm_a.mark_dispatch_started(res_b.reservation_id)

        lh_b = asyncio.Event()
        rl_b = asyncio.Event()

        async def _hold_b() -> None:
            async with factory_lock() as s, s.begin():
                await s.execute(select(QuotaLedger.id).where(QuotaLedger.id == ledger_b).with_for_update())
                lh_b.set()
                await rl_b.wait()

        ht_b = asyncio.create_task(_hold_b())
        await asyncio.wait_for(lh_b.wait(), timeout=5.0)

        t_rec_first = asyncio.create_task(qm_b.reconcile_failure_or_crash(res_b.reservation_id))
        await asyncio.sleep(0.06)  # qm_b is #1 in PG lock wait queue
        t_commit_second = asyncio.create_task(qm_a.commit_usage(res_b.reservation_id, actual_units=80))
        await asyncio.sleep(0.06)  # qm_a ran initial SELECT ('reserved') and is #2 in PG lock wait queue

        rl_b.set()
        await asyncio.wait_for(ht_b, timeout=5.0)
        rec_state_first = await asyncio.wait_for(t_rec_first, timeout=5.0)
        assert rec_state_first == "reconcile_pending_unknown_usage"

        with pytest.raises(QuotaError) as exc_commit_second:
            await asyncio.wait_for(t_commit_second, timeout=5.0)
        assert exc_commit_second.value.code == "invalid_reservation_state"

        # Duplicate reconcile is idempotent
        assert await qm_b.reconcile_failure_or_crash(res_b.reservation_id) == "reconcile_pending_unknown_usage"
        snap_b = await qm_a.get_ledger_snapshot(ledger_b)
        assert snap_b["app_observed_usage"] == 0
        assert snap_b["reserved_usage"] == 0
        assert snap_b["unknown_reconcile_usage"] == 60
        assert snap_b["active_in_flight"] == 0
        async with factory_a() as db:
            evs_b = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_b))).scalars().all()
            assert len(evs_b) == 0

        # --- ORDER C: Post-dispatch expired lease retains 20 unknown units and refuses blind re-claim ---
        sid = uuid7_str()
        aid = uuid7_str()
        jid = uuid7_str()
        ans = "[synthetic_input; not an accuracy measurement] Post-dispatch stale lease fence."
        async with factory_a() as db, db.begin():
            db.add(
                Submission(
                    id=sid,
                    user_id=uid,
                    skill="writing",
                    task="task2",
                    mode="daily",
                    prompt="[synthetic_input; not an accuracy measurement] Prompt.",
                    answer=ans,
                    answer_sha256=sha256_hex(ans),
                    answer_code_points=len(ans),
                    consent_cloud_text=True,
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
                    state="queued",
                    attempt_count=0,
                    max_attempts=3,
                    next_attempt_at=now,
                    reconciled_count=0,
                    created_at=now,
                    updated_at=now,
                )
            )

        w_a = AssessmentWorker(
            session_factory=factory_a,
            examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
            worker_id="pg-stale-post",
            lease_ttl_seconds=5,
        )
        w_b = AssessmentWorker(
            session_factory=factory_b,
            examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
            worker_id="pg-reaper-post",
            lease_ttl_seconds=30,
        )
        claimed = await w_a.claim_next_job(target_job_id=jid, now=now)
        assert claimed is not None

        ledger_c = await qm_a.ensure_ledger(
            stable_resource_key=f"c14-post-{uuid4().hex[:8]}",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
            max_concurrent=2,
        )
        res_c = await qm_a.reserve(
            ledger_id=ledger_c,
            user_id=uid,
            usage_event_key=f"job:{jid}:att:1:primary",
            amount=20,
            job_id=jid,
        )
        await qm_a.mark_dispatch_started(res_c.reservation_id)

        reaped = await w_b.reconcile_stale_leases(now=now + timedelta(seconds=30))
        assert reaped == 1
        snap_c = await qm_b.get_ledger_snapshot(ledger_c)
        assert snap_c["unknown_reconcile_usage"] == 20
        assert snap_c["reserved_usage"] == 0
        assert snap_c["active_in_flight"] == 0
        assert await w_b.claim_next_job(target_job_id=jid, now=now + timedelta(seconds=31)) is None
        async with factory_b() as db:
            j_row = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
            assert j_row.state == "failed"
            assert j_row.reason_code == "post_dispatch_lease_expired_ambiguous"
    finally:
        await engine_a.dispose()
        await engine_b.dispose()
        await engine_lock.dispose()


@pytest.mark.unit
async def test_c14_be04_byok_legacy_v1_compat_v2_prefix_reconnect_guard_and_atomic_disconnect_outbox(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "c14_byok_compat.sqlite3"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    mk = bytes(range(32))
    wrong_mk = bytes(range(1, 33))

    users = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=True, app_env="dev")
    u1_id = users[0]["user_id"]
    u2_id = users[1]["user_id"]

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    vault = ByokVaultService(master_key_bytes=mk)
    wrong_vault = ByokVaultService(master_key_bytes=wrong_mk)
    qm = QuotaManager(factory)

    try:
        # 1. Insert exact base-5612d57 (`sw-byok-v1`, unprefixed base64) synthetic connection record
        legacy_cid = uuid7_str()
        legacy_nonce = os.urandom(12)
        legacy_secret = "synthetic-base-5612d57-f0-key-value"
        legacy_v1_aad = f"sw-byok-v1|{u1_id}|{legacy_cid}|azure_speech".encode()
        legacy_ct = AESGCM(mk).encrypt(legacy_nonce, legacy_secret.encode("utf-8"), legacy_v1_aad)
        stable_key = "azure_speech:eastus:review-fixture"

        async with factory() as db, db.begin():
            db.add(
                ByokConnection(
                    id=legacy_cid,
                    user_id=u1_id,
                    provider="azure_speech",
                    stable_resource_key=stable_key,
                    region="eastus",
                    endpoint_host="eastus.stt.speech.microsoft.com",
                    tier="F0",
                    shared_f0_opt_in=True,
                    guaranteed_pa=False,
                    ciphertext_b64=base64.b64encode(legacy_ct).decode("ascii"),
                    nonce_b64=base64.b64encode(legacy_nonce).decode("ascii"),
                    key_version=1,
                    status="active",
                    created_at=utc_now(),
                )
            )

        pa_ledger = await qm.ensure_ledger(
            stable_resource_key=stable_key,
            modality_meter="speech_pa_audio",
            period_bucket="2026-12",
            user_id=u1_id,
            budget_limit=18000,
        )
        r_pa = await qm.reserve(ledger_id=pa_ledger, user_id=u1_id, usage_event_key="c14-pa-1", amount=25)
        await qm.mark_dispatch_started(r_pa.reservation_id)
        await qm.commit_usage(r_pa.reservation_id, actual_units=25)

        # Exact owner + master key reads legacy v1 record cleanly without plaintext leak
        async with factory() as db:
            secret_box = await vault.decrypt_for_owner_execution(
                db, connection_id=legacy_cid, job_owner_user_id=u1_id
            )
            assert str(secret_box) == "[REDACTED]"
            assert secret_box.reveal_for_outbound_header_only() == legacy_secret

            # Wrong owner blocked
            with pytest.raises(ByokOwnershipError) as exc_owner:
                await vault.decrypt_for_owner_execution(
                    db, connection_id=legacy_cid, job_owner_user_id=u2_id
                )
            assert exc_owner.value.code == "cross_user_key_borrowing_forbidden"

            # Wrong master key blocked
            with pytest.raises(ByokTamperError) as exc_mk:
                await wrong_vault.decrypt_for_owner_execution(
                    db, connection_id=legacy_cid, job_owner_user_id=u1_id
                )
            assert exc_mk.value.code == "byok_aead_verification_failed"

        # 2. Legacy record with inconsistent/untrusted region metadata requires reconnect while preserving row & quota!
        async with factory() as db, db.begin():
            await db.execute(
                update(ByokConnection)
                .where(ByokConnection.id == legacy_cid)
                .values(region="westus", endpoint_host="westus.stt.speech.microsoft.com")
            )
        async with factory() as db:
            with pytest.raises(ByokPolicyError) as exc_reconn:
                await vault.decrypt_for_owner_execution(
                    db, connection_id=legacy_cid, job_owner_user_id=u1_id
                )
            assert exc_reconn.value.code == "byok_reconnect_required"
            row_check = (await db.execute(select(ByokConnection).where(ByokConnection.id == legacy_cid))).scalar_one()
            assert row_check.status == "active"  # Not silently deleted!

        # Restore consistent region and rotate key -> upgrades ciphertext to explicit 'v2:' envelope & preserves quota
        async with factory() as db, db.begin():
            await db.execute(
                update(ByokConnection)
                .where(ByokConnection.id == legacy_cid)
                .values(region="eastus", endpoint_host="eastus.stt.speech.microsoft.com")
            )
        async with factory() as db, db.begin():
            rotated_view = await vault.rotate_key(
                db,
                connection_id=legacy_cid,
                acting_user_id=u1_id,
                new_plaintext_api_key="synthetic-rotated-v2-f0-key-value",
                shared_f0_opt_in=False,
            )
            assert rotated_view.key_version == 2
            assert rotated_view.shared_f0_opt_in is False

        async with factory() as db:
            upgraded_row = (
                await db.execute(select(ByokConnection).where(ByokConnection.id == legacy_cid))
            ).scalar_one()
            assert upgraded_row.ciphertext_b64 is not None and upgraded_row.ciphertext_b64.startswith("v2:")
            dec_v2 = await vault.decrypt_for_owner_execution(
                db, connection_id=legacy_cid, job_owner_user_id=u1_id
            )
            assert dec_v2.reveal_for_outbound_header_only() == "synthetic-rotated-v2-f0-key-value"

        assert (await qm.get_ledger_snapshot(pa_ledger))["app_observed_usage"] == 25

        # 3. Disconnect stamps OutboxEvent ONLY for jobs actually transitioned to 'cancelled' (never processing jobs)
        now = utc_now()
        sid = uuid7_str()
        aid_q, aid_p = uuid7_str(), uuid7_str()
        jid_queued, jid_processing = uuid7_str(), uuid7_str()
        ans = "[synthetic_input; not an accuracy measurement] BYOK disconnect outbox race test."
        async with factory() as db, db.begin():
            db.add(
                Submission(
                    id=sid,
                    user_id=u1_id,
                    skill="writing",
                    task="task2",
                    mode="daily",
                    prompt="[synthetic_input; not an accuracy measurement] Prompt.",
                    answer=ans,
                    answer_sha256=sha256_hex(ans),
                    answer_code_points=len(ans),
                    consent_cloud_text=False,
                    created_at=now,
                )
            )
            await db.flush()
            for aid, jid, st in ((aid_q, jid_queued, "queued"), (aid_p, jid_processing, "processing")):
                db.add(
                    Assessment(
                        id=aid,
                        user_id=u1_id,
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
                        user_id=u1_id,
                        assessment_id=aid,
                        byok_connection_id=legacy_cid,
                        state=st,
                        attempt_count=1 if st == "processing" else 0,
                        max_attempts=3,
                        next_attempt_at=now,
                        reconciled_count=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await db.flush()
                db.add(
                    OutboxEvent(
                        event_type="assessment.requested",
                        job_id=jid,
                        payload_json='{"synthetic": true}',
                        created_at=now,
                        dispatched_at=None,
                    )
                )

        async with factory() as db, db.begin():
            disc_view, cancelled_n = await vault.disconnect_connection(
                db, connection_id=legacy_cid, acting_user_id=u1_id
            )
            assert disc_view.status == "disconnected"
            assert cancelled_n == 1

        async with factory() as db:
            ob_q = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == jid_queued))).scalar_one()
            ob_p = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == jid_processing))).scalar_one()
            assert ob_q.dispatched_at is not None
            assert ob_p.dispatched_at is None
    finally:
        await engine.dispose()


@pytest.mark.unit
def test_c14_ops01_docs_and_cli_use_valid_sw_bench_output_flags(tmp_path: Path) -> None:
    # Scan README.md, AGENTS.md, and docs/lanes/be/ for banned `--output-dir` flag
    targets = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "AGENTS.md",
        *list((REPO_ROOT / "docs" / "lanes" / "be").rglob("*.md")),
    ]
    for doc_path in targets:
        if doc_path.is_file():
            content = doc_path.read_text(encoding="utf-8")
            assert "--output-dir" not in content, f"Invalid sw-bench flag --output-dir found in {doc_path}"

    manifest = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    out_json = tmp_path / "fixture.json"
    out_md = tmp_path / "fixture.md"
    env = {**os.environ, "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER": "true", "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "AZURE_SPEECH_KEY", "CLAUDE_API_KEY"):
        env.pop(k, None)

    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "services.benchmark.cli",
            "run",
            str(manifest),
            "--allow-fixture-examiner",
            "--no-cache",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert out_json.is_file() and out_md.is_file()
    import json

    summary = json.loads(out_json.read_text(encoding="utf-8"))
    assert summary["accuracy_status"] == "not_measured"
    assert summary["counts"]["labeled_human_count"] == 0
    assert summary["counts"]["live_rerun_count"] == 0
