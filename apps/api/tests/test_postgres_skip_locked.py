"""PostgreSQL-only `FOR UPDATE SKIP LOCKED` & H6 multi-session quota concurrency tests (`@pytest.mark.postgres`).

Honesty & Safety Rules (`AGENTS.md` & `BE-008`):
- NEVER probes TCP port `5432` before reading explicit `SW_TEST_POSTGRES_DSN`.
- Refuses to connect or run migrations unless the target database name explicitly contains `test` or `disposable`
  (never touches default `scoring_sw` or user databases).
- Skips honestly with `PG_RUNTIME_BLOCKED` when `SW_TEST_POSTGRES_DSN` is unset.
- NEVER uses SQLite to claim PostgreSQL row-lock concurrency was tested.
"""
from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from app.db.models import (
    Assessment,
    AssessmentCriterion,
    AssessmentEvidence,
    AssessmentJob,
    QuotaLedger,
    QuotaReservation,
    Submission,
    UsageEvent,
    User,
)
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.security import hash_password, sha256_hex
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from services.providers.base import RawCriterionScore, RawEvidenceItem, RawExaminerEvaluation
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.quota.manager import QuotaError, QuotaExhaustedError, QuotaManager
from services.scoring.engine import MaterializedAssessmentResult, ValidatedCriterionResult
from services.scoring.invariants import MANDATORY_SINGLE_TASK_LIMITATION
from services.scoring.prompts import BlindScoringInput
from services.verifier.text_verifier import VerifiedTextEvidence
from services.worker.runner import AssessmentWorker


def validate_disposable_postgres_dsn(raw_dsn: str | None) -> str:
    """Validate explicit disposable PostgreSQL test DSN BEFORE any TCP socket or engine creation."""
    dsn = (raw_dsn or "").strip()
    if not dsn:
        pytest.skip(
            "PG_RUNTIME_BLOCKED: SW_TEST_POSTGRES_DSN is not set; "
            "never probing port 5432 without an explicit disposable PostgreSQL DSN."
        )
    parsed = make_url(dsn)
    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(f"SW_TEST_POSTGRES_DSN must use a postgresql driver, got {parsed.drivername!r}.")
    db_name = (parsed.database or "").strip().lower()
    if not db_name or db_name == "scoring_sw" or ("test" not in db_name and "disposable" not in db_name):
        raise RuntimeError(
            f"Refusing to run destructive test migrations against non-disposable database {parsed.database!r}; "
            "database name must contain 'test' or 'disposable'."
        )
    return dsn


@pytest_asyncio.fixture
async def isolated_disposable_pg_dsn(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """Provision an isolated, truly empty disposable PostgreSQL database (or clean schema fallback)
    for EVERY `@pytest.mark.postgres` test (`C13-BE-02`), preventing cross-test schema/user residue.
    """
    from sqlalchemy import text

    base_url = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    parsed = make_url(base_url)
    temp_db_name = f"sw_disp_test_{uuid4().hex[:12]}"
    admin_url = parsed.render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db_name).render_as_string(hide_password=False)

    admin_engine: AsyncEngine = build_async_engine(admin_url)
    created_separate_db = False
    try:
        try:
            async with admin_engine.connect() as conn:
                autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit_conn.execute(text(f'CREATE DATABASE "{temp_db_name}"'))
                created_separate_db = True
        except Exception:
            isolated_url = base_url
            async with admin_engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))

        monkeypatch.setenv("SW_TEST_POSTGRES_DSN", isolated_url)
        monkeypatch.setenv("DATABASE_URL", isolated_url)
        yield isolated_url
    finally:
        if created_separate_db:
            async with admin_engine.connect() as conn:
                autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit_conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db_name}" WITH (FORCE)'))
        else:
            async with admin_engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
        await admin_engine.dispose()


@pytest_asyncio.fixture
async def pg_dual_sessions(
    isolated_disposable_pg_dsn: str,
) -> AsyncIterator[
    tuple[
        async_sessionmaker[AsyncSession],
        async_sessionmaker[AsyncSession],
        str,
    ]
]:
    """Create TWO independent SQLAlchemy AsyncEngines against a freshly migrated disposable PG16 DB (`C13-BE-01`, `C13-BE-02`)."""
    pg_url = isolated_disposable_pg_dsn
    await _ensure_online_pg_alembic_head(pg_url)

    engine_a: AsyncEngine = build_async_engine(pg_url)
    engine_b: AsyncEngine = build_async_engine(pg_url)
    factory_a = build_session_factory(engine_a)
    factory_b = build_session_factory(engine_b)
    now = utc_now()
    uid = uuid7_str()

    try:
        async with factory_a() as db, db.begin():
            db.add(
                User(
                    id=uid,
                    email=f"pg-{uuid4().hex}@example.invalid",
                    display_name="PG Concurrency Tester",
                    password_hash=hash_password("TempPass123!"),
                    role="user",
                    locale="en",
                    is_active=True,
                    created_at=now,
                )
            )
        yield factory_a, factory_b, uid
    finally:
        await engine_a.dispose()
        await engine_b.dispose()


