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

    async def _hold_pre_dispatch_a(_handle: Any) -> None:
        worker_a_entered.set()
        await asyncio.wait_for(release_worker_a.wait(), timeout=5.0)

    async def _slow_a_fn(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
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
        pre_dispatch_hook=_hold_pre_dispatch_a,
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
        revoked_token = claimed_row.lease_owner

    # Lease expires pre-dispatch at t0 + 10s -> Reaper reconciles at t0 + 15s -> Worker B claims & completes at t0 + 30s
    reaped = await worker_b.reconcile_stale_leases(now=t0 + timedelta(seconds=15))
    assert reaped == 1

    out_b = await worker_b.process_one(target_job_id=jid, now=t0 + timedelta(seconds=30))
    assert out_b.processed is True
    assert out_b.final_state == "succeeded"

    # Now Worker A wakes up late and tries to dispatch / settle quota / overwrite result -> MUST abort cleanly!
    release_worker_a.set()
    out_a = await asyncio.wait_for(task_a, timeout=5.0)
    assert out_a.processed is False
    assert out_a.final_state == "stale_fenced"
    assert len(ex_a.calls) == 0

    # Also verify direct `_materialize_success` with Worker A's revoked fencing token cannot overwrite Worker B's 7.5
    stale_mat = await worker_a._materialize_success(
        job_id=jid,
        lease_token=revoked_token,
        assessment_id=aid,
        result=MaterializedAssessmentResult(
            quality="provisional",
            overall_estimate=Decimal("4.0"),
            criteria=[
                ValidatedCriterionResult(code=c, band=Decimal("4.0"), rationale="STALE OVERWRITE", rationale_vi=None)
                for c in ("TR", "CC", "LR", "GRA")
            ],
            evidence=[],
            limitations=[MANDATORY_SINGLE_TASK_LIMITATION],
            version_rubric="sw-rubric-v1",
            version_protocol="sw-protocol-v1",
            version_model="groq:stale-worker-a",
            version_calibration=None,
        ),
        now=t0 + timedelta(seconds=35),
    )
    assert stale_mat.processed is False
    assert stale_mat.final_state == "stale_fenced"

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


# ==============================================================================
# 6. Campaign 12 Phase B — BE-12-001..004 & BE-12-013 Strict TDD Regressions
# ==============================================================================
@pytest.mark.integration
async def test_be12_001_reconcile_stale_leases_post_dispatch_fails_closed_without_blind_retry(
    test_env: dict[str, Any],
) -> None:
    """BE-12-001: If a worker lease expires AFTER `mark_dispatch_started`, `reconcile_stale_leases()`
    must reconcile the reservation to `reconcile_pending_unknown_usage` AND fail the job terminally
    (`reason_code='post_dispatch_lease_expired_ambiguous'`, `next_attempt_at=None`) so Worker B makes
    ZERO blind cloud retries and ZERO double quota deductions.
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)
    answer = "[synthetic_input; not an accuracy measurement] Public transit investment lowers urban traffic delays."
    _, aid, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
        max_attempts=3,
        answer=answer,
    )

    worker_a_dispatched = asyncio.Event()
    release_worker_a = asyncio.Event()

    async def _stalled_post_dispatch(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        worker_a_dispatched.set()
        await asyncio.wait_for(release_worker_a.wait(), timeout=5.0)
        return _valid_eval(inp.answer, model_id="groq:openai/gpt-oss-120b", band="6.0")

    ex_a = _FakeCloudExaminer("groq", _stalled_post_dispatch, model_family="openai-oss")
    ex_b = _FakeCloudExaminer(
        "groq",
        lambda inp, _i: _valid_eval(inp.answer, model_id="groq:openai/gpt-oss-120b", band="7.0"),
        model_family="openai-oss",
    )

    t0 = utc_now()
    worker_a = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_a,
        quota_manager=qm,
        worker_id="c12-worker-a",
        lease_ttl_seconds=10,
        call_timeout_seconds=10.0,
    )
    worker_b = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_b,
        quota_manager=qm,
        worker_id="c12-worker-b",
        lease_ttl_seconds=10,
        call_timeout_seconds=10.0,
    )

    task_a = asyncio.create_task(worker_a.process_one(target_job_id=jid, now=t0))
    await asyncio.wait_for(worker_a_dispatched.wait(), timeout=5.0)

    # Lease expired after outbound cloud dispatch started -> must NOT defer for blind retry!
    reaped = await worker_b.reconcile_stale_leases(now=t0 + timedelta(seconds=15))
    assert reaped == 1

    async with app.state.session_factory() as db:
        job_row = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        res_row = (await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == jid))).scalar_one()
        assert res_row.state == "reconcile_pending_unknown_usage"
        assert job_row.state == "failed"
        assert job_row.reason_code == "post_dispatch_lease_expired_ambiguous"
        assert job_row.next_attempt_at is None

    # Worker B polls -> 0 blind retries, 0 second cloud calls!
    out_b = await worker_b.process_one(target_job_id=jid, now=t0 + timedelta(seconds=30))
    assert out_b.processed is False
    assert len(ex_b.calls) == 0

    # Release Worker A -> fenced (`stale_fenced`), 0 UsageEvents emitted, Assessment remains unmaterialized
    release_worker_a.set()
    out_a = await asyncio.wait_for(task_a, timeout=5.0)
    assert out_a.processed is False
    assert out_a.final_state == "stale_fenced"

    async with app.state.session_factory() as db:
        ass_row = (await db.execute(select(Assessment).where(Assessment.id == aid))).scalar_one()
        events = (
            await db.execute(select(UsageEvent).where(UsageEvent.reservation_id == res_row.id))
        ).scalars().all()
        ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == res_row.ledger_id))).scalar_one()
        assert ass_row.is_materialized is False
        assert events == []
        assert ledger.unknown_reconcile_usage == 1
        assert ledger.app_observed_usage == 0
        assert ledger.reserved_usage == 0
        assert ledger.active_in_flight == 0


@pytest.mark.integration
async def test_be12_002_post_dispatch_cancelled_error_reconciles_reservation_and_prevents_in_flight_leak(
    test_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BE-12-002: If `asyncio.wait_for` cancels the task AFTER `_inner.evaluate()` returns (e.g. during
    post-response `_is_lease_still_owned` or `commit_usage`), `QuotaMeteredExaminer` must still reconcile
    the reservation (`reconcile_pending_unknown_usage`), release `active_in_flight`, and fail closed
    without scheduling a blind retry.
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)
    _, _, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="openrouter",
        max_attempts=3,
    )

    async def _fast_eval(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(inp.answer, model_id="openrouter:google/gemma-4-31b-it:free", band="6.5")

    ex = _FakeCloudExaminer("openrouter", _fast_eval, model_family="google")
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex,
        quota_manager=qm,
        call_timeout_seconds=1.0,
    )

    orig_lease_check = worker._is_lease_still_owned
    lease_check_calls = 0

    async def _slow_post_response_lease_check(job_id: str, lease_token: str) -> bool:
        nonlocal lease_check_calls
        lease_check_calls += 1
        # Calls 1 & 2 happen pre-dispatch; call 3 happens AFTER `_inner.evaluate()` returns!
        if lease_check_calls >= 3:
            await asyncio.sleep(5.0)
        return await orig_lease_check(job_id, lease_token)

    monkeypatch.setattr(worker, "_is_lease_still_owned", _slow_post_response_lease_check)

    outcome = await worker.process_one(target_job_id=jid)
    assert outcome.final_state == "failed"
    assert outcome.reason_code == "worker_timeout"
    assert len(ex.calls) == 1

    async with app.state.session_factory() as db:
        res_row = (await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == jid))).scalar_one()
        ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == res_row.ledger_id))).scalar_one()
        assert res_row.state == "reconcile_pending_unknown_usage"
        assert ledger.reserved_usage == 0
        assert ledger.active_in_flight == 0
        assert ledger.unknown_reconcile_usage == 1


@pytest.mark.integration
async def test_be12_003_mark_dispatch_started_rejects_non_reserved_state_and_fences_stale_worker(
    test_env: dict[str, Any],
) -> None:
    """BE-12-003: `QuotaManager.mark_dispatch_started()` must reject reservations no longer in `state='reserved'`
    (e.g., `released_pre_dispatch` after reaper takeover) so a stale worker in the TOCTOU window between
    `_verify_lease_fn()` and `mark_dispatch_started()` aborts with `stale_fenced` and `0` cloud calls.
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)

    # 1. Direct unit check on QuotaManager.mark_dispatch_started
    l_id = await qm.ensure_ledger(
        stable_resource_key="be12-003-direct",
        modality_meter="writing_text",
        period_bucket="2026-12-08",
        user_id=uid,
        budget_limit=10,
    )
    h = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-003-ev1", amount=1)
    await qm.release_pre_dispatch(h.reservation_id)
    with pytest.raises(QuotaError) as exc_info:
        await qm.mark_dispatch_started(h.reservation_id)
    assert exc_info.value.code == "invalid_reservation_state"

    # Idempotent repeat call while still in `state='reserved'` with `dispatch_started_at` set MUST still succeed
    h2 = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-003-ev2", amount=1)
    await qm.mark_dispatch_started(h2.reservation_id)
    await qm.mark_dispatch_started(h2.reservation_id)
    await qm.commit_usage(h2.reservation_id, actual_units=1)

    # 2. Worker TOCTOU simulation: reaper revokes lease inside `pre_dispatch_hook` (after `_verify_lease_fn` passed!)
    _, _, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
    )
    ex_stale = _FakeCloudExaminer("groq", lambda inp, _i: _valid_eval(inp.answer))
    t0 = utc_now()

    reaper = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: DeterministicFixtureExaminer(),
        quota_manager=qm,
        lease_ttl_seconds=10,
    )

    async def _reap_inside_toctou_window(_handle: Any) -> None:
        reaped = await reaper.reconcile_stale_leases(now=t0 + timedelta(seconds=15))
        assert reaped == 1

    worker_stale = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: ex_stale,
        quota_manager=qm,
        pre_dispatch_hook=_reap_inside_toctou_window,
        lease_ttl_seconds=10,
    )
    out = await worker_stale.process_one(target_job_id=jid, now=t0)
    assert out.processed is False
    assert out.final_state == "stale_fenced"
    assert out.reason_code == "lease_lost"
    assert len(ex_stale.calls) == 0  # ZERO unmetered cloud calls dispatched!

    async with app.state.session_factory() as db:
        job_after = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        res_after = (await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == jid))).scalar_one()
        assert job_after.state == "deferred"
        assert job_after.reason_code == "lease_expired_reconciled"
        assert res_after.state == "released_pre_dispatch"


