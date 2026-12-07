"""Remediation TDD regression suite for `BE-006`, `BE-007` (H5), `BE-008` (H6), `BE-009`, and `BE-010`.

All synthetic test inputs carry `synthetic_input; not an accuracy measurement`.
Zero live cloud calls and zero unsolicited port-5432 probes are permitted.
"""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.models import (
    Assessment,
    AssessmentCriterion,
    AssessmentEvidence,
    AssessmentJob,
    QuotaLedger,
    QuotaReservation,
    Submission,
    UsageEvent,
)
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.security import sha256_hex
from app.worker import create_worker_from_settings
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from services.providers.base import (
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.quota.manager import QuotaError, QuotaExhaustedError, QuotaManager
from services.scoring.engine import MaterializedAssessmentResult, ValidatedCriterionResult
from services.scoring.invariants import MANDATORY_SINGLE_TASK_LIMITATION
from services.scoring.prompts import BlindScoringInput
from services.verifier.text_verifier import VerifiedTextEvidence
from services.worker.runner import AssessmentWorker


def _valid_eval(
    answer: str,
    *,
    model_id: str = "groq:llama-3.3-70b-versatile",
    band: str = "6.5",
    rationale: str = "Addresses prompt with coherent structure.",
    bad_quote: bool = False,
) -> RawExaminerEvaluation:
    quote = "NON_EXISTENT_QUOTE_REQUIRING_REPAIR" if bad_quote else answer[:24]
    return RawExaminerEvaluation(
        model_id=model_id,
        criteria=[
            RawCriterionScore(code=code, band=Decimal(band), rationale=rationale)
            for code in ("TR", "CC", "LR", "GRA")
        ],
        evidence=[
            RawEvidenceItem(
                id="ev-tr-1",
                criterion="TR",
                quote=quote,
                start=0,
                end=len(quote),
                comment="Grounded span.",
            )
        ],
    )


async def _create_job_bundle(
    session_factory: Any,
    *,
    user_id: str,
    mode: str = "daily",
    consent_cloud_text: bool = True,
    provider_id: str | None = "groq",
    max_attempts: int = 3,
    answer: str = "[synthetic_input; not an accuracy measurement] Public transit investment lowers urban traffic delays.",
) -> tuple[str, str, str]:
    now = utc_now()
    sid = uuid7_str()
    aid = uuid7_str()
    jid = uuid7_str()
    prompt = "[synthetic_input; not an accuracy measurement] Discuss public transit vs road expansion."
    async with session_factory() as db, db.begin():
        db.add(
            Submission(
                id=sid,
                user_id=user_id,
                skill="writing",
                task="task2",
                mode=mode,
                prompt=prompt,
                answer=answer,
                answer_sha256=sha256_hex(answer),
                answer_code_points=len(answer),
                consent_cloud_text=consent_cloud_text,
                provider_id=provider_id,
                locale="en",
                created_at=now,
            )
        )
        await db.flush()
        db.add(
            Assessment(
                id=aid,
                user_id=user_id,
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
                user_id=user_id,
                assessment_id=aid,
                state="queued",
                attempt_count=0,
                max_attempts=max_attempts,
                next_attempt_at=now,
                reconciled_count=0,
                created_at=now,
                updated_at=now,
            )
        )
    return sid, aid, jid


class _FakeCloudExaminer:
    """Controllable cloud ExaminerPort double (zero network I/O)."""

    def __init__(
        self,
        provider_id: str,
        fn: Any,
        *,
        model_family: str = "meta-llama",
    ) -> None:
        self.provider_id = provider_id
        self.model_family = model_family
        self.is_fixture = False
        self._fn = fn
        self.calls: list[dict[str, Any]] = []

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        call_info = {
            "provider_id": self.provider_id,
            "consent_cloud_text": consent_cloud_text,
            "examiner_role": examiner_role,
            "repair_feedback": repair_feedback,
            "call_index": len(self.calls) + 1,
        }
        self.calls.append(call_info)
        return await self._fn(inp, call_info)


# ==============================================================================
# 1. BE-007 (H5) — Actual usage > reservation, actual < reservation, 0, overage, idempotency
# ==============================================================================
@pytest.mark.unit
async def test_be007_commit_actual_greater_than_reservation_and_under_and_zero(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)

    # Case A: budget=100, reserve=60, actual=80 -> records 80 in ledger & event, releases exact 60 reserved
    l_over_res = await qm.ensure_ledger(
        stable_resource_key="h5-actual-80",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
        max_concurrent=2,
    )
    h80 = await qm.reserve(ledger_id=l_over_res, user_id=uid, usage_event_key="h5-ev-80", amount=60)
    await qm.mark_dispatch_started(h80.reservation_id)
    await qm.commit_usage(h80.reservation_id, actual_units=80, provider_reported_units=82)

    async with app.state.session_factory() as db:
        ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == l_over_res))).scalar_one()
        events = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == l_over_res))).scalars().all()
        assert ledger.app_observed_usage == 80
        assert ledger.provider_reported_usage == 82
        assert ledger.reserved_usage == 0
        assert ledger.active_in_flight == 0
        assert len(events) == 1
        assert events[0].app_observed_units == 80
        assert events[0].provider_reported_units == 82

    # Case B: budget=100, reserve=60, actual=40 -> records 40, releases full 60 reserved
    l_under = await qm.ensure_ledger(
        stable_resource_key="h5-actual-40",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
    )
    h40 = await qm.reserve(ledger_id=l_under, user_id=uid, usage_event_key="h5-ev-40", amount=60)
    await qm.mark_dispatch_started(h40.reservation_id)
    await qm.commit_usage(h40.reservation_id, actual_units=40)
    snap40 = await qm.get_ledger_snapshot(l_under)
    assert snap40["app_observed_usage"] == 40
    assert snap40["reserved_usage"] == 0
    assert snap40["active_in_flight"] == 0

    # Case C: budget=100, reserve=60, actual=0 -> records 0, releases full 60 reserved
    l_zero = await qm.ensure_ledger(
        stable_resource_key="h5-actual-0",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=uid,
        budget_limit=100,
    )
    h0 = await qm.reserve(ledger_id=l_zero, user_id=uid, usage_event_key="h5-ev-0", amount=60)
    await qm.mark_dispatch_started(h0.reservation_id)
    await qm.commit_usage(h0.reservation_id, actual_units=0)
    snap0 = await qm.get_ledger_snapshot(l_zero)
    assert snap0["app_observed_usage"] == 0
    assert snap0["reserved_usage"] == 0
    assert snap0["active_in_flight"] == 0
    async with app.state.session_factory() as db:
        ev0 = (await db.execute(select(UsageEvent).where(UsageEvent.ledger_id == l_zero))).scalar_one()
        assert ev0.app_observed_units == 0