@pytest.mark.postgres
async def test_postgres_for_update_skip_locked_concurrent_claim(
    pg_dual_sessions: tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession], str],
) -> None:
    factory_a, factory_b, uid = pg_dual_sessions
    now = utc_now()
    job_id = uuid7_str()
    sid = uuid7_str()
    aid = uuid7_str()
    ans = "[synthetic_input; not an accuracy measurement] Concurrent Postgres SKIP LOCKED claim test."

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
                id=job_id,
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

    barrier = asyncio.Barrier(2)
    w1 = AssessmentWorker(session_factory=factory_a, examiner_resolver=lambda _: DeterministicFixtureExaminer())
    w2 = AssessmentWorker(session_factory=factory_b, examiner_resolver=lambda _: DeterministicFixtureExaminer())

    async def _claim(worker: AssessmentWorker) -> object:
        await asyncio.wait_for(barrier.wait(), timeout=5.0)
        return await worker.claim_next_job(target_job_id=job_id)

    c1, c2 = await asyncio.gather(_claim(w1), _claim(w2))
    claimed_non_null = [c for c in (c1, c2) if c is not None]
    assert len(claimed_non_null) == 1


@pytest.mark.postgres
async def test_postgres_h6_competitive_reserve_near_ceiling(
    pg_dual_sessions: tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession], str],
) -> None:
    factory_a, factory_b, uid = pg_dual_sessions
    qm_a = QuotaManager(factory_a)
    qm_b = QuotaManager(factory_b)
    scope_tag = uuid7_str()[:8]

    ledger_id = await qm_a.ensure_ledger(
        stable_resource_key=f"pg-ceil-{scope_tag}",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
        max_concurrent=4,
    )
    barrier = asyncio.Barrier(2)

    async def _reserve(qm: QuotaManager, key: str) -> str:
        await asyncio.wait_for(barrier.wait(), timeout=5.0)
        try:
            await qm.reserve(ledger_id=ledger_id, user_id=uid, usage_event_key=key, amount=60)
            return "reserved"
        except QuotaExhaustedError:
            return "exhausted"

    outcomes = await asyncio.gather(
        _reserve(qm_a, f"ceil-a-{scope_tag}"),
        _reserve(qm_b, f"ceil-b-{scope_tag}"),
    )
    assert sorted(outcomes) == ["exhausted", "reserved"]
    snap = await qm_a.get_ledger_snapshot(ledger_id)
    assert snap["reserved_usage"] == 60
    assert snap["active_in_flight"] == 1


@pytest.mark.postgres
async def test_postgres_h6_concurrent_commits_different_events_same_ledger(
    pg_dual_sessions: tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession], str],
) -> None:
    factory_a, factory_b, uid = pg_dual_sessions
    qm_a = QuotaManager(factory_a)
    qm_b = QuotaManager(factory_b)
    scope_tag = uuid7_str()[:8]

    ledger_id = await qm_a.ensure_ledger(
        stable_resource_key=f"pg-two-commits-{scope_tag}",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
        max_concurrent=4,
    )
    r1 = await qm_a.reserve(ledger_id=ledger_id, user_id=uid, usage_event_key=f"c1-{scope_tag}", amount=40)
    r2 = await qm_b.reserve(ledger_id=ledger_id, user_id=uid, usage_event_key=f"c2-{scope_tag}", amount=40)
    await qm_a.mark_dispatch_started(r1.reservation_id)
    await qm_b.mark_dispatch_started(r2.reservation_id)

    barrier = asyncio.Barrier(2)

    async def _commit(qm: QuotaManager, res_id: str, actual: int) -> None:
        await asyncio.wait_for(barrier.wait(), timeout=5.0)
        await qm.commit_usage(res_id, actual_units=actual)

    await asyncio.gather(
        _commit(qm_a, r1.reservation_id, 55),
        _commit(qm_b, r2.reservation_id, 35),
    )

    async with factory_a() as db:
        ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_id))).scalar_one()
        events = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_id))).scalars().all()
        assert ledger.app_observed_usage == 90
        assert ledger.reserved_usage == 0
        assert ledger.active_in_flight == 0
        assert len(events) == 2
        assert sum(e.app_observed_units for e in events) == 90