@pytest.mark.integration
async def test_be12_004_reconcile_stale_leases_sweeps_orphaned_reserved_rows_after_partial_crash(
    test_env: dict[str, Any],
) -> None:
    """BE-12-004: If a prior crash left an `AssessmentJob` out of `'processing'` while its linked
    `QuotaReservation` remained stuck in `state='reserved'`, `reconcile_stale_leases()` must sweep and
    reconcile the orphaned reservation idempotently (releasing `active_in_flight` and `reserved_usage`).
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)

    # Pre-dispatch orphan on a job already in `deferred`
    _, _, j_pre = await _create_job_bundle(app.state.session_factory, user_id=uid, provider_id="groq")
    # Post-dispatch orphan on a job already in `failed`
    _, _, j_post = await _create_job_bundle(app.state.session_factory, user_id=uid, provider_id="groq")

    l_id = await qm.ensure_ledger(
        stable_resource_key="be12-004-orphan-ledger",
        modality_meter="writing_text",
        period_bucket="2026-12-08",
        user_id=uid,
        budget_limit=10,
        max_concurrent=2,
    )
    h_pre = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key=f"orphan-pre-{j_pre}", amount=1, job_id=j_pre)
    h_post = await qm.reserve(
        ledger_id=l_id,
        user_id=uid,
        usage_event_key=f"orphan-post-{j_post}",
        amount=1,
        job_id=j_post,
    )
    await qm.mark_dispatch_started(h_post.reservation_id)

    async with app.state.session_factory() as db, db.begin():
        j2 = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_post))).scalar_one()
        j2.state = "failed"
        j2.reason_code = "worker_timeout"

    # Both jobs have `state != 'processing'` (`queued`/`failed`), yet both reservations are stuck in `reserved`
    snap_before = await qm.get_ledger_snapshot(l_id)
    assert snap_before["active_in_flight"] == 2
    assert snap_before["reserved_usage"] == 2

    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: DeterministicFixtureExaminer(),
        quota_manager=qm,
    )
    await worker.reconcile_stale_leases()
    # Second sweep must be 100% idempotent (0 double-counting)
    await worker.reconcile_stale_leases()

    snap_after = await qm.get_ledger_snapshot(l_id)
    assert snap_after["active_in_flight"] == 0
    assert snap_after["reserved_usage"] == 0
    assert snap_after["unknown_reconcile_usage"] == 1
    assert snap_after["app_observed_usage"] == 0

    async with app.state.session_factory() as db:
        r_pre_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == h_pre.reservation_id))
        ).scalar_one()
        r_post_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == h_post.reservation_id))
        ).scalar_one()
        assert r_pre_row.state == "released_pre_dispatch"
        assert r_post_row.state == "reconcile_pending_unknown_usage"


@pytest.mark.unit
async def test_be12_013_quota_released_pre_dispatch_concurrency_vs_exhausted_and_key_amount_conflict(
    test_env: dict[str, Any],
) -> None:
    """BE-12-013: Re-acquiring a `released_pre_dispatch` reservation when `active_in_flight >= max_concurrent`
    (with budget remaining) must raise `QuotaConcurrencyError` (retryable) rather than `QuotaExhaustedError`,
    and reusing an existing `usage_event_key` with a mismatched `amount` must raise `usage_event_key_conflict`.
    """
    from services.quota.manager import QuotaConcurrencyError

    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    qm = QuotaManager(app.state.session_factory)

    l_id = await qm.ensure_ledger(
        stable_resource_key="be12-013-ledger",
        modality_meter="writing_text",
        period_bucket="2026-12-08",
        user_id=uid,
        budget_limit=100,
        max_concurrent=1,
    )
    h1 = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-013-k1", amount=10)

    # Amount mismatch on same usage_event_key -> usage_event_key_conflict
    with pytest.raises(QuotaError) as exc_amt:
        await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-013-k1", amount=20)
    assert exc_amt.value.code == "usage_event_key_conflict"

    # Release h1 pre-dispatch, occupy the single concurrency slot with h2, then re-acquire h1
    await qm.release_pre_dispatch(h1.reservation_id)
    h2 = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-013-k2", amount=10)

    with pytest.raises(QuotaConcurrencyError):
        await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-013-k1", amount=10)

    await qm.release_pre_dispatch(h2.reservation_id)
    h1_reacq = await qm.reserve(ledger_id=l_id, user_id=uid, usage_event_key="be12-013-k1", amount=10)
    assert h1_reacq.reused_existing is True
    assert h1_reacq.state == "reserved"


@pytest.mark.integration
async def test_be12_006_012_014_alembic_apps_api_ini_0004_sqlite_fk_overage_downgrade_and_constraints(
    tmp_path: Path,
) -> None:
    """BE-12-006, BE-12-012, BE-12-014:
    1. `alembic -c apps/api/alembic.ini` succeeds from `REPO_ROOT` (both online SQLite & offline PG `--sql`).
    2. Migration `0004` adds speech modality meters (`speech_stt_audio`, `speech_pa_audio`),
       `disputes.model_band_snapshot` half-band CHECK, `usage_events.modality_meter` CHECK,
       refined `ix_assessment_jobs_claimable`, and SQLite `assessment_jobs.byok_connection_id` FK (`ON DELETE SET NULL`).
    3. Recording overage (`actual=120 > budget=100`) preserves `(100, 120)` across `downgrade 0003 -> upgrade head`,
       refuses `downgrade base` cleanly via `0003 -> 0002` pre-flight check while overage exists,
       and passes compatible `downgrade base -> upgrade head` once overage is reconciled.
    """
    from app.db.models import ByokConnection, Dispute
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    mig_db = tmp_path / "c12_alembic_0004.sqlite3"
    db_url = f"sqlite+aiosqlite:///{mig_db.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url

    # 1. Must work from REPO_ROOT using `-c apps/api/alembic.ini` (`BE-12-006`)
    up_res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert up_res.returncode == 0, f"alembic upgrade head failed: {up_res.stderr}"

    # Offline PostgreSQL DDL via `-c apps/api/alembic.ini` (`0` port-5432 socket probes!)
    pg_env = os.environ.copy()
    pg_env["DATABASE_URL"] = "postgresql+asyncpg://u:p@127.0.0.1:5432/disposable_offline_ddl"
    pg_ddl_res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head", "--sql"],
        cwd=str(REPO_ROOT),
        env=pg_env,
        capture_output=True,
        text=True,
    )
    assert pg_ddl_res.returncode == 0, f"offline PG DDL failed: {pg_ddl_res.stderr}"
    assert "speech_stt_audio" in pg_ddl_res.stdout
    assert "speech_pa_audio" in pg_ddl_res.stdout
    assert "ck_disputes_dispute_model_band_snapshot_valid" in pg_ddl_res.stdout
    assert "ck_usage_events_usage_modality_valid" in pg_ddl_res.stdout

    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    uid = accounts[0]["user_id"]

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        qm = QuotaManager(factory)
        # 2a. New speech modality meters (`speech_stt_audio`, `speech_pa_audio`) accepted + overage recorded
        stt_ledger = await qm.ensure_ledger(
            stable_resource_key="provider:groq-whisper",
            modality_meter="speech_stt_audio",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
        )
        pa_ledger = await qm.ensure_ledger(
            stable_resource_key="byok:azure-f0-resource",
            modality_meter="speech_pa_audio",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
        )
        assert stt_ledger != pa_ledger

        txt_ledger = await qm.ensure_ledger(
            stable_resource_key="provider:groq-overage-downgrade",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=100,
        )
        h_ov = await qm.reserve(ledger_id=txt_ledger, user_id=uid, usage_event_key="c12-ov-120", amount=60)
        await qm.mark_dispatch_started(h_ov.reservation_id)
        await qm.commit_usage(h_ov.reservation_id, actual_units=120)

        # 2b. SQLite FK `assessment_jobs.byok_connection_id -> byok_connections.id ON DELETE SET NULL` enforced!
        _, aid, jid = await _create_job_bundle(factory, user_id=uid, provider_id="groq")
        async with factory() as db:
            with pytest.raises(IntegrityError):
                async with db.begin():
                    job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
                    job.byok_connection_id = "non-existent-byok-id"

        conn_id = uuid7_str()
        now = utc_now()
        async with factory() as db, db.begin():
            db.add(
                ByokConnection(
                    id=conn_id,
                    user_id=uid,
                    provider="azure_speech",
                    stable_resource_key="az-res-fk-test",
                    region="eastasia",
                    endpoint_host="eastasia.stt.speech.microsoft.com",
                    tier="F0",
                    shared_f0_opt_in=False,
                    guaranteed_pa=False,
                    ciphertext_b64="dGVzdA==",
                    nonce_b64="bm9uY2U=",
                    key_version=1,
                    status="active",
                    created_at=now,
                )
            )
            await db.flush()
            job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
            job.byok_connection_id = conn_id

        # Deleting the ByokConnection row cascades `ON DELETE SET NULL` onto `assessment_jobs.byok_connection_id`
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM byok_connections WHERE id = :cid"), {"cid": conn_id})
        async with factory() as db:
            job_after_del = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
            assert job_after_del.byok_connection_id is None

        # 2c. Invalid `model_band_snapshot` (e.g. 6.3, not a half-band) rejected by DB CHECK constraint!
        async with factory() as db:
            with pytest.raises(IntegrityError):
                async with db.begin():
                    db.add(
                        Dispute(
                            id=uuid7_str(),
                            user_id=uid,
                            assessment_id=aid,
                            criterion="TR",
                            reason="band_check",
                            description="[synthetic_input; not an accuracy measurement] Invalid snapshot check.",
                            reference_kind="self_report",
                            reported_band=Decimal("6.5"),
                            model_band_snapshot=Decimal("6.3"),
                            status="new",
                            created_at=now,
                        )
                    )
    finally:
        await engine.dispose()

    # 3a. `downgrade 0003 -> upgrade head` preserves `(budget_limit=100, app_observed_usage=120)` without mutating budget!
    import sqlite3

    down_0003 = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "downgrade", "0003_quota_overage_decouple"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert down_0003.returncode == 0, f"alembic downgrade 0003 failed: {down_0003.stderr}"
    with sqlite3.connect(str(mig_db)) as con:
        row_0003 = con.execute(
            "SELECT budget_limit, app_observed_usage FROM quota_ledgers WHERE id = ?",
            (txt_ledger,),
        ).fetchone()
        assert row_0003 == (100, 120)

    reup_0005 = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert reup_0005.returncode == 0, f"alembic upgrade head from 0003 failed: {reup_0005.stderr}"
    with sqlite3.connect(str(mig_db)) as con:
        row_head = con.execute(
            "SELECT budget_limit, app_observed_usage FROM quota_ledgers WHERE id = ?",
            (txt_ledger,),
        ).fetchone()
        assert row_head == (100, 120)

    # 3b. `downgrade base` refuses at `0003 -> 0002` pre-flight check while overage `(100, 120)` exists!
    refused_base = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "downgrade", "base"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    refused_combined = f"{refused_base.stdout}\n{refused_base.stderr}"
    assert refused_base.returncode != 0
    assert "0003_quota_overage_decouple" in refused_combined
    with sqlite3.connect(str(mig_db)) as con:
        row_after_refusal = con.execute(
            "SELECT budget_limit, app_observed_usage FROM quota_ledgers WHERE id = ?",
            (txt_ledger,),
        ).fetchone()
        assert row_after_refusal == (100, 120)
        con.execute("UPDATE quota_ledgers SET app_observed_usage = 80 WHERE id = ?", (txt_ledger,))
        con.commit()

    # 3c. Compatible `downgrade base -> upgrade head` passes cleanly once overage is reconciled (`80 <= 100`).
    down_res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "downgrade", "base"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert down_res.returncode == 0, f"alembic downgrade base failed: {down_res.stderr}"

    reup_res = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert reup_res.returncode == 0, f"alembic re-upgrade head failed: {reup_res.stderr}"


@pytest.mark.unit
def test_be12_014_postgres_engine_configures_bounded_command_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BE-12-014: `build_async_engine` configures bounded statement/command timeout on PostgreSQL URLs
    without probing any socket at engine construction time.
    """
    import app.db.session as session_mod

    captured: dict[str, Any] = {}
    orig_create = session_mod.create_async_engine

    def _spy_create_async_engine(url: str, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return orig_create("sqlite+aiosqlite:///:memory:")

    monkeypatch.setattr(session_mod, "create_async_engine", _spy_create_async_engine)
    eng = session_mod.build_async_engine("postgresql+asyncpg://u:p@127.0.0.1:18132/disposable_test")
    assert "connect_args" in captured["kwargs"]
    assert captured["kwargs"]["connect_args"].get("command_timeout") == 30.0
    asyncio.run(eng.dispose())


@pytest.mark.integration
async def test_be12_007_process_one_samples_fresh_post_io_timestamp_when_now_not_injected(
    test_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BE-12-007: When `now` is NOT injected (`now=None`), `process_one()` must sample a fresh
    post-I/O completion timestamp for `_transition_non_success` and `_materialize_success` so a
    24s LLM call returning `Retry-After: 15` schedules `next_attempt_at >= finish_ts + 15s`
    (in the future, not 9s in the past!) and stamps `materialized_at` at completion time.
    """
    import services.worker.runner as runner_mod

    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]

    base_clock = utc_now() + timedelta(seconds=10)
    simulated_elapsed_sec = 0

    def _fake_clock() -> Any:
        return base_clock + timedelta(seconds=simulated_elapsed_sec)

    monkeypatch.setattr(runner_mod, "utc_now", _fake_clock)

    # 1. 24s elapsed before 429 Retry-After: 15 -> next_attempt_at must be >= base_clock + 39s!
    async def _slow_429(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        nonlocal simulated_elapsed_sec
        simulated_elapsed_sec += 24
        raise ProviderRateLimitError("groq", retry_after_seconds=15, message="429 after 24s")

    _, _, j_429 = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
    )
    w_429 = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _slow_429),
    )
    out_429 = await w_429.process_one(target_job_id=j_429)  # now=None -> real clock path!
    assert out_429.final_state == "deferred"

    from datetime import UTC

    def _as_utc(dt: Any) -> Any:
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    async with app.state.session_factory() as db:
        row_429 = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_429))).scalar_one()
        assert row_429.next_attempt_at is not None
        # Must NOT be scheduled in the past relative to wall-clock finish time (base_clock + 24s)!
        assert _as_utc(row_429.next_attempt_at) >= _as_utc(base_clock) + timedelta(seconds=24 + 15)

    # 2. 18s elapsed before success -> materialized_at reflects post-I/O completion time!
    start_sec_2 = simulated_elapsed_sec

    async def _slow_ok(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        nonlocal simulated_elapsed_sec
        simulated_elapsed_sec += 18
        return _valid_eval(inp.answer)

    _, aid_ok, j_ok = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
    )
    w_ok = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _slow_ok),
    )
    out_ok = await w_ok.process_one(target_job_id=j_ok)
    assert out_ok.final_state == "succeeded"

    async with app.state.session_factory() as db:
        ass_ok = (await db.execute(select(Assessment).where(Assessment.id == aid_ok))).scalar_one()
        assert ass_ok.materialized_at is not None
        assert _as_utc(ass_ok.materialized_at) >= _as_utc(base_clock) + timedelta(seconds=start_sec_2 + 18)


@pytest.mark.integration
async def test_be12_008_worker_clamps_overflow_retry_after_without_stranding_processing_job(
    test_env: dict[str, Any],
) -> None:
    """BE-12-008: Huge upstream `retry_after_seconds` (e.g. `10**18`) must be clamped to
    `MAX_RETRY_AFTER_SECONDS = 31_536_000` (`<= 2**31 - 1` PG int4) instead of raising `OverflowError`
    inside `_transition_non_success` and stranding the job in `state='processing'`.
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]

    async def _overflow_429(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderRateLimitError("groq", retry_after_seconds=10**18, message="Malformed epoch-ns Retry-After")

    _, _, jid = await _create_job_bundle(
        app.state.session_factory,
        user_id=uid,
        consent_cloud_text=True,
        provider_id="groq",
    )
    worker = AssessmentWorker(
        session_factory=app.state.session_factory,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _overflow_429),
    )
    out = await worker.process_one(target_job_id=jid)
    assert out.processed is True
    assert out.final_state == "deferred"

    async with app.state.session_factory() as db:
        job_row = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == jid))).scalar_one()
        assert job_row.state == "deferred"
        assert job_row.retry_after_seconds == 31_536_000
        assert job_row.next_attempt_at is not None