@pytest.mark.integration
async def test_be007_alembic_0003_overage_above_budget_and_duplicate_idempotency(
    tmp_path: Path,
) -> None:
    """Verify Alembic migration `0001 -> 0002 -> 0003` allows actual=120 overage on budget=100,
    computes `overage_usage == 20`, blocks subsequent `reserve()`, keeps duplicate commits idempotent,
    rejects cross-user/ledger key reuse, and never blind-refunds post-dispatch timeouts.
    """
    mig_db = tmp_path / "alembic_0003.db"
    db_url = f"sqlite+aiosqlite:///{mig_db.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
    )
    # Verify 0003 downgrade -> upgrade round-trip on SQLite batch_alter_table as well
    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0002_b4_byok_and_quota_tables"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
    )
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    u1 = accounts[0]["user_id"]
    u2 = accounts[1]["user_id"]

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        qm = QuotaManager(factory)
        ledger_id = await qm.ensure_ledger(
            stable_resource_key="h5-overage-120",
            modality_meter="writing_text",
            period_bucket="2026-12-07",
            user_id=u1,
            budget_limit=100,
            max_concurrent=2,
        )
        other_ledger = await qm.ensure_ledger(
            stable_resource_key="h5-other-user",
            modality_meter="writing_text",
            period_bucket="2026-12-07",
            user_id=u2,
            budget_limit=100,
            max_concurrent=2,
        )

        handle = await qm.reserve(ledger_id=ledger_id, user_id=u1, usage_event_key="h5-overage-key", amount=60)
        await qm.mark_dispatch_started(handle.reservation_id)

        # Cannot call pre-dispatch release once dispatch_started_at is set!
        with pytest.raises(QuotaError) as exc_pre:
            await qm.release_pre_dispatch(handle.reservation_id)
        assert exc_pre.value.code == "post_dispatch_release_forbidden"

        # Commit overage: actual=120 > budget=100
        await qm.commit_usage(handle.reservation_id, actual_units=120)
        # Duplicate commit / retry callback MUST be 100% idempotent
        await qm.commit_usage(handle.reservation_id, actual_units=120)

        snap = await qm.get_ledger_snapshot(ledger_id)
        assert snap["app_observed_usage"] == 120
        assert snap["reserved_usage"] == 0
        assert snap["active_in_flight"] == 0
        assert snap["overage_usage"] == 20

        # Cross-user / cross-ledger replay rejected without cross-deduction
        with pytest.raises(QuotaError) as exc_cross:
            await qm.reserve(ledger_id=other_ledger, user_id=u2, usage_event_key="h5-overage-key", amount=10)
        assert exc_cross.value.code == "usage_event_key_conflict"
        assert (await qm.get_ledger_snapshot(other_ledger))["reserved_usage"] == 0

        # Subsequent reserve() on over-budget ledger MUST fail per admission policy
        with pytest.raises(QuotaExhaustedError):
            await qm.reserve(ledger_id=ledger_id, user_id=u1, usage_event_key="h5-after-overage", amount=1)

        # Post-dispatch timeout holds unknown_reconcile_usage=60 (never auto-zeroed!)
        ledger_to = await qm.ensure_ledger(
            stable_resource_key="h5-timeout-60",
            modality_meter="writing_text",
            period_bucket="2026-12-07",
            user_id=u1,
            budget_limit=100,
        )
        h_to = await qm.reserve(ledger_id=ledger_to, user_id=u1, usage_event_key="h5-to-key", amount=60)
        await qm.mark_dispatch_started(h_to.reservation_id)
        st = await qm.reconcile_failure_or_crash(h_to.reservation_id)
        assert st == "reconcile_pending_unknown_usage"
        snap_to = await qm.get_ledger_snapshot(ledger_to)
        assert snap_to["unknown_reconcile_usage"] == 60
        assert snap_to["reserved_usage"] == 0
    finally:
        await engine.dispose()