@pytest.mark.postgres
async def test_postgres_h6_duplicate_commit_race_and_commit_vs_reconcile(
    pg_dual_sessions: tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession], str],
) -> None:
    factory_a, factory_b, uid = pg_dual_sessions
    qm_a = QuotaManager(factory_a)
    qm_b = QuotaManager(factory_b)
    scope_tag = uuid7_str()[:8]

    # 1. Duplicate commit race on the SAME reservation across 2 independent sessions
    ledger_dup = await qm_a.ensure_ledger(
        stable_resource_key=f"pg-dup-{scope_tag}",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
        max_concurrent=4,
    )
    r_dup = await qm_a.reserve(ledger_id=ledger_dup, user_id=uid, usage_event_key=f"dup-{scope_tag}", amount=60)
    await qm_a.mark_dispatch_started(r_dup.reservation_id)
    b_dup = asyncio.Barrier(2)

    async def _dup_commit(qm: QuotaManager) -> None:
        await asyncio.wait_for(b_dup.wait(), timeout=5.0)
        await qm.commit_usage(r_dup.reservation_id, actual_units=80)

    await asyncio.gather(_dup_commit(qm_a), _dup_commit(qm_b))
    async with factory_a() as db:
        l_dup = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_dup))).scalar_one()
        ev_dup = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_dup))).scalars().all()
        assert l_dup.app_observed_usage == 80
        assert l_dup.reserved_usage == 0
        assert l_dup.active_in_flight == 0
        assert len(ev_dup) == 1

    # 2. Commit racing reconcile on the SAME post-dispatch reservation
    ledger_race = await qm_a.ensure_ledger(
        stable_resource_key=f"pg-race-{scope_tag}",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
        max_concurrent=4,
    )
    r_race = await qm_a.reserve(ledger_id=ledger_race, user_id=uid, usage_event_key=f"race-{scope_tag}", amount=60)
    await qm_a.mark_dispatch_started(r_race.reservation_id)
    b_race = asyncio.Barrier(2)

    async def _try_commit() -> str:
        await asyncio.wait_for(b_race.wait(), timeout=5.0)
        try:
            await qm_a.commit_usage(r_race.reservation_id, actual_units=75)
            return "committed"
        except QuotaError as exc:
            assert exc.code == "invalid_reservation_state"
            return "rejected_after_reconcile"

    async def _try_reconcile() -> str:
        await asyncio.wait_for(b_race.wait(), timeout=5.0)
        return await qm_b.reconcile_failure_or_crash(r_race.reservation_id)

    c_res, rec_state = await asyncio.gather(_try_commit(), _try_reconcile())
    async with factory_a() as db:
        l_race = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_race))).scalar_one()
        res_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == r_race.reservation_id))
        ).scalar_one()
        ev_race = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == ledger_race))).scalars().all()
        assert l_race.reserved_usage == 0
        assert l_race.active_in_flight == 0
        if res_row.state == "committed":
            assert c_res == "committed" and rec_state == "committed"
            assert l_race.app_observed_usage == 75
            assert l_race.unknown_reconcile_usage == 0
            assert len(ev_race) == 1
        else:
            assert res_row.state == "reconcile_pending_unknown_usage"
            assert c_res == "rejected_after_reconcile"
            assert l_race.app_observed_usage == 0
            assert l_race.unknown_reconcile_usage == 60
            assert len(ev_race) == 0