@pytest.mark.unit
async def test_be12_009_settings_worker_timeouts_and_quota_knobs_wired_and_validated(
    tmp_path: Path,
) -> None:
    """BE-12-009: `Settings` exposes `QUOTA_BUDGET_LIMIT`, `QUOTA_MAX_CONCURRENT`,
    `WORKER_CALL_TIMEOUT_SECONDS` (default 110.0), and `WORKER_LEASE_TTL_SECONDS` (default 150,
    validated `>= WORKER_CALL_TIMEOUT_SECONDS + 30`), and `create_worker_from_settings()` wires them.
    """
    from pydantic import ValidationError

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be12_009.db').as_posix()}"
    s_default = Settings(APP_ENV="test", DATABASE_URL=db_url)
    assert s_default.quota_budget_limit == 100
    assert s_default.quota_max_concurrent == 2
    assert s_default.worker_call_timeout_seconds == 110.0
    assert s_default.worker_lease_ttl_seconds == 150

    with pytest.raises(ValidationError, match="WORKER_LEASE_TTL_SECONDS"):
        Settings(
            APP_ENV="test",
            DATABASE_URL=db_url,
            WORKER_CALL_TIMEOUT_SECONDS=120.0,
            WORKER_LEASE_TTL_SECONDS=140,  # < 120 + 30 -> rejected!
        )

    s_custom = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        QUOTA_BUDGET_LIMIT=250,
        QUOTA_MAX_CONCURRENT=4,
        WORKER_CALL_TIMEOUT_SECONDS=95.0,
        WORKER_LEASE_TTL_SECONDS=140,
    )
    worker, engine = create_worker_from_settings(s_custom)
    try:
        assert worker._quota_budget_limit == 250
        assert worker._quota_max_concurrent == 4
        assert worker._call_timeout_seconds == 95.0
        assert worker._lease_ttl_seconds == 140
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_be12_010_worker_cli_release_config_holds_wakes_only_satisfied_holds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BE-12-010 & OPS-002: `python -m app.worker` supports `--release-config-holds` and automatically
    wakes ONLY currently satisfied `CONFIG_HOLD_REASONS` at startup (waking `missing_credentials` when
    fixture/provider becomes ready while keeping unsatisfied `mock_calibration_unavailable` parked).
    """
    import app.worker as worker_cli_mod

    db_file = tmp_path / "be12_010_cli.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=True)
    uid = accounts[0]["user_id"]

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        _, _, j_cred = await _create_job_bundle(
            factory,
            user_id=uid,
            mode="daily",
            consent_cloud_text=False,
            provider_id=None,
        )
        _, _, j_mock = await _create_job_bundle(
            factory,
            user_id=uid,
            mode="mock",
            consent_cloud_text=False,
            provider_id=None,
        )

        # Step 1: Run worker with zero credentials & fixture disabled -> both jobs park in `deferred` (`next_attempt_at=None`)
        cfg_zero = Settings(
            APP_ENV="test",
            DATABASE_URL=db_url,
            ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        )
        w_zero, eng_zero = create_worker_from_settings(cfg_zero)
        try:
            assert (await w_zero.process_one(target_job_id=j_cred)).reason_code == "missing_credentials"
            assert (await w_zero.process_one(target_job_id=j_mock)).reason_code == "mock_calibration_unavailable"
        finally:
            await eng_zero.dispose()

        # Step 2: Operator enables deterministic fixture examiner and runs `_run_cli` with `--release-config-holds` + `--once`
        cfg_ready = Settings(
            APP_ENV="test",
            DATABASE_URL=db_url,
            ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        )
        monkeypatch.setattr(worker_cli_mod, "get_settings", lambda: cfg_ready)

        parser = worker_cli_mod.build_worker_arg_parser()
        parsed = parser.parse_args(["--release-config-holds", "--once"])
        assert parsed.release_config_holds is True
        assert parsed.once is True

        await worker_cli_mod._run_cli(
            once=True,
            reconcile_only=False,
            poll_seconds=0.1,
            release_config_holds=True,
        )

        async with factory() as db:
            cred_after = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_cred))).scalar_one()
            mock_after = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_mock))).scalar_one()
            assert cred_after.state == "succeeded"
            # Unsatisfied `mock_calibration_unavailable` MUST NOT be needlessly woken!
            assert mock_after.state == "deferred"
            assert mock_after.reason_code == "mock_calibration_unavailable"
            assert mock_after.next_attempt_at is None
            assert mock_after.attempt_count == 1
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_be12_011_outbox_dispatched_at_synced_across_byok_cancel_retry_rollback_and_fencing(
    test_env: dict[str, Any],
) -> None:
    """BE-12-011: `OutboxEvent.dispatched_at` stays synchronized across:
    1. Pre-claim `ByokVaultService.disconnect_connection()` cancellation (`dispatched_at IS NOT NULL`);
    2. `429` scheduled retry (`dispatched_at IS NULL` while awaiting retry, stamped on final claim/completion);
    3. Stale-worker fencing (`stale_fenced` MUST NOT mutate `OutboxEvent.dispatched_at`).
    """
    from app.db.models import OutboxEvent

    from services.byok.vault import ByokVaultService

    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    sf = app.state.session_factory

    # 1. Pre-claim BYOK disconnect stamps OutboxEvent.dispatched_at
    vault = ByokVaultService(master_key_bytes=b"M" * 32)
    _, _, j_byok = await _create_job_bundle(sf, user_id=uid, provider_id="deterministic-synthetic-stub")
    now = utc_now()

    async with sf() as db, db.begin():
        view = await vault.store_azure_connection(
            db,
            user_id=uid,
            region="eastasia",
            resource_slug="az-outbox-sync",
            endpoint_url="https://eastasia.stt.speech.microsoft.com",
            plaintext_api_key="0123456789abcdef0123456789abcdef",
            shared_f0_opt_in=False,
        )
        job_row = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_byok))).scalar_one()
        job_row.byok_connection_id = view.connection_id
        db.add(
            OutboxEvent(
                event_type="assessment.requested",
                job_id=j_byok,
                payload_json='{"synthetic": true}',
                created_at=now,
                dispatched_at=None,
            )
        )

    async with sf() as db, db.begin():
        _, cancelled_count = await vault.disconnect_connection(
            db,
            connection_id=view.connection_id,
            acting_user_id=uid,
        )
        assert cancelled_count == 1

    async with sf() as db:
        ob_byok = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_byok))).scalar_one()
        assert ob_byok.dispatched_at is not None

    # 2. Scheduled retry resets `dispatched_at` to `None`, completion stamps `dispatched_at`, and stale writer is fenced!
    _, _, j_retry = await _create_job_bundle(sf, user_id=uid, consent_cloud_text=True, provider_id="groq")
    async with sf() as db, db.begin():
        db.add(
            OutboxEvent(
                event_type="assessment.requested",
                job_id=j_retry,
                payload_json='{"synthetic": true}',
                created_at=now,
                dispatched_at=None,
            )
        )

    attempts = 0

    async def _fail_429_then_succeed(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProviderRateLimitError("groq", retry_after_seconds=10, message="429 once")
        return _valid_eval(inp.answer)

    worker = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _fail_429_then_succeed),
    )
    t0 = utc_now()
    s1 = await worker.process_one(target_job_id=j_retry, now=t0)
    assert s1.final_state == "deferred"

    async with sf() as db:
        ob_deferred = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_retry))).scalar_one()
        assert ob_deferred.dispatched_at is None  # Ready for retry relay!

    s2 = await worker.process_one(target_job_id=j_retry, now=t0 + timedelta(seconds=30))
    assert s2.final_state == "succeeded"

    async with sf() as db:
        ob_done = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_retry))).scalar_one()
        assert ob_done.dispatched_at is not None
        committed_dispatched_at = ob_done.dispatched_at

    # Stale _transition_non_success with forged/revoked lease_token MUST NOT clear OutboxEvent.dispatched_at!
    fenced = await worker._transition_non_success(
        job_id=j_retry,
        lease_token="forged-stale-worker:deadbeef",
        new_state="deferred",
        reason_code="provider_rate_limited",
        retry_after_seconds=10,
        now=t0 + timedelta(seconds=45),
    )
    assert fenced.final_state == "stale_fenced"
    async with sf() as db:
        ob_after_fence = (await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == j_retry))).scalar_one()
        assert ob_after_fence.dispatched_at == committed_dispatched_at


@pytest.mark.integration
async def test_chal_12_b_01_alembic_0004_downgrade_cleans_speech_quota_reservations_without_sqlite_fk_orphans(
    tmp_path: Path,
) -> None:
    """CHAL-12-B-01: Downgrading `0004_campaign12_integrity_and_speech_meters -> 0003_quota_overage_decouple`
    on SQLite (where Alembic runs with `PRAGMA foreign_keys=OFF`) must delete child `quota_reservations`
    for `'speech_stt_audio'` and `'speech_pa_audio'` ledgers before deleting parent `quota_ledgers`,
    leaving `PRAGMA foreign_key_check == []` while preserving `'writing_text'` rows.
    """
    import sqlite3

    mig_db = tmp_path / "chal_12_b_01_alembic.db"
    db_url = f"sqlite+aiosqlite:///{mig_db.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "apps" / "api"), str(REPO_ROOT)])

    subprocess.run(
        [sys.executable, "-B", "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    uid = accounts[0]["user_id"]

    engine = build_async_engine(db_url)
    factory = build_session_factory(engine)
    try:
        qm = QuotaManager(factory)
        stt_lid = await qm.ensure_ledger(
            stable_resource_key="provider:groq",
            modality_meter="speech_stt_audio",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=7200,
        )
        stt_res = await qm.reserve(ledger_id=stt_lid, user_id=uid, usage_event_key="chal-b01-stt-1", amount=5)
        await qm.mark_dispatch_started(stt_res.reservation_id)
        await qm.commit_usage(stt_res.reservation_id, actual_units=5)

        pa_lid = await qm.ensure_ledger(
            stable_resource_key="azure_speech:eastus:test",
            modality_meter="speech_pa_audio",
            period_bucket="2026-12",
            user_id=uid,
            budget_limit=18_000,
        )
        # Keep one uncommitted/reconciled reservation as well (no UsageEvent row, only QuotaReservation -> QuotaLedger)
        pa_res = await qm.reserve(ledger_id=pa_lid, user_id=uid, usage_event_key="chal-b01-pa-1", amount=3)
        await qm.mark_dispatch_started(pa_res.reservation_id)
        await qm.reconcile_failure_or_crash(pa_res.reservation_id)

        wt_lid = await qm.ensure_ledger(
            stable_resource_key="provider:groq",
            modality_meter="writing_text",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=10,
        )
        wt_res = await qm.reserve(ledger_id=wt_lid, user_id=uid, usage_event_key="chal-b01-wt-1", amount=5)
        await qm.mark_dispatch_started(wt_res.reservation_id)
        await qm.commit_usage(wt_res.reservation_id, actual_units=25)
    finally:
        await engine.dispose()

    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "alembic",
            "-c",
            "apps/api/alembic.ini",
            "downgrade",
            "0003_quota_overage_decouple",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    con = sqlite3.connect(str(mig_db))
    try:
        con.execute("PRAGMA foreign_keys=ON")
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        rem_res_keys = [
            row[0] for row in con.execute("SELECT usage_event_key FROM quota_reservations").fetchall()
        ]
        assert rem_res_keys == ["chal-b01-wt-1"]
    finally:
        con.close()


@pytest.mark.integration
async def test_chal_12_p2_b_01_release_config_holds_wakeup_after_prior_att1_reservation_succeeds_same_and_switched_provider(
    test_env: dict[str, Any],
) -> None:
    """CHAL-12-P2-B-01: Waking a config-held job (`release_config_holds()` resetting `attempt_count=0`)
    after a prior `att:1` `QuotaReservation` was already committed (e.g. HTTP 429 0-unit commit on
    Attempt 1 followed by `missing_credentials` on Attempt 2) must NOT collide on `usage_event_key`
    for either the same provider (`groq -> groq`) or a switched provider (`groq -> openrouter`).
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner1@example.invalid"]["user_id"]
    sf = app.state.session_factory
    qm = QuotaManager(sf)
    _, _, j_same = await _create_job_bundle(sf, user_id=uid, consent_cloud_text=True, provider_id=None)
    _, _, j_switch = await _create_job_bundle(sf, user_id=uid, consent_cloud_text=True, provider_id=None)
    t0 = utc_now()

    async def _raise_429(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderRateLimitError("groq", retry_after_seconds=10, message="429 on initial att:1")

    w_429 = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _raise_429),
        quota_manager=qm,
    )
    r1_same = await w_429.process_one(target_job_id=j_same, now=t0)
    r1_switch = await w_429.process_one(target_job_id=j_switch, now=t0)
    assert r1_same.final_state == "deferred"
    assert r1_switch.final_state == "deferred"

    def _missing_creds(_pid: str | None, **_kw: Any) -> Any:
        raise ProviderMissingCredentialsError("groq")

    w_miss = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=_missing_creds,
        quota_manager=qm,
    )
    r2_same = await w_miss.process_one(target_job_id=j_same, now=t0 + timedelta(seconds=30))
    r2_switch = await w_miss.process_one(target_job_id=j_switch, now=t0 + timedelta(seconds=30))
    assert r2_same.final_state == "deferred" and r2_same.reason_code == "missing_credentials"
    assert r2_switch.final_state == "deferred" and r2_switch.reason_code == "missing_credentials"

    released = await w_miss.release_config_holds(now=t0 + timedelta(seconds=60))
    assert released >= 2

    async def _ok_groq(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(inp.answer, model_id="groq:openai/gpt-oss-120b")

    async def _ok_openrouter(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(inp.answer, model_id="openrouter:google/gemma-4-31b-it:free")

    w_groq_ok = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _ok_groq),
        quota_manager=qm,
    )
    w_or_ok = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer(
            "openrouter",
            _ok_openrouter,
            model_family="google",
        ),
        quota_manager=qm,
    )

    out_same = await w_groq_ok.process_one(target_job_id=j_same, now=t0 + timedelta(seconds=65))
    out_switch = await w_or_ok.process_one(target_job_id=j_switch, now=t0 + timedelta(seconds=65))

    assert out_same.processed is True
    assert out_same.final_state == "succeeded"
    assert out_switch.processed is True
    assert out_switch.final_state == "succeeded"

    async with sf() as db:
        row_same = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_same))).scalar_one()
        row_switch = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == j_switch))).scalar_one()
        res_same = list(
            (await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_same))).scalars().all()
        )
        res_switch = list(
            (await db.execute(select(QuotaReservation).where(QuotaReservation.job_id == j_switch))).scalars().all()
        )

    assert row_same.state == "succeeded" and row_same.lease_owner is None
    assert row_switch.state == "succeeded" and row_switch.lease_owner is None
    assert len(res_same) == 2 and all(len(r.usage_event_key) <= 128 and ":lease:" in r.usage_event_key for r in res_same)
    assert len(res_switch) == 2 and all(
        len(r.usage_event_key) <= 128 and ":lease:" in r.usage_event_key for r in res_switch
    )