# ==============================================================================
# 2. BE-008 (H6) — Multi-process / multi-engine DB atomicity & PG SQL / DSN safety
# ==============================================================================
@pytest.mark.integration
async def test_be008_no_in_process_lock_and_two_independent_engines_never_lose_updates(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "h6_multiprocess_sim.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=True)
    uid = accounts[0]["user_id"]

    eng1 = build_async_engine(db_url)
    eng2 = build_async_engine(db_url)
    qm1 = QuotaManager(build_session_factory(eng1))
    qm2 = QuotaManager(build_session_factory(eng2))
    try:
        # Correctness MUST NOT rely on an in-process asyncio.Lock
        assert not hasattr(qm1, "_local_lock")

        ledger_id = await qm1.ensure_ledger(
            stable_resource_key="h6-shared-ledger",
            modality_meter="writing_text",
            period_bucket="2026-12-07",
            user_id=uid,
            budget_limit=100,
            max_concurrent=8,
        )
        handles = []
        for idx in range(6):
            qm = qm1 if idx % 2 == 0 else qm2
            h = await qm.reserve(ledger_id=ledger_id, user_id=uid, usage_event_key=f"h6-k-{idx}", amount=10)
            await qm.mark_dispatch_started(h.reservation_id)
            handles.append(h)

        # Concurrent commits across TWO independent engines/sessionmakers with different actual_units
        await asyncio.gather(
            *(
                (qm1 if i % 2 == 0 else qm2).commit_usage(handles[i].reservation_id, actual_units=15)
                for i in range(6)
            )
        )

        snap = await qm1.get_ledger_snapshot(ledger_id)
        assert snap["app_observed_usage"] == 90  # 6 * 15 == 90 (zero lost updates!)
        assert snap["reserved_usage"] == 0
        assert snap["active_in_flight"] == 0
    finally:
        await eng1.dispose()
        await eng2.dispose()


@pytest.mark.unit
async def test_be008_postgresql_dialect_compiles_for_update_and_dsn_guard_never_probes_5432(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_postgres_skip_locked import validate_disposable_postgres_dsn

    # 1. Unset SW_TEST_POSTGRES_DSN -> skips BEFORE touching any socket!
    monkeypatch.delenv("SW_TEST_POSTGRES_DSN", raising=False)

    def _forbidden_socket(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("FORBIDDEN_PORT_5432_PROBE")

    monkeypatch.setattr(socket, "create_connection", _forbidden_socket)
    with pytest.raises(pytest.skip.Exception, match="PG_RUNTIME_BLOCKED"):
        validate_disposable_postgres_dsn(os.environ.get("SW_TEST_POSTGRES_DSN"))

    # 2. Default scoring_sw DB name MUST be rejected before opening any connection
    with pytest.raises(RuntimeError, match="non-disposable database"):
        validate_disposable_postgres_dsn(
            "postgresql+asyncpg://sw_app:pw@127.0.0.1:5432/scoring_sw"
        )
    assert (
        validate_disposable_postgres_dsn(
            "postgresql+asyncpg://sw_app:pw@127.0.0.1:5432/scoring_sw_disposable_test"
        )
        == "postgresql+asyncpg://sw_app:pw@127.0.0.1:5432/scoring_sw_disposable_test"
    )

    # 3. Capture exact PostgreSQL SQL statements emitted by QuotaManager.commit_usage
    executed_pg_sql: list[str] = []

    class _FakeResult:
        def __init__(self, row: Any = None, rowcount: int = 1) -> None:
            self._row = row
            self.rowcount = rowcount

        def scalar_one(self) -> Any:
            return self._row

        def scalar_one_or_none(self) -> Any:
            return self._row

    class _FakeBegin:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *_exc: Any) -> bool:
            return False

    class _FakeBind:
        dialect = postgresql.dialect()

    class _FakePgSession:
        bind = _FakeBind()

        async def __aenter__(self) -> _FakePgSession:
            return self

        async def __aexit__(self, *_exc: Any) -> bool:
            return False

        def begin(self) -> _FakeBegin:
            return _FakeBegin()

        async def execute(self, stmt: Any) -> _FakeResult:
            compiled = str(stmt.compile(dialect=postgresql.dialect()))
            executed_pg_sql.append(compiled)
            if "FROM quota_reservations" in compiled:
                fake_res = QuotaReservation(
                    id="res-1",
                    ledger_id=42,
                    user_id="u-1",
                    usage_event_key="ev-1",
                    amount=60,
                    state="reserved",
                )
                return _FakeResult(row=fake_res)
            if "SELECT quota_ledgers.modality_meter" in compiled:
                return _FakeResult(row="writing_text")
            return _FakeResult(row=42, rowcount=1)

        def add(self, _obj: Any) -> None:
            return None

    qm_pg = QuotaManager(lambda: _FakePgSession())  # type: ignore[arg-type, return-value]
    await qm_pg.commit_usage("res-1", actual_units=80)

    joined_sql = "\n".join(executed_pg_sql)
    assert "FROM quota_ledgers" in joined_sql and "FOR UPDATE" in joined_sql
    assert "quota_ledgers.app_observed_usage +" in joined_sql
    assert "quota_ledgers.reserved_usage -" in joined_sql


# ==============================================================================
# 3. BE-006 — Runtime quota wiring & outbound cloud gate in AssessmentWorker
# ==============================================================================
@pytest.mark.integration
async def test_be006_worker_meters_every_cloud_outbound_call_primary_secondary_tiebreaker_and_repair(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)
    answer = "[synthetic_input; not an accuracy measurement] Public transit investment lowers urban traffic delays."

    # 1. Verify create_worker_from_settings wires QuotaManager and distinct dual resolvers
    cfg_dual = Settings(
        APP_ENV="test",
        DATABASE_URL=test_env["db_url"],
        ENABLE_DUAL_EXAMINER=True,
        GROQ_API_KEY="gsk_fake_test_only",
        OPENROUTER_API_KEY="sk-or-v1-fake_test_only",
    )
    w_from_cfg, eng_from_cfg = create_worker_from_settings(cfg_dual)
    try:
        assert getattr(w_from_cfg, "_quota_manager", None) is not None
        assert w_from_cfg._secondary_resolver is not None
        assert w_from_cfg._secondary_resolver is not w_from_cfg._examiner_resolver
    finally:
        await eng_from_cfg.dispose()

    # 2. Primary + Secondary + Tie-breaker + Repair (4 distinct outbound cloud calls -> 4 metered units!)
    # Primary disagrees with Secondary (6.0 vs 7.0) -> Tie-breaker agrees with 6.0 but gives bad quote -> Primary repairs quote!
    async def _primary_fn(inp: BlindScoringInput, info: dict[str, Any]) -> RawExaminerEvaluation:
        if info["repair_feedback"]:
            return _valid_eval(inp.answer, model_id="groq:llama-3.3-70b-versatile", band="6.0", bad_quote=False)
        return _valid_eval(inp.answer, model_id="groq:llama-3.3-70b-versatile", band="6.0", bad_quote=True)

    async def _secondary_fn(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(inp.answer, model_id="gemini:gemini-3.8-flash", band="7.0")

    async def _tie_fn(inp: BlindScoringInput, info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(
            inp.answer,
            model_id="openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
            band="6.0",
            bad_quote=not bool(info["repair_feedback"]),
        )

    ex_primary = _FakeCloudExaminer("groq", _primary_fn, model_family="meta-llama")
    ex_secondary = _FakeCloudExaminer("gemini", _secondary_fn, model_family="google")
    ex_tie = _FakeCloudExaminer("openrouter", _tie_fn, model_family="nvidia-nemotron")

    _, _, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
        answer=answer,
    )
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_primary,
        secondary_examiner_resolver=lambda _pid, **_kw: ex_secondary,
        tie_breaker_resolver=lambda _pid, **_kw: ex_tie,
        quota_manager=qm,
    )
    outcome = await worker.process_one(target_job_id=jid)
    assert outcome.processed is True
    assert outcome.final_state == "succeeded"

    total_outbound_calls = len(ex_primary.calls) + len(ex_secondary.calls) + len(ex_tie.calls)
    assert total_outbound_calls == 4  # primary + secondary + tie_breaker + repair

    async with app.state.session_factory() as db:
        events = (await db.execute(select(UsageEvent).where(UsageEvent.user_id == uid))).scalars().all()
        reservations = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == jid))
        ).scalars().all()
        assert len(events) == 4
        assert sum(e.app_observed_units for e in events) == 4
        assert len(reservations) == 4
        assert all(r.state == "committed" and r.dispatch_started_at is not None for r in reservations)