@pytest.mark.postgres
async def test_postgres_be010_stale_writer_fenced_after_lease_takeover(
    pg_dual_sessions: tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession], str],
) -> None:
    """BE-010: Hold old worker after claiming lease, let new worker take expired lease and commit result,
    then release old worker's write attempt and verify PostgreSQL fencing rejects the stale writer.
    """
    factory_a, factory_b, uid = pg_dual_sessions
    t0 = utc_now()
    job_id = uuid7_str()
    sid = uuid7_str()
    aid = uuid7_str()
    quote = "Public transit reduces urban congestion"
    ans = f"[synthetic_input; not an accuracy measurement] {quote} across metropolitan corridors."
    q_start = ans.index(quote)
    q_end = q_start + len(quote)

    async with factory_a() as db, db.begin():
        db.add(
            Submission(
                id=sid,
                user_id=uid,
                skill="writing",
                task="task2",
                mode="daily",
                prompt="[synthetic_input; not an accuracy measurement] Discuss public transit investment.",
                answer=ans,
                answer_sha256=sha256_hex(ans),
                answer_code_points=len(ans),
                consent_cloud_text=False,
                created_at=t0,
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
                created_at=t0,
            )
        )
        await db.flush()
        db.add(
            AssessmentJob(
                id=job_id,
                user_id=uid,
                assessment_id=aid,
                state="queued",
                attempt_count=0,
                max_attempts=3,
                next_attempt_at=t0,
                reconciled_count=0,
                created_at=t0,
                updated_at=t0,
            )
        )

    old_claimed_evt = asyncio.Event()
    release_old_evt = asyncio.Event()
    captured_old_lease: dict[str, str] = {}

    class _HeldOldExaminer:
        provider_id = "deterministic-synthetic-stub"
        is_fixture = True
        model_family = "fixture"

        async def evaluate(
            self,
            _inp: BlindScoringInput,
            *,
            consent_cloud_text: bool,
            examiner_role: str = "examiner_a",
            repair_feedback: str | None = None,
        ) -> RawExaminerEvaluation:
            async with factory_a() as check_db:
                row = (await check_db.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))).scalar_one()
                assert row.state == "processing"
                assert row.lease_owner is not None
                captured_old_lease["token"] = row.lease_owner
            old_claimed_evt.set()
            await asyncio.wait_for(release_old_evt.wait(), timeout=5.0)
            return RawExaminerEvaluation(
                model_id="deterministic-synthetic-stub-v1",
                criteria=[
                    RawCriterionScore(code=c, band=Decimal("4.0"), rationale="STALE_OLD_WORKER_MUST_BE_FENCED")
                    for c in ("TR", "CC", "LR", "GRA")
                ],
                evidence=[RawEvidenceItem("ev-stale", "TR", quote, q_start, q_end, "Stale comment.")],
            )

    class _FreshNewExaminer:
        provider_id = "deterministic-synthetic-stub"
        is_fixture = True
        model_family = "fixture"

        async def evaluate(
            self,
            _inp: BlindScoringInput,
            *,
            consent_cloud_text: bool,
            examiner_role: str = "examiner_a",
            repair_feedback: str | None = None,
        ) -> RawExaminerEvaluation:
            return RawExaminerEvaluation(
                model_id="deterministic-synthetic-stub-v1",
                criteria=[
                    RawCriterionScore(code=c, band=Decimal("7.0"), rationale="VALID_NEW_WORKER_COMMITTED_RESULT")
                    for c in ("TR", "CC", "LR", "GRA")
                ],
                evidence=[RawEvidenceItem("ev-valid", "TR", quote, q_start, q_end, "Valid committed comment.")],
            )

    worker_old = AssessmentWorker(
        session_factory=factory_a,
        examiner_resolver=lambda _pid, **_kw: _HeldOldExaminer(),
        worker_id="pg-worker-old",
        lease_ttl_seconds=5,
    )
    worker_new = AssessmentWorker(
        session_factory=factory_b,
        examiner_resolver=lambda _pid, **_kw: _FreshNewExaminer(),
        worker_id="pg-worker-new",
        lease_ttl_seconds=30,
    )

    old_task = asyncio.create_task(worker_old.process_one(target_job_id=job_id, now=t0))
    await asyncio.wait_for(old_claimed_evt.wait(), timeout=5.0)

    # Expire old worker's lease, reconcile on session B, and let worker_new claim & commit valid 7.0 result
    t_expired = t0 + timedelta(seconds=30)
    reconciled = await worker_new.reconcile_stale_leases(now=t_expired)
    assert reconciled == 1

    new_outcome = await worker_new.process_one(target_job_id=job_id, now=t_expired + timedelta(seconds=15))
    assert new_outcome.processed is True
    assert new_outcome.final_state == "succeeded"

    # Release old worker so its `_materialize_success` write attempt races with its revoked lease_token
    release_old_evt.set()
    old_outcome = await asyncio.wait_for(old_task, timeout=5.0)
    assert old_outcome.processed is False
    assert old_outcome.final_state == "stale_fenced"
    assert old_outcome.reason_code == "lease_lost"

    # Also exercise direct `_materialize_success` and `_transition_non_success` fencing with the revoked token
    stale_result = MaterializedAssessmentResult(
        quality="provisional",
        overall_estimate=Decimal("4.0"),
        criteria=[
            ValidatedCriterionResult(code=c, band=Decimal("4.0"), rationale="STALE_DIRECT_WRITE", rationale_vi=None)
            for c in ("TR", "CC", "LR", "GRA")
        ],
        evidence=[
            VerifiedTextEvidence(
                id="ev-stale-direct",
                criterion="TR",
                quote=quote,
                start=q_start,
                end=q_end,
                comment="Stale direct write",
            )
        ],
        limitations=[MANDATORY_SINGLE_TASK_LIMITATION],
        version_rubric="sw-rubric-v1",
        version_protocol="sw-blind-protocol-v1",
        version_model="deterministic-synthetic-stub-v1",
        version_calibration=None,
    )
    direct_mat = await worker_old._materialize_success(
        job_id=job_id,
        lease_token=captured_old_lease["token"],
        assessment_id=aid,
        result=stale_result,
        now=t_expired + timedelta(seconds=20),
    )
    assert direct_mat.processed is False
    assert direct_mat.final_state == "stale_fenced"

    direct_non_succ = await worker_old._transition_non_success(
        job_id=job_id,
        lease_token=captured_old_lease["token"],
        new_state="failed",
        reason_code="internal_scoring_error",
        retry_after_seconds=None,
        now=t_expired + timedelta(seconds=21),
    )
    assert direct_non_succ.processed is False
    assert direct_non_succ.final_state == "stale_fenced"

    # Verify PostgreSQL contains ONLY worker_new's valid committed 7.0 result
    async with factory_a() as db:
        final_job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))).scalar_one()
        final_ass = (await db.execute(select(Assessment).where(Assessment.id == aid))).scalar_one()
        crit_rows = (
            await db.execute(
                select(AssessmentCriterion)
                .where(AssessmentCriterion.assessment_id == aid)
                .order_by(AssessmentCriterion.position.asc())
            )
        ).scalars().all()
        ev_rows = (
            await db.execute(select(AssessmentEvidence).where(AssessmentEvidence.assessment_id == aid))
        ).scalars().all()

        assert final_job.state == "succeeded"
        assert final_job.lease_owner is None
        assert final_ass.is_materialized is True
        assert final_ass.quality == "provisional"
        assert final_ass.overall_estimate == Decimal("7.0")
        assert len(crit_rows) == 4
        assert all(c.band == Decimal("7.0") and c.rationale == "VALID_NEW_WORKER_COMMITTED_RESULT" for c in crit_rows)
        assert len(ev_rows) == 1
        assert ev_rows[0].evidence_key == "ev-valid"


