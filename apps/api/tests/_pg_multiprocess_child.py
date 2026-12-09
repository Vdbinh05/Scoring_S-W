"""Isolated OS child-process worker entrypoint for two-PID PostgreSQL 16 concurrency tests (`BE-12-005`).

Safety & Honesty Rules:
- Reads `SW_TEST_POSTGRES_DSN` strictly from environment (NEVER from argv and NEVER prints it!).
- Validates disposable database name (`test` or `disposable`, never `scoring_sw`) BEFORE creating any engine/socket.
- Unsets all cloud LLM/Speech API keys before importing or running worker/quota logic.
- `ipc_barrier_self_test` mode performs zero DB or network I/O and never claims PostgreSQL locking on SQLite.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

_CLOUD_SECRET_ENV_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "AZURE_SPEECH_KEY",
    "CLAUDE_API_KEY",
)

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parent.parent
for _path_str in (str(API_ROOT), str(REPO_ROOT)):
    if _path_str not in sys.path:
        sys.path.insert(0, _path_str)


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _wait_signal(expected: str | None = None) -> str:
    line = sys.stdin.readline()
    if not line:
        raise RuntimeError("Parent closed stdin before child received barrier signal.")
    token = line.strip()
    if expected is not None and token != expected:
        raise RuntimeError(f"Unexpected barrier signal {token!r}; expected {expected!r}.")
    return token


def _require_disposable_pg_dsn() -> str:
    from sqlalchemy.engine import make_url

    raw_dsn = (os.environ.get("SW_TEST_POSTGRES_DSN") or "").strip()
    if not raw_dsn:
        raise RuntimeError("PG_RUNTIME_BLOCKED: SW_TEST_POSTGRES_DSN is unset in child process.")
    parsed = make_url(raw_dsn)
    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(f"Expected postgresql driver, got {parsed.drivername!r}.")
    db_name = (parsed.database or "").strip().lower()
    if not db_name or db_name == "scoring_sw" or ("test" not in db_name and "disposable" not in db_name):
        raise RuntimeError("Refusing to connect to non-disposable PostgreSQL database.")
    return raw_dsn


async def _run_ipc_self_test(tag: str) -> None:
    cloud_present = any(bool(os.environ.get(k)) for k in _CLOUD_SECRET_ENV_KEYS)
    _emit(
        {
            "event": "READY",
            "os_pid": os.getpid(),
            "tag": tag,
            "cloud_keys_present": cloud_present,
        }
    )
    sig = _wait_signal("GO")
    _emit(
        {
            "event": "RESULT",
            "os_pid": os.getpid(),
            "tag": tag,
            "signal": sig,
        }
    )


async def _query_pg_backend_pid(session_factory: Any) -> int:
    from sqlalchemy import text

    async with session_factory() as db:
        pid = (await db.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        return int(pid)


async def _run_claim_job(target_job_id: str) -> None:
    from app.db.session import build_async_engine, build_session_factory

    from services.providers.fixture_examiner import DeterministicFixtureExaminer
    from services.worker.runner import AssessmentWorker

    pg_url = _require_disposable_pg_dsn()
    for k in _CLOUD_SECRET_ENV_KEYS:
        os.environ.pop(k, None)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    try:
        pg_pid = await _query_pg_backend_pid(factory)
        worker = AssessmentWorker(
            session_factory=factory,
            examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
            worker_id=f"mp-claim-{os.getpid()}",
        )
        _emit({"event": "READY", "os_pid": os.getpid(), "pg_backend_pid": pg_pid})
        _wait_signal("GO")
        claimed = await worker.claim_next_job(target_job_id=target_job_id or None)
        _emit(
            {
                "event": "RESULT",
                "os_pid": os.getpid(),
                "pg_backend_pid": pg_pid,
                "claimed_job_id": claimed.job_id if claimed is not None else None,
            }
        )
    finally:
        await engine.dispose()


async def _run_reserve_ceiling(
    *,
    ledger_id: int,
    user_id: str,
    usage_event_key: str,
    amount: int,
) -> None:
    from app.db.session import build_async_engine, build_session_factory

    from services.quota.manager import QuotaExhaustedError, QuotaManager

    pg_url = _require_disposable_pg_dsn()
    for k in _CLOUD_SECRET_ENV_KEYS:
        os.environ.pop(k, None)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    try:
        pg_pid = await _query_pg_backend_pid(factory)
        qm = QuotaManager(factory)
        _emit({"event": "READY", "os_pid": os.getpid(), "pg_backend_pid": pg_pid})
        _wait_signal("GO")
        try:
            handle = await qm.reserve(
                ledger_id=ledger_id,
                user_id=user_id,
                usage_event_key=usage_event_key,
                amount=amount,
            )
            outcome = "reserved"
            res_id: str | None = handle.reservation_id
        except QuotaExhaustedError:
            outcome = "exhausted"
            res_id = None
        _emit(
            {
                "event": "RESULT",
                "os_pid": os.getpid(),
                "pg_backend_pid": pg_pid,
                "outcome": outcome,
                "reservation_id": res_id,
            }
        )
    finally:
        await engine.dispose()


async def _run_stale_lease_holder(*, target_job_id: str, assessment_id: str) -> None:
    from app.db.session import build_async_engine, build_session_factory
    from app.ids import utc_now

    from services.providers.fixture_examiner import DeterministicFixtureExaminer
    from services.scoring.engine import MaterializedAssessmentResult, ValidatedCriterionResult
    from services.scoring.invariants import MANDATORY_SINGLE_TASK_LIMITATION
    from services.verifier.text_verifier import VerifiedTextEvidence
    from services.worker.runner import AssessmentWorker

    pg_url = _require_disposable_pg_dsn()
    for k in _CLOUD_SECRET_ENV_KEYS:
        os.environ.pop(k, None)

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    try:
        pg_pid = await _query_pg_backend_pid(factory)
        t0 = utc_now()
        worker = AssessmentWorker(
            session_factory=factory,
            examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
            worker_id="mp-pid-a",
            lease_ttl_seconds=5,
        )
        claimed = await worker.claim_next_job(target_job_id=target_job_id, now=t0)
        if claimed is None:
            raise RuntimeError(f"PID A failed to claim target job {target_job_id}.")

        _emit(
            {
                "event": "CLAIMED",
                "os_pid": os.getpid(),
                "pg_backend_pid": pg_pid,
                "lease_token": claimed.lease_token,
            }
        )
        _wait_signal("RESUME_STALE_WRITE")

        quote = "Public transit reduces urban congestion"
        q_start = claimed.answer.index(quote)
        q_end = q_start + len(quote)
        stale_result = MaterializedAssessmentResult(
            quality="provisional",
            overall_estimate=Decimal("4.0"),
            criteria=[
                ValidatedCriterionResult(
                    code=c,
                    band=Decimal("4.0"),
                    rationale="STALE_MP_PID_A_MUST_BE_FENCED",
                    rationale_vi=None,
                )
                for c in ("TR", "CC", "LR", "GRA")
            ],
            evidence=[
                VerifiedTextEvidence(
                    id="ev-stale-mp",
                    criterion="TR",
                    quote=quote,
                    start=q_start,
                    end=q_end,
                    comment="Stale PID A write",
                )
            ],
            limitations=[MANDATORY_SINGLE_TASK_LIMITATION],
            version_rubric="sw-rubric-v1",
            version_protocol="sw-blind-protocol-v1",
            version_model="deterministic-synthetic-stub-v1",
            version_calibration=None,
        )
        mat_out = await worker._materialize_success(
            job_id=target_job_id,
            lease_token=claimed.lease_token,
            assessment_id=assessment_id,
            result=stale_result,
            now=t0 + timedelta(seconds=60),
        )
        trans_out = await worker._transition_non_success(
            job_id=target_job_id,
            lease_token=claimed.lease_token,
            new_state="failed",
            reason_code="internal_scoring_error",
            retry_after_seconds=None,
            now=t0 + timedelta(seconds=61),
        )
        _emit(
            {
                "event": "RESULT",
                "os_pid": os.getpid(),
                "pg_backend_pid": pg_pid,
                "materialize_state": mat_out.final_state,
                "materialize_reason": mat_out.reason_code,
                "transition_state": trans_out.final_state,
                "transition_reason": trans_out.reason_code,
            }
        )
    finally:
        await engine.dispose()


async def _run_lease_takeover_committer(*, target_job_id: str) -> None:
    from app.db.session import build_async_engine, build_session_factory
    from app.ids import utc_now

    from services.providers.base import RawCriterionScore, RawEvidenceItem, RawExaminerEvaluation
    from services.scoring.prompts import BlindScoringInput
    from services.worker.runner import AssessmentWorker

    pg_url = _require_disposable_pg_dsn()
    for k in _CLOUD_SECRET_ENV_KEYS:
        os.environ.pop(k, None)

    class _AuthoritativePidBExaminer:
        provider_id = "deterministic-synthetic-stub"
        is_fixture = True
        model_family = "fixture"

        async def evaluate(
            self,
            inp: BlindScoringInput,
            *,
            consent_cloud_text: bool,
            examiner_role: str = "examiner_a",
            repair_feedback: str | None = None,
        ) -> RawExaminerEvaluation:
            quote = "Public transit reduces urban congestion"
            q_start = inp.answer.index(quote)
            q_end = q_start + len(quote)
            return RawExaminerEvaluation(
                model_id="deterministic-synthetic-stub-v1",
                criteria=[
                    RawCriterionScore(code=c, band=Decimal("7.0"), rationale="VALID_MP_PID_B_RESULT")
                    for c in ("TR", "CC", "LR", "GRA")
                ],
                evidence=[
                    RawEvidenceItem("ev-valid-mp", "TR", quote, q_start, q_end, "Valid PID B comment.")
                ],
            )

    engine = build_async_engine(pg_url)
    factory = build_session_factory(engine)
    try:
        pg_pid = await _query_pg_backend_pid(factory)
        worker = AssessmentWorker(
            session_factory=factory,
            examiner_resolver=lambda *_a, **_kw: _AuthoritativePidBExaminer(),
            worker_id="mp-pid-b",
            lease_ttl_seconds=30,
        )
        _emit({"event": "READY", "os_pid": os.getpid(), "pg_backend_pid": pg_pid})
        _wait_signal("GO")

        t_expired = utc_now() + timedelta(seconds=30)
        reconciled = await worker.reconcile_stale_leases(now=t_expired)
        outcome = await worker.process_one(
            target_job_id=target_job_id,
            now=t_expired + timedelta(seconds=15),
        )
        _emit(
            {
                "event": "RESULT",
                "os_pid": os.getpid(),
                "pg_backend_pid": pg_pid,
                "reconciled": reconciled,
                "processed": outcome.processed,
                "final_state": outcome.final_state,
            }
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        required=True,
        choices=(
            "ipc_barrier_self_test",
            "claim_job",
            "reserve_ceiling",
            "stale_lease_holder",
            "lease_takeover_committer",
        ),
    )
    parser.add_argument("--tag", default="child")
    parser.add_argument("--target-job-id", default="")
    parser.add_argument("--assessment-id", default="")
    parser.add_argument("--ledger-id", type=int, default=0)
    parser.add_argument("--user-id", default="")
    parser.add_argument("--usage-event-key", default="")
    parser.add_argument("--amount", type=int, default=1)
    args = parser.parse_args()

    if args.mode == "ipc_barrier_self_test":
        asyncio.run(_run_ipc_self_test(args.tag))
    elif args.mode == "claim_job":
        asyncio.run(_run_claim_job(args.target_job_id))
    elif args.mode == "reserve_ceiling":
        asyncio.run(
            _run_reserve_ceiling(
                ledger_id=args.ledger_id,
                user_id=args.user_id,
                usage_event_key=args.usage_event_key,
                amount=args.amount,
            )
        )
    elif args.mode == "stale_lease_holder":
        asyncio.run(
            _run_stale_lease_holder(
                target_job_id=args.target_job_id,
                assessment_id=args.assessment_id,
            )
        )
    elif args.mode == "lease_takeover_committer":
        asyncio.run(_run_lease_takeover_committer(target_job_id=args.target_job_id))


if __name__ == "__main__":
    main()