@pytest.mark.integration
async def test_be006_worker_consent_gate_exhaustion_401_halt_and_post_dispatch_timeout(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)

    # 1. consent_cloud_text=False MUST NEVER call cloud adapter or reserve quota!
    ex_consent = _FakeCloudExaminer("groq", lambda inp, _i: _valid_eval(inp.answer))
    _, _, j_no_consent = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=False,
        provider_id="groq",
    )
    w_consent = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_consent,
        quota_manager=qm,
    )
    out_nc = await w_consent.process_one(target_job_id=j_no_consent)
    assert out_nc.final_state == "failed"
    assert out_nc.reason_code == "consent_required"
    assert len(ex_consent.calls) == 0

    # 2. Local fixture examiner makes 0 cloud dispatches & 0 cloud quota reservations when consent_cloud_text=False
    fix_ex = DeterministicFixtureExaminer()
    _, _, j_fix = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=False,
        provider_id="deterministic-synthetic-stub",
    )
    w_fix = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: fix_ex,
        quota_manager=qm,
    )
    out_fix = await w_fix.process_one(target_job_id=j_fix)
    assert out_fix.final_state == "succeeded"
    assert fix_ex.call_count == 1

    # 3. 401/403 provider_auth_rejected -> halt_on_provider_auth_error + immediate failed (0 retries)
    async def _auth_fail(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderPolicyError("groq", "provider_auth_rejected", "401 Unauthorized")

    ex_401 = _FakeCloudExaminer("groq", _auth_fail)
    _, _, j_401 = await _create_job_bundle(app.state.session_factory, user_id=uid, consent_cloud_text=True)
    w_401 = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_401,
        quota_manager=qm,
    )
    out_401 = await w_401.process_one(target_job_id=j_401)
    assert out_401.final_state == "failed"
    assert out_401.reason_code == "provider_auth_rejected"
    async with app.state.session_factory() as db:
        r_401 = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_401))
        ).scalar_one()
        assert r_401.state == "provider_auth_halted"

    # 4. Post-dispatch timeout -> reconcile_pending_unknown_usage + 0 blind retries; also exhausts budget=1!
    async def _slow_timeout(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise TimeoutError("Upstream timed out after request left socket.")

    ex_to = _FakeCloudExaminer("gemini", _slow_timeout, model_family="gemini")
    _, _, j_to = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="gemini",
        max_attempts=3,
    )
    w_to = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_to,
        quota_manager=qm,
        quota_budget_limit=1,
    )
    out_to = await w_to.process_one(target_job_id=j_to)
    assert out_to.final_state == "failed"  # ZERO blind retries after outbound dispatch!
    assert len(ex_to.calls) == 1

    # Even if clock advances, job is terminal failed (0 retries) AND next job on gemini hits quota_exhausted!
    step_retry = await w_to.process_one(target_job_id=j_to, now=utc_now() + timedelta(hours=1))
    assert step_retry.processed is False
    assert len(ex_to.calls) == 1

    async with app.state.session_factory() as db:
        r_to = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_to))
        ).scalar_one()
        assert r_to.state == "reconcile_pending_unknown_usage"

    # Next job on exhausted gemini budget=1 (held by unknown_reconcile_usage=1) fails before calling adapter!
    _, _, j_exh = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="gemini",
    )
    out_exh = await w_to.process_one(target_job_id=j_exh)
    assert out_exh.final_state == "failed"
    assert out_exh.reason_code == "quota_exhausted"
    assert len(ex_to.calls) == 1  # Still 1: zero further calls made!

    # 5. Pre-dispatch failure strictly before mark_dispatch_started -> released_pre_dispatch (0 charge, 0 adapter calls)
    ex_pre_fail = _FakeCloudExaminer("openrouter", lambda inp, _i: _valid_eval(inp.answer), model_family="google")
    _, _, j_pre_fail = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="openrouter",
    )

    async def _abort_before_dispatch(_handle: Any) -> None:
        raise RuntimeError("Local serialization fault strictly before mark_dispatch_started")

    w_pre_fail = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_pre_fail,
        quota_manager=qm,
        pre_dispatch_hook=_abort_before_dispatch,
    )
    out_pre_fail = await w_pre_fail.process_one(target_job_id=j_pre_fail)
    assert out_pre_fail.final_state == "failed"
    assert len(ex_pre_fail.calls) == 0
    async with app.state.session_factory() as db:
        r_pre_fail = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_pre_fail))
        ).scalar_one()
        assert r_pre_fail.state == "released_pre_dispatch"
        assert r_pre_fail.dispatch_started_at is None

    # 6. Outer asyncio.wait_for cancellation AND post-dispatch network_error -> reconcile_pending_unknown_usage + 0 retries
    async def _hung_forever(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        await asyncio.sleep(5.0)
        raise AssertionError("unreachable")

    ex_hung = _FakeCloudExaminer("openrouter", _hung_forever, model_family="google")
    _, _, j_hung = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="openrouter",
        max_attempts=3,
    )
    w_hung = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_hung,
        quota_manager=qm,
        call_timeout_seconds=1.0,
    )
    out_hung = await w_hung.process_one(target_job_id=j_hung)
    assert out_hung.final_state == "failed"
    assert out_hung.reason_code == "worker_timeout"
    assert len(ex_hung.calls) == 1
    async with app.state.session_factory() as db:
        r_hung = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_hung))
        ).scalar_one()
        assert r_hung.state == "reconcile_pending_unknown_usage"

    async def _net_drop(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderTransientError("openrouter", "network_error", 15, "Socket reset mid-response")

    ex_net = _FakeCloudExaminer("openrouter", _net_drop, model_family="google")
    _, _, j_net = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="openrouter",
        max_attempts=3,
    )
    w_net = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_net,
        quota_manager=qm,
    )
    out_net = await w_net.process_one(target_job_id=j_net)
    assert out_net.final_state == "failed"
    assert out_net.reason_code == "network_error"
    assert len(ex_net.calls) == 1