# ==============================================================================
# Section 2: True Two-OS-Process (`subprocess.Popen` / Distinct OS PIDs)
# PostgreSQL 16 Concurrency & Online Alembic Harness (`BE-008`, `BE-010`, `BE-12-005`)
# ==============================================================================
_CLOUD_SECRET_ENV_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "AZURE_SPEECH_KEY",
    "CLAUDE_API_KEY",
)


def _child_script_path() -> str:
    from pathlib import Path

    return str(Path(__file__).resolve().parent / "_pg_multiprocess_child.py")


def _build_scrubbed_child_env(*, pg_dsn: str | None = None) -> dict[str, str]:
    from pathlib import Path

    env = os.environ.copy()
    for key in _CLOUD_SECRET_ENV_KEYS:
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    api_root = str(Path(__file__).resolve().parents[1])
    repo_root = str(Path(__file__).resolve().parents[3])
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [api_root, repo_root] + ([existing_pp] if existing_pp else [])
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)
    if pg_dsn is not None:
        env["SW_TEST_POSTGRES_DSN"] = pg_dsn
    else:
        env.pop("SW_TEST_POSTGRES_DSN", None)
    return env


def _spawn_tracked_child(
    args: list[str],
    *,
    env: dict[str, str],
    tracked_procs: list[Any],
) -> Any:
    import subprocess
    import sys

    script = _child_script_path()
    if not os.path.exists(script):
        raise FileNotFoundError(f"Missing child worker script: {script}")
    proc = subprocess.Popen(
        [sys.executable, "-B", script, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
        env=env,
    )
    tracked_procs.append(proc)
    return proc


def _cleanup_tracked_children(tracked_procs: list[Any]) -> None:
    """Stop ONLY exact child PIDs spawned by this harness (NEVER global process kill)."""
    import subprocess

    for proc in tracked_procs:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3.0)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def _read_child_json_line(proc: Any, *, step_label: str) -> dict[str, Any]:
    import json

    assert proc.stdout is not None
    line = proc.stdout.readline()
    if not line:
        stderr_out = proc.stderr.read() if proc.stderr is not None else ""
        raise RuntimeError(
            f"Child PID {proc.pid} exited prematurely before {step_label} "
            f"(returncode={proc.poll()}): {stderr_out.strip()}"
        )
    return dict(json.loads(line))


def _send_child_signal(proc: Any, signal_line: str = "GO") -> None:
    assert proc.stdin is not None
    proc.stdin.write(f"{signal_line}\n")
    proc.stdin.flush()


async def _ensure_online_pg_alembic_head(pg_url: str) -> None:
    """Apply online Alembic `upgrade head` against validated disposable PostgreSQL 16 DSN."""
    import subprocess
    import sys
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[3]
    env = _build_scrubbed_child_env(pg_dsn=pg_url)
    env["DATABASE_URL"] = pg_url
    res = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Online PostgreSQL Alembic upgrade head failed (rc={res.returncode}): {res.stderr}")