@pytest.mark.integration
async def test_chal_12_p2_b_02_fenced_non_success_reconcile_and_savepoint_rollback_on_stale_reap_miss(
    test_env: dict[str, Any],
) -> None:
    """CHAL-12-P2-B-02:
    1. `_transition_non_success()` must reconcile reservations atomically inside its lease-fenced
       transaction (never running unfenced post-commit `reconcile_job_reservations(job_id)` that can
       clobber a concurrent Worker B's fresh `reserved` row), and `QuotaManager.reconcile_job_reservations()`
       must refuse to touch reservations belonging to an active `processing` lease.
    2. `reconcile_stale_leases()` must wrap each job reap in a nested `SAVEPOINT` (`session.begin_nested()`)
       and roll back pre-fence reservation/ledger mutations if the fenced `AssessmentJob` `UPDATE` misses (`rowcount != 1`).
    """
    app = test_env["app"]
    uid = test_env["accounts"]["learner2@example.invalid"]["user_id"]
    sf = app.state.session_factory
    qm = QuotaManager(sf)
    # Part 1: Post-commit race on `_transition_non_success()` + active-lease guard on `reconcile_job_reservations`
    _, _, j_race = await _create_job_bundle(sf, user_id=uid, consent_cloud_text=True, provider_id="groq")
    _, _, j_savepoint = await _create_job_bundle(sf, user_id=uid, consent_cloud_text=True, provider_id="openrouter")
    t0 = utc_now()

    async def _raise_429(_inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        raise ProviderRateLimitError("groq", retry_after_seconds=10)

    w_a = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _raise_429),
        quota_manager=qm,
        worker_id="worker-a",
    )
    async def _ok_b(inp: BlindScoringInput, _info: dict[str, Any]) -> RawExaminerEvaluation:
        return _valid_eval(inp.answer)

    w_b = AssessmentWorker(
        session_factory=sf,
        examiner_resolver=lambda _pid, **_kw: _FakeCloudExaminer("groq", _ok_b),
        quota_manager=qm,
        worker_id="worker-b",
    )

    unscoped_reconcile_calls = 0
    orig_reconcile_job = qm.reconcile_job_reservations

    async def _spy_unscoped_reconcile(target_jid: str) -> list[str]:
        nonlocal unscoped_reconcile_calls
        if target_jid == j_race:
            unscoped_reconcile_calls += 1
        return await orig_reconcile_job(target_jid)

    qm.reconcile_job_reservations = _spy_unscoped_reconcile  # type: ignore[method-assign]
    try:
        out_a = await w_a.process_one(target_job_id=j_race, now=t0)
        assert out_a.final_state == "deferred"
    finally:
        qm.reconcile_job_reservations = orig_reconcile_job  # type: ignore[method-assign]

    # `_transition_non_success` must NOT call unfenced `reconcile_job_reservations` after committing!
    assert unscoped_reconcile_calls == 0

    # Even if Worker B claims `j_race`, reserves pre-dispatch, and a delayed caller invokes `qm.reconcile_job_reservations(j_race)`,
    # Worker B's active `processing` reservation MUST stay `'reserved'`!
    claimed_b = await w_b.claim_next_job(target_job_id=j_race, now=t0 + timedelta(minutes=5))
    assert claimed_b is not None
    lid = await qm.ensure_ledger(
        stable_resource_key="provider:groq",
        modality_meter="writing_text",
        period_bucket=t0.strftime("%Y-%m-%d"),
        user_id=uid,
        budget_limit=100,
        max_concurrent=4,
    )
    res_b = await qm.reserve(
        ledger_id=lid,
        user_id=uid,
        usage_event_key=f"job:{j_race}:att:{claimed_b.attempt_count}:manual-worker-b",
        amount=1,
        job_id=j_race,
    )
    late_reconciled = await qm.reconcile_job_reservations(j_race)
    assert late_reconciled == []
    async with sf() as db:
        rb_row = (await db.execute(select(QuotaReservation).where(QuotaReservation.id == res_b.reservation_id))).scalar_one()
        assert rb_row.state == "reserved"
    await qm.release_pre_dispatch(res_b.reservation_id)
    await w_b._transition_non_success(
        job_id=j_race,
        lease_token=claimed_b.lease_token,
        new_state="cancelled",
        reason_code="test_cleanup",
        retry_after_seconds=None,
        now=t0 + timedelta(minutes=5),
    )

    # Part 2: `reconcile_stale_leases()` SAVEPOINT rollback when fenced `AssessmentJob` UPDATE gets `rowcount == 0`
    claimed_sp = await w_a.claim_next_job(target_job_id=j_savepoint, now=t0)
    assert claimed_sp is not None
    lid_sp = await qm.ensure_ledger(
        stable_resource_key="provider:openrouter-sp",
        modality_meter="writing_text",
        period_bucket=t0.strftime("%Y-%m-%d"),
        user_id=uid,
        budget_limit=50,
        max_concurrent=2,
    )
    res_sp = await qm.reserve(
        ledger_id=lid_sp,
        user_id=uid,
        usage_event_key=f"job:{j_savepoint}:att:1:savepoint-probe",
        amount=1,
        job_id=j_savepoint,
    )

    orig_in_session = qm.reconcile_job_reservations_in_session

    async def _interpose_lease_change_before_fence_upd(session: Any, **kwargs: Any) -> bool:
        had_post = await orig_in_session(session, **kwargs)
        if kwargs.get("job_id") == j_savepoint:
            # Simulate concurrent lease renewal/change before `reconcile_stale_leases` runs its fenced UPDATE
            from sqlalchemy import update as sa_update

            await session.execute(
                sa_update(AssessmentJob)
                .where(AssessmentJob.id == j_savepoint)
                .values(lease_owner="concurrent-fresh-owner:1234567890abcdef")
            )
        return had_post

    qm.reconcile_job_reservations_in_session = _interpose_lease_change_before_fence_upd  # type: ignore[method-assign]
    try:
        reaped_count = await w_b.reconcile_stale_leases(now=t0 + timedelta(minutes=10))
    finally:
        qm.reconcile_job_reservations_in_session = orig_in_session  # type: ignore[method-assign]

    assert reaped_count == 0
    async with sf() as db:
        sp_res_row = (
            await db.execute(select(QuotaReservation).where(QuotaReservation.id == res_sp.reservation_id))
        ).scalar_one()
        sp_ledger = (await db.execute(select(QuotaLedger).where(QuotaLedger.id == lid_sp))).scalar_one()
        assert sp_res_row.state == "reserved"
        assert sp_ledger.reserved_usage == 1
        assert sp_ledger.active_in_flight == 1
    await qm.release_pre_dispatch(res_sp.reservation_id)