# ==============================================================================
# 4. BE-009 — 429 retry budget, full Retry-After > 300s, and missing-config park
# ==============================================================================
@pytest.mark.integration
async def test_be009_rate_limit_429_respects_max_attempts_and_full_retry_after_gt_300s(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]

    async def _always_429(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderRateLimitError("groq", retry_after_seconds=600, message="Rate limit Retry-After 600s")

    ex_429 = _FakeCloudExaminer("groq", _always_429)
    _, _, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
        max_attempts=3,
    )
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_429,
    )

    t0 = utc_now()
    # Attempt 1 -> deferred with full >= 600s delay (NOT clamped to 300s!)
    s1 = await worker.process_one(target_job_id=jid, now=t0)
    assert s1.final_state == "deferred"
    assert s1.reason_code == "provider_rate_limited"
    assert len(ex_429.calls) == 1

    async with app.state.session_factory() as db:
        j_row1 = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        assert j_row1.retry_after_seconds is not None and j_row1.retry_after_seconds >= 600

    # At +310s (past old 300s cap, before 600s Retry-After): MUST NOT claim prematurely!
    s_early = await worker.process_one(target_job_id=jid, now=t0 + timedelta(seconds=310))
    assert s_early.processed is False
    assert len(ex_429.calls) == 1

    # Attempt 2 at +610s -> deferred
    t2 = t0 + timedelta(seconds=610)
    s2 = await worker.process_one(target_job_id=jid, now=t2)
    assert s2.final_state == "deferred"
    assert len(ex_429.calls) == 2

    # Attempt 3 at +1900s -> budget exhausted (attempt_count == 3 == max_attempts) -> terminal failed!
    t3 = t2 + timedelta(seconds=1300)
    s3 = await worker.process_one(target_job_id=jid, now=t3)
    assert s3.final_state == "failed"
    assert s3.reason_code == "provider_rate_limited"
    assert len(ex_429.calls) == 3

    # Attempt 4+ at +99999s -> 0 further claims or provider calls!
    s4 = await worker.process_one(target_job_id=jid, now=t3 + timedelta(hours=10))
    assert s4.processed is False
    assert len(ex_429.calls) == 3