@pytest.mark.unit
def test_multiprocess_harness_ipc_barrier_and_pid_isolation_self_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dry-run multi-PID IPC barrier & secret-scrubbing unit test (`BE-12-005`).
    Verifies two separate OS Python processes (`PID_A != PID_B != parent_pid`), cloud key scrubbing,
    READY/GO barrier synchronization, and exact-PID cleanup WITHOUT probing port 5432 or claiming
    PostgreSQL row-locking on SQLite.
    """
    monkeypatch.setenv("GROQ_API_KEY", "gsk_must_not_leak_to_child")
    monkeypatch.setenv("OPENAI_DUMMY", "ignored")
    env = _build_scrubbed_child_env(pg_dsn=None)
    assert "GROQ_API_KEY" not in env
    assert "SW_TEST_POSTGRES_DSN" not in env

    tracked: list[Any] = []
    try:
        proc_a = _spawn_tracked_child(["--mode", "ipc_barrier_self_test", "--tag", "child-a"], env=env, tracked_procs=tracked)
        proc_b = _spawn_tracked_child(["--mode", "ipc_barrier_self_test", "--tag", "child-b"], env=env, tracked_procs=tracked)

        ready_a = _read_child_json_line(proc_a, step_label="READY_A")
        ready_b = _read_child_json_line(proc_b, step_label="READY_B")
        assert ready_a["event"] == "READY"
        assert ready_b["event"] == "READY"
        assert ready_a["os_pid"] != ready_b["os_pid"]
        assert ready_a["os_pid"] != os.getpid()
        assert ready_b["os_pid"] != os.getpid()
        assert ready_a["cloud_keys_present"] is False
        assert ready_b["cloud_keys_present"] is False

        # Release both OS processes simultaneously across the barrier
        _send_child_signal(proc_a, "GO")
        _send_child_signal(proc_b, "GO")

        res_a = _read_child_json_line(proc_a, step_label="RESULT_A")
        res_b = _read_child_json_line(proc_b, step_label="RESULT_B")
        assert res_a["event"] == "RESULT" and res_a["tag"] == "child-a"
        assert res_b["event"] == "RESULT" and res_b["tag"] == "child-b"
        assert proc_a.wait(timeout=5.0) == 0
        assert proc_b.wait(timeout=5.0) == 0
    finally:
        _cleanup_tracked_children(tracked)


@pytest.mark.postgres
async def test_postgres_online_alembic_upgrade_downgrade_roundtrip(
    isolated_disposable_pg_dsn: str,
) -> None:
    """BE-12-005: Verify live PostgreSQL 16 identity and online Alembic `upgrade head -> downgrade base -> upgrade head`
    (including `0004` + overage-safe downgrade) on a disposable PostgreSQL 16 database.
    """
    import subprocess
    import sys
    from pathlib import Path

    from sqlalchemy import text

    pg_url = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    repo_root = Path(__file__).resolve().parents[3]
    env = _build_scrubbed_child_env(pg_dsn=pg_url)
    env["DATABASE_URL"] = pg_url

    engine = build_async_engine(pg_url)
    try:
        async with engine.connect() as conn:
            ver_row = (await conn.execute(text("SELECT version(), current_database()"))).one()
            pg_ver = str(ver_row[0])
            curr_db = str(ver_row[1]).lower()
            assert "PostgreSQL" in pg_ver
            assert "test" in curr_db or "disposable" in curr_db
    finally:
        await engine.dispose()

    for cmd in (["downgrade", "base"], ["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
        res = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", *cmd],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"PostgreSQL Alembic {cmd} failed: {res.stderr}"


@pytest.mark.postgres
async def test_postgres_multiprocess_skip_locked_disjoint_job_claims(
    isolated_disposable_pg_dsn: str,
) -> None:
    """BE-12-005: Two separate OS Python processes (`PID_A != PID_B`, `pg_backend_pid_a != pg_backend_pid_b`)
    race `AssessmentWorker.claim_next_job()` via PostgreSQL `FOR UPDATE SKIP LOCKED`.
    """
    pg_url = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    await _ensure_online_pg_alembic_head(pg_url)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    uid = uuid7_str()
    job_1 = uuid7_str()
    job_2 = uuid7_str()
    job_3 = uuid7_str()
    now = utc_now()
    ans = "[synthetic_input; not an accuracy measurement] Multi-PID PostgreSQL SKIP LOCKED claim verification."
    tracked: list[Any] = []

    try:
        async with factory() as db, db.begin():
            db.add(
                User(
                    id=uid,
                    email=f"mp-claim-{uuid4().hex}@example.invalid",
                    display_name="PG MultiPID Claim Tester",
                    password_hash=hash_password("TempPass123!"),
                    role="user",
                    locale="en",
                    is_active=True,
                    created_at=now,
                )
            )
            await db.flush()
            for jid in (job_1, job_2, job_3):
                sid = uuid7_str()
                aid = uuid7_str()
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
                        state="queued",
                        attempt_count=0,
                        max_attempts=3,
                        next_attempt_at=now,
                        reconciled_count=0,
                        created_at=now,
                        updated_at=now,
                    )
                )

        env = _build_scrubbed_child_env(pg_dsn=pg_url)
        # 1. Both OS PIDs race for the SAME target job_1 -> exactly 1 claims, 1 gets None
        p1 = _spawn_tracked_child(["--mode", "claim_job", "--target-job-id", job_1], env=env, tracked_procs=tracked)
        p2 = _spawn_tracked_child(["--mode", "claim_job", "--target-job-id", job_1], env=env, tracked_procs=tracked)
        r1 = _read_child_json_line(p1, step_label="CLAIM_READY_1")
        r2 = _read_child_json_line(p2, step_label="CLAIM_READY_2")
        assert r1["os_pid"] != r2["os_pid"]
        assert r1["pg_backend_pid"] != r2["pg_backend_pid"]

        _send_child_signal(p1, "GO")
        _send_child_signal(p2, "GO")
        out1 = _read_child_json_line(p1, step_label="CLAIM_RES_1")
        out2 = _read_child_json_line(p2, step_label="CLAIM_RES_2")
        claimed_ids = [o["claimed_job_id"] for o in (out1, out2) if o["claimed_job_id"] is not None]
        assert claimed_ids == [job_1]
        assert p1.wait(timeout=5.0) == 0
        assert p2.wait(timeout=5.0) == 0

        # 2. Both OS PIDs race general queue claim across 2 remaining queued jobs -> disjoint non-null claims via SKIP LOCKED
        p3 = _spawn_tracked_child(["--mode", "claim_job"], env=env, tracked_procs=tracked)
        p4 = _spawn_tracked_child(["--mode", "claim_job"], env=env, tracked_procs=tracked)
        r3 = _read_child_json_line(p3, step_label="CLAIM_READY_3")
        r4 = _read_child_json_line(p4, step_label="CLAIM_READY_4")
        assert r3["os_pid"] != r4["os_pid"]
        assert r3["pg_backend_pid"] != r4["pg_backend_pid"]

        _send_child_signal(p3, "GO")
        _send_child_signal(p4, "GO")
        out3 = _read_child_json_line(p3, step_label="CLAIM_RES_3")
        out4 = _read_child_json_line(p4, step_label="CLAIM_RES_4")
        assert out3["claimed_job_id"] is not None
        assert out4["claimed_job_id"] is not None
        assert out3["claimed_job_id"] != out4["claimed_job_id"]
        assert p3.wait(timeout=5.0) == 0
        assert p4.wait(timeout=5.0) == 0
    finally:
        _cleanup_tracked_children(tracked)
        await engine.dispose()


@pytest.mark.postgres
async def test_postgres_multiprocess_be008_quota_reservation_ceiling(
    isolated_disposable_pg_dsn: str,
) -> None:
    """BE-008 & BE-12-005: Two separate OS Python processes (`PID_A != PID_B`, `pg_backend_pid_a != pg_backend_pid_b`)
    race `QuotaManager.reserve(..., amount=60)` against `budget_limit=100` under PostgreSQL `SELECT ... FOR UPDATE`:
    exactly 1 PID reserves, 1 PID receives `QuotaExhaustedError`, `reserved_usage == 60`, `active_in_flight == 1`.
    """
    pg_url = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    await _ensure_online_pg_alembic_head(pg_url)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    qm = QuotaManager(factory)
    uid = uuid7_str()
    scope_tag = uuid7_str()[:8]
    now = utc_now()
    tracked: list[Any] = []

    try:
        async with factory() as db, db.begin():
            db.add(
                User(
                    id=uid,
                    email=f"mp-be008-{uuid4().hex}@example.invalid",
                    display_name="PG MultiPID Quota Tester",
                    password_hash=hash_password("TempPass123!"),
                    role="user",
                    locale="en",
                    is_active=True,
                    created_at=now,
                )
            )

        ledger_id = await qm.ensure_ledger(
            stable_resource_key=f"mp-ceil-{scope_tag}",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
            max_concurrent=4,
        )

        env = _build_scrubbed_child_env(pg_dsn=pg_url)
        proc_a = _spawn_tracked_child(
            [
                "--mode",
                "reserve_ceiling",
                "--ledger-id",
                str(ledger_id),
                "--user-id",
                uid,
                "--usage-event-key",
                f"mp-ceil-a-{scope_tag}",
                "--amount",
                "60",
            ],
            env=env,
            tracked_procs=tracked,
        )
        proc_b = _spawn_tracked_child(
            [
                "--mode",
                "reserve_ceiling",
                "--ledger-id",
                str(ledger_id),
                "--user-id",
                uid,
                "--usage-event-key",
                f"mp-ceil-b-{scope_tag}",
                "--amount",
                "60",
            ],
            env=env,
            tracked_procs=tracked,
        )

        ready_a = _read_child_json_line(proc_a, step_label="BE008_READY_A")
        ready_b = _read_child_json_line(proc_b, step_label="BE008_READY_B")
        assert ready_a["os_pid"] != ready_b["os_pid"]
        assert ready_a["os_pid"] != os.getpid()
        assert ready_b["os_pid"] != os.getpid()
        assert ready_a["pg_backend_pid"] != ready_b["pg_backend_pid"]

        _send_child_signal(proc_a, "GO")
        _send_child_signal(proc_b, "GO")

        res_a = _read_child_json_line(proc_a, step_label="BE008_RESULT_A")
        res_b = _read_child_json_line(proc_b, step_label="BE008_RESULT_B")
        assert sorted([res_a["outcome"], res_b["outcome"]]) == ["exhausted", "reserved"]
        assert proc_a.wait(timeout=5.0) == 0
        assert proc_b.wait(timeout=5.0) == 0

        snap = await qm.get_ledger_snapshot(ledger_id)
        assert snap["reserved_usage"] == 60
        assert snap["active_in_flight"] == 1
    finally:
        _cleanup_tracked_children(tracked)
        await engine.dispose()


@pytest.mark.postgres
async def test_postgres_multiprocess_be010_stale_lease_writer_fenced(
    isolated_disposable_pg_dsn: str,
) -> None:
    """BE-010, BE-12-001, BE-12-003, & BE-12-005:
    PID A claims job lease and pauses before materializing; lease expires and PID B reconciles, claims,
    and commits `7.0` result; PID A wakes up in its separate OS process and attempts `_materialize_success`
    and `_transition_non_success` with its old fencing token -> fenced (`stale_fenced` / `lease_lost`),
    PostgreSQL retains PID B's `7.0` result, `OutboxEvent.dispatched_at IS NOT NULL`, & clean ledger.
    """
    from app.db.models import OutboxEvent

    pg_url = validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))
    await _ensure_online_pg_alembic_head(pg_url)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    uid = uuid7_str()
    sid = uuid7_str()
    aid = uuid7_str()
    job_id = uuid7_str()
    t0 = utc_now()
    quote = "Public transit reduces urban congestion"
    ans = f"[synthetic_input; not an accuracy measurement] {quote} across metropolitan corridors."
    tracked: list[Any] = []

    try:
        async with factory() as db, db.begin():
            db.add(
                User(
                    id=uid,
                    email=f"mp-be010-{uuid4().hex}@example.invalid",
                    display_name="PG MultiPID Fencing Tester",
                    password_hash=hash_password("TempPass123!"),
                    role="user",
                    locale="en",
                    is_active=True,
                    created_at=t0,
                )
            )
            await db.flush()
            db.add(
                Submission(
                    id=sid,
                    user_id=uid,
                    skill="writing",
                    task="task2",
                    mode="daily",
                    prompt="[synthetic_input; not an accuracy measurement] Discuss public transit investment.",
                    answer=ans,
                    answer_sha256=sha256_hex(ans),
                    answer_code_points=len(ans),
                    consent_cloud_text=False,
                    created_at=t0,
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
                    created_at=t0,
                )
            )
            await db.flush()
            db.add(
                AssessmentJob(
                    id=job_id,
                    user_id=uid,
                    assessment_id=aid,
                    state="queued",
                    attempt_count=0,
                    max_attempts=3,
                    next_attempt_at=t0,
                    reconciled_count=0,
                    created_at=t0,
                    updated_at=t0,
                )
            )
            await db.flush()
            db.add(
                OutboxEvent(
                    event_type="assessment.requested",
                    job_id=job_id,
                    payload_json='{"synthetic": true}',
                    created_at=t0,
                    dispatched_at=None,
                )
            )

        env = _build_scrubbed_child_env(pg_dsn=pg_url)

        # 1. PID A claims job lease (`lease_ttl_seconds=5`) and pauses holding its old fencing token
        proc_a = _spawn_tracked_child(
            [
                "--mode",
                "stale_lease_holder",
                "--target-job-id",
                job_id,
                "--assessment-id",
                aid,
            ],
            env=env,
            tracked_procs=tracked,
        )
        claimed_a = _read_child_json_line(proc_a, step_label="BE010_CLAIMED_A")
        assert claimed_a["event"] == "CLAIMED"
        assert claimed_a["lease_token"].startswith("mp-pid-a:")

        # 2. Separate OS PID B reconciles expired lease, claims attempt 2, and commits authoritative 7.0 result
        proc_b = _spawn_tracked_child(
            [
                "--mode",
                "lease_takeover_committer",
                "--target-job-id",
                job_id,
            ],
            env=env,
            tracked_procs=tracked,
        )
        ready_b = _read_child_json_line(proc_b, step_label="BE010_READY_B")
        assert claimed_a["os_pid"] != ready_b["os_pid"]
        assert claimed_a["pg_backend_pid"] != ready_b["pg_backend_pid"]

        _send_child_signal(proc_b, "GO")
        res_b = _read_child_json_line(proc_b, step_label="BE010_RESULT_B")
        assert res_b["reconciled"] >= 1
        assert res_b["final_state"] == "succeeded"
        assert proc_b.wait(timeout=5.0) == 0

        # 3. Wake PID A -> attempts `_materialize_success` (4.0) & `_transition_non_success` (`failed`) with old token
        _send_child_signal(proc_a, "RESUME_STALE_WRITE")
        res_a = _read_child_json_line(proc_a, step_label="BE010_RESULT_A")
        assert res_a["materialize_state"] == "stale_fenced"
        assert res_a["materialize_reason"] == "lease_lost"
        assert res_a["transition_state"] == "stale_fenced"
        assert res_a["transition_reason"] == "lease_lost"
        assert proc_a.wait(timeout=5.0) == 0

        # 4. Verify PostgreSQL retains PID B's 7.0 result and clean OutboxEvent dispatch stamp
        async with factory() as db:
            final_job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))).scalar_one()
            final_ass = (await db.execute(select(Assessment).where(Assessment.id == aid))).scalar_one()
            crit_rows = (
                await db.execute(
                    select(AssessmentCriterion)
                    .where(AssessmentCriterion.assessment_id == aid)
                    .order_by(AssessmentCriterion.position.asc())
                )
            ).scalars().all()
            ob_row = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == job_id))).scalar_one()

            assert final_job.state == "succeeded"
            assert final_job.lease_owner is None
            assert final_ass.is_materialized is True
            assert final_ass.overall_estimate == Decimal("7.0")
            assert len(crit_rows) == 4
            assert all(c.band == Decimal("7.0") and c.rationale == "VALID_MP_PID_B_RESULT" for c in crit_rows)
            assert ob_row.dispatched_at is not None
    finally:
        _cleanup_tracked_children(tracked)
        await engine.dispose()