@pytest.mark.integration
async def test_be009_missing_config_holds_park_without_looping_until_explicit_release(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    _, _, j_missing = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=False,
        provider_id=None,
    )
    t0 = utc_now()
    resolver_calls = 0

    def _missing_resolver(_pid: str | None, **_kw: Any) -> Any:
        nonlocal resolver_calls
        resolver_calls += 1
        raise ProviderMissingCredentialsError("default")

    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=_missing_resolver,
    )
    s1 = await worker.process_one(target_job_id=j_missing, now=t0)
    assert s1.final_state == "deferred"
    assert s1.reason_code == "missing_credentials"
    assert resolver_calls == 1

    # Immediate drain (`--once` second loop) AND +2h timer advance MUST NOT endlessly re-claim parked hold!
    assert (await worker.process_one(target_job_id=j_missing, now=t0)).processed is False
    assert (await worker.process_one(target_job_id=j_missing, now=t0 + timedelta(hours=2))).processed is False
    assert resolver_calls == 1

    # Explicit config signal wakes the held job cleanly
    released = await worker.release_config_holds(now=t0 + timedelta(hours=3))
    assert released >= 1
    w_ready = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: DeterministicFixtureExaminer(),
    )
    s_woke = await w_ready.process_one(target_job_id=j_missing, now=t0 + timedelta(hours=3))
    assert s_woke.final_state == "succeeded"

    # Policy error (disabled_by_policy) -> immediate terminal failed with 0 retries
    _, _, j_pol = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="claude",
    )
    pol_calls = 0

    def _disabled_resolver(_pid: str | None, **_kw: Any) -> Any:
        nonlocal pol_calls
        pol_calls += 1
        raise ProviderPolicyError("claude", "disabled_by_policy", "Paid provider disabled under free-only default.")

    w_pol = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=_disabled_resolver,
    )
    s_pol = await w_pol.process_one(target_job_id=j_pol)
    assert s_pol.final_state == "failed"
    assert s_pol.reason_code == "disabled_by_policy"
    assert (await w_pol.process_one(target_job_id=j_pol, now=utc_now() + timedelta(hours=2))).processed is False
    assert pol_calls == 1


# ==============================================================================
# 5. BE-010 — Lease fencing token, slow-worker race, crash phases, DB error isolation
# ==============================================================================
@pytest.mark.integration
async def test_be010_unique_lease_token_and_slow_worker_a_fenced_after_worker_b_completes(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)
    answer = "[synthetic_input; not an accuracy measurement] Public transit investment lowers urban traffic delays."
    _, aid, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
        answer=answer,
    )

    worker_a_entered = asyncio.Event()
    release_worker_a = asyncio.Event()

    async def _slow_a_fn(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        worker_a_entered.set()
        await asyncio.wait_for(release_worker_a.wait(), timeout=5.0)
        return _valid_eval(
            inp.answer,
            model_id="groq:stale-worker-a",
            band="4.0",
            rationale="STALE WORKER A SHOULD BE FENCED.",
        )

    async def _fast_b_fn(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(
            inp.answer,
            model_id="groq:authoritative-worker-b",
            band="7.5",
            rationale="AUTHORITATIVE WORKER B RESULT.",
        )

    ex_a = _FakeCloudExaminer("groq", _slow_a_fn)
    ex_b = _FakeCloudExaminer("groq", _fast_b_fn)

    t0 = utc_now()
    worker_a = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_a,
        quota_manager=qm,
        worker_id="shared-worker-name",
        lease_ttl_seconds=10,
        call_timeout_seconds=10.0,
    )
    # Even with the SAME worker_id string, Worker B gets a distinct per-claim fencing lease_token!
    worker_b = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_b,
        quota_manager=qm,
        worker_id="shared-worker-name",
        lease_ttl_seconds=10,
        call_timeout_seconds=10.0,
    )

    task_a = asyncio.create_task(worker_a.process_one(target_job_id=jid, now=t0))
    await asyncio.wait_for(worker_a_entered.wait(), timeout=5.0)

    async with app.state.session_factory() as db:
        claimed_row = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        assert claimed_row.lease_owner is not None
        assert claimed_row.lease_owner != "shared-worker-name"
        assert claimed_row.lease_owner.startswith("shared-worker-name:")

    # Lease expires at t0 + 10s -> Reaper reconciles at t0 + 15s -> Worker B claims & completes at t0 + 30s
    reaped = await worker_b.reconcile_stale_leases(now=t0 + timedelta(seconds=15))
    assert reaped == 1

    out_b = await worker_b.process_one(target_job_id=jid, now=t0 + timedelta(seconds=30))
    assert out_b.processed is True
    assert out_b.final_state == "succeeded"

    # Now Worker A wakes up late and tries to settle quota & overwrite result -> MUST abort cleanly!
    release_worker_a.set()
    out_a = await asyncio.wait_for(task_a, timeout=5.0)
    assert out_a.processed is False
    assert out_a.final_state == "stale_fenced"

    async with app.state.session_factory() as db:
        job_final = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        ass_final = (await db.execute(select(Assessment).where(Assessment.id == aid))).scalar_one()
        crits_final = (
            await db.execute(
                select(AssessmentCriterion)
                .where(AssessmentCriterion.assessment_id == aid)
                .order_by(AssessmentCriterion.position)
            )
        ).scalars().all()
        events = (await db.execute(select(UsageEvent).where(UsageEvent.user_id == uid))).scalars().all()

        assert job_final.state == "succeeded"
        assert ass_final.overall_estimate == Decimal("7.5")
        assert ass_final.version_model == "groq:authoritative-worker-b"
        assert all(c.rationale == "AUTHORITATIVE WORKER B RESULT." for c in crits_final)
        # Worker A's stale return MUST NOT have emitted a second committed UsageEvent!
        assert len(events) == 1


@pytest.mark.integration
async def test_be010_crash_phases_and_db_persistence_error_isolated_per_job(
    test_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)
    # 1. Crash BEFORE dispatch: claim + reserve without mark_dispatch_started -> reaper releases pre-dispatch!
    _, _, j_pre = await _create_job_bundle(app.state.session_factory, user_id=uid, provider_id="openrouter")
    t0 = utc_now()
    w = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: DeterministicFixtureExaminer(),
        quota_manager=qm,
        lease_ttl_seconds=10,
    )
    claimed_pre = await w.claim_next_job(target_job_id=j_pre, now=t0)
    assert claimed_pre is not None and claimed_pre.lease_token.startswith(f"{w.worker_id}:")
    l_pre = await qm.ensure_ledger(
        stable_resource_key="provider:openrouter",
        modality_meter="writing_text",
        period_bucket=t0.strftime("%Y-%m-%d"),
        user_id=uid,
        budget_limit=5,
    )
    r_pre = await qm.reserve(
        ledger_id=l_pre,
        user_id=uid,
        usage_event_key=f"crash-pre-{j_pre}",
        amount=1,
        job_id=j_pre,
    )
    assert await w.reconcile_stale_leases(now=t0 + timedelta(seconds=15)) == 1
    async with app.state.session_factory() as db:
        r_pre_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == r_pre.reservation_id))
        ).scalar_one()
        assert r_pre_row.state == "released_pre_dispatch"
    snap_pre = await qm.get_ledger_snapshot(l_pre)
    assert snap_pre["reserved_usage"] == 0 and snap_pre["unknown_reconcile_usage"] == 0

    # 2. Crash AFTER dispatch BEFORE persist: reaper holds unknown_reconcile_usage (zero blind refund)
    _, _, j_post = await _create_job_bundle(app.state.session_factory, user_id=uid, provider_id="openrouter")
    t0_post = utc_now()
    claimed_post = await w.claim_next_job(target_job_id=j_post, now=t0_post)
    assert claimed_post is not None
    r_post = await qm.reserve(
        ledger_id=l_pre,
        user_id=uid,
        usage_event_key=f"crash-post-{j_post}",
        amount=1,
        job_id=j_post,
    )
    await qm.mark_dispatch_started(r_post.reservation_id)
    assert await w.reconcile_stale_leases(now=t0_post + timedelta(seconds=15)) == 1
    async with app.state.session_factory() as db:
        r_post_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == r_post.reservation_id))
        ).scalar_one()
        assert r_post_row.state == "reconcile_pending_unknown_usage"
    snap_post = await qm.get_ledger_snapshot(l_pre)
    assert snap_post["unknown_reconcile_usage"] == 1 and snap_post["reserved_usage"] == 0

    # 3. DB persistence error on bad job MUST NOT crash worker; bad job fails cleanly & next good job succeeds!
    _, bad_aid, j_bad = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=False,
        provider_id="deterministic-synthetic-stub",
    )
    _, good_aid, j_good = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=False,
        provider_id="deterministic-synthetic-stub",
    )

    import services.worker.runner as runner_mod

    orig_scoring = runner_mod.execute_blind_task2_scoring
    injected_once = False

    async def _corrupt_once(**kwargs: Any) -> MaterializedAssessmentResult:
        nonlocal injected_once
        if not injected_once:
            injected_once = True
            # Violates DB CheckConstraint `criterion_code_valid` ('INVALID_CRIT_CODE' not in enum!)
            return MaterializedAssessmentResult(
                quality="provisional",
                overall_estimate=Decimal("6.5"),
                criteria=[
                    ValidatedCriterionResult(
                        code="INVALID_CRIT_CODE",
                        band=Decimal("6.5"),
                        rationale="Corrupt DB code.",
                        rationale_vi=None,
                    )
                ],
                evidence=[
                    VerifiedTextEvidence(
                        id="ev-1",
                        criterion="TR",
                        quote="Public",
                        start=0,
                        end=6,
                        comment=None,
                        relocalized=False,
                    )
                ],
                limitations=[MANDATORY_SINGLE_TASK_LIMITATION],
                version_rubric="sw-rubric-v1",
                version_protocol="sw-protocol-v1",
                version_model="corrupt-test",
                version_calibration=None,
            )
        return await orig_scoring(**kwargs)

    monkeypatch.setattr(runner_mod, "execute_blind_task2_scoring", _corrupt_once)

    out_bad = await w.process_one(target_job_id=j_bad)
    assert out_bad.processed is True
    assert out_bad.final_state == "failed"
    assert out_bad.reason_code == "persistence_invariant_error"

    async with app.state.session_factory() as db:
        bad_ass = (await db.execute(select(Assessment).where(Assessment.id == bad_aid))).scalar_one()
        bad_ev = (
            await db.execute(select(AssessmentEvidence).where(AssessmentEvidence.assessment_id == bad_aid))
        ).scalars().all()
        assert bad_ass.is_materialized is False
        assert bad_ev == []

    out_good = await w.process_one(target_job_id=j_good)
    assert out_good.processed is True
    assert out_good.final_state == "succeeded"
    async with app.state.session_factory() as db:
        good_ass = (await db.execute(select(Assessment).where(Assessment.id == good_aid))).scalar_one()
        assert good_ass.is_materialized is True

    # 4. Crash AFTER persist BEFORE caller ack: terminal `succeeded` job is immune to reaper & duplicate claims
    assert await w.reconcile_stale_leases(now=utc_now() + timedelta(hours=5)) == 0
    assert (await w.claim_next_job(target_job_id=j_good, now=utc_now() + timedelta(hours=5))) is None
    async with app.state.session_factory() as db:
        good_job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_good))).scalar_one()
        assert good_job.state == "succeeded"
        assert good_job.reconciled_count == 0
