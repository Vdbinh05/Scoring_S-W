"""Transactional outbox & background job worker with runtime quota metering, bounded retries, and atomic lease fencing.

Key guarantees (`#7`, `#12`, `BE-006`, `BE-009`, `BE-010`):
- Claim transaction (`<10ms`): issues a unique per-claim fencing token (`lease_token`), uses `FOR UPDATE SKIP LOCKED`
  on PostgreSQL + conditional `UPDATE`, commits immediately, and releases the DB session before any external I/O.
- Runtime quota & consent gate (`BE-006`): wraps every cloud `ExaminerPort` (`primary`, `secondary`, `tie_breaker`,
  and `repair`) so `consent_cloud_text=True` is enforced, quota is reserved before dispatch, `mark_dispatch_started`
  is recorded immediately before the outbound call, `commit_usage` settles on response, `release_pre_dispatch` runs
  ONLY if failure occurred strictly before `mark_dispatch_started`, `halt_on_provider_auth_error` halts on `401/403`,
  and post-dispatch timeouts/network ambiguities transition to `reconcile_pending_unknown_usage` with `0` blind retries.
- Bounded retries & config holds (`BE-009`): separates unscheduled config holds (`missing_credentials`,
  `mock_calibration_unavailable`, `dual_examiner_family_unavailable`) from transient retries, honors full `Retry-After`
  even when `> 300s`, and enforces `max_attempts` on `429` rate limits.
- Atomic DB lease fencing & persistence isolation (`BE-010`): conditional `UPDATE ... WHERE id = :job_id AND
  state = 'processing' AND lease_owner = :lease_token` inside the same transaction as result materialization,
  aborting stale workers without overwriting completed results or double-settling quota, and isolating DB persistence
  failures per job.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.db.models import (
    Assessment,
    AssessmentCriterion,
    AssessmentEvidence,
    AssessmentJob,
    ByokConnection,
    OutboxEvent,
    Submission,
)
from app.ids import utc_now
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.providers.base import (
    ExaminerPort,
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
    RawExaminerEvaluation,
)
from services.quota.manager import (
    QuotaConcurrencyError,
    QuotaError,
    QuotaExhaustedError,
    QuotaManager,
    ReservationHandle,
)
from services.scoring.engine import (
    MaterializedAssessmentResult,
    execute_blind_task2_scoring,
)
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import SafeBM25Retriever

CONFIG_HOLD_REASONS: frozenset[str] = frozenset(
    {
        "mock_calibration_unavailable",
        "missing_credentials",
        "dual_examiner_family_unavailable",
    }
)

LOCAL_NON_CLOUD_PROVIDERS: frozenset[str] = frozenset(
    {
        "deterministic-synthetic-stub",
        "fixture",
        "ollama_local",
        "local",
    }
)


class _StaleLeaseAbortedError(Exception):
    """Internal signal raised when a worker detects its job lease was revoked mid-execution."""


@dataclass(slots=True, frozen=True)
class ClaimedJobPayload:
    job_id: str
    user_id: str
    assessment_id: str
    submission_id: str
    byok_connection_id: str | None
    byok_guard_failure: tuple[str, str] | None
    task: str
    mode: str
    prompt: str
    answer: str
    consent_cloud_text: bool
    provider_id: str | None
    locale: str
    attempt_count: int
    max_attempts: int
    lease_token: str = ""


@dataclass(slots=True, frozen=True)
class WorkerStepOutcome:
    processed: bool
    job_id: str | None = None
    final_state: str | None = None
    reason_code: str | None = None


@dataclass(slots=True)
class _JobDispatchMeterContext:
    call_seq: int = 0
    post_dispatch_ambiguity: bool = False

    def next_call_seq(self) -> int:
        self.call_seq += 1
        return self.call_seq


def _is_cloud_examiner(examiner: ExaminerPort) -> bool:
    if getattr(examiner, "is_fixture", False) is True:
        return False
    pid = (getattr(examiner, "provider_id", "") or "").strip()
    return not (pid in LOCAL_NON_CLOUD_PROVIDERS or pid.startswith("deterministic-synthetic-stub"))


def _is_mock_calibration_ready(calibration_version: str | None) -> bool:
    if not calibration_version:
        return False
    try:
        from services.scoring.calibration import has_verified_mock_calibration  # type: ignore[import-not-found]
    except ImportError:
        return True
    return bool(has_verified_mock_calibration(calibration_version))


def _invoke_resolver(
    resolver: Callable[..., Any],
    provider_id: str | None,
    consent_cloud_text: bool,
    mode: str = "daily",
) -> Any:
    params = inspect.signature(resolver).parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kw: dict[str, Any] = {}
    if "consent_cloud_text" in params or accepts_var_kw:
        kw["consent_cloud_text"] = consent_cloud_text
    if "mode" in params or accepts_var_kw:
        kw["mode"] = mode
    return resolver(provider_id, **kw)


def _compute_jittered_backoff(
    base_seconds: int,
    attempt: int,
    *,
    min_floor_seconds: int | None = None,
) -> int:
    """Compute bounded exponential backoff while NEVER clamping below an explicit `min_floor_seconds` (e.g. `Retry-After > 300s`)."""
    floor = max(1, min_floor_seconds if min_floor_seconds is not None else 1)
    exp = max(floor, min(300, base_seconds * (2 ** max(0, attempt - 1))))
    jitter = secrets.randbelow(4)  # 0..3s CSPRNG jitter
    return max(floor, exp + jitter)


class QuotaMeteredExaminer:
    """Outbound cloud `ExaminerPort` gate enforcing consent, lease validity, quota reservation, dispatch marker, and honest reconciliation."""

    def __init__(
        self,
        *,
        inner: ExaminerPort,
        quota_manager: QuotaManager,
        ctx: _JobDispatchMeterContext,
        job_id: str,
        user_id: str,
        attempt_count: int,
        period_bucket: str,
        budget_limit: int,
        max_concurrent: int,
        verify_lease_fn: Callable[[], Awaitable[bool]],
        pre_dispatch_hook: Callable[[ReservationHandle], Awaitable[None]] | None = None,
    ) -> None:
        self._inner = inner
        self._quota_manager = quota_manager
        self._ctx = ctx
        self._job_id = job_id
        self._user_id = user_id
        self._attempt_count = attempt_count
        self._period_bucket = period_bucket
        self._budget_limit = budget_limit
        self._max_concurrent = max_concurrent
        self._verify_lease_fn = verify_lease_fn
        self._pre_dispatch_hook = pre_dispatch_hook

    @property
    def provider_id(self) -> str:
        return str(getattr(self._inner, "provider_id", "unknown"))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _preflight_local_adapter_checks(self, *, consent_cloud_text: bool) -> None:
        pid = self.provider_id
        if not consent_cloud_text:
            raise ProviderPolicyError(
                pid,
                "consent_required",
                f"Cloud consent is required before dispatching text to '{pid}'.",
            )
        if type(self._inner).__name__ == "DisabledProviderAdapter":
            reason = str(getattr(self._inner, "reason", "Provider disabled by policy."))
            raise ProviderPolicyError(pid, "disabled_by_policy", reason)
        key_getter = getattr(self._inner, "_api_key_getter", None)
        if callable(key_getter) and not key_getter():
            raise ProviderMissingCredentialsError(pid)
        if (
            getattr(self._inner, "tier", None) == "free"
            and hasattr(self._inner, "allow_training_tier")
            and not bool(self._inner.allow_training_tier)
        ):
            raise ProviderPolicyError(
                pid,
                "training_tier_blocked",
                f"Provider '{pid}' free training tier is blocked by policy.",
            )
        breakers = getattr(self._inner, "_breakers", None)
        if breakers is not None and hasattr(breakers, "check_before_call"):
            breakers.check_before_call(pid)

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        if not _is_cloud_examiner(self._inner):
            return await self._inner.evaluate(
                inp,
                consent_cloud_text=consent_cloud_text,
                examiner_role=examiner_role,
                repair_feedback=repair_feedback,
            )

        self._preflight_local_adapter_checks(consent_cloud_text=consent_cloud_text)

        if not await self._verify_lease_fn():
            raise _StaleLeaseAbortedError()

        stable_resource_key = getattr(self._inner, "stable_resource_key", None) or f"provider:{self.provider_id}"
        ledger_id = await self._quota_manager.ensure_ledger(
            stable_resource_key=stable_resource_key,
            modality_meter="writing_text",
            period_bucket=self._period_bucket,
            user_id=self._user_id,
            budget_limit=self._budget_limit,
            max_concurrent=self._max_concurrent,
        )
        call_seq = self._ctx.next_call_seq()
        role_tag = "".join(ch for ch in examiner_role if ch.isalnum() or ch in {"_", "-"})[:24] or "eval"
        usage_event_key = f"job:{self._job_id}:att:{self._attempt_count}:call:{call_seq}:{role_tag}"

        handle = await self._quota_manager.reserve(
            ledger_id=ledger_id,
            user_id=self._user_id,
            usage_event_key=usage_event_key,
            amount=1,
            job_id=self._job_id,
        )

        dispatch_started = False
        try:
            if not await self._verify_lease_fn():
                await asyncio.shield(self._quota_manager.release_pre_dispatch(handle.reservation_id))
                raise _StaleLeaseAbortedError()
            if self._pre_dispatch_hook is not None:
                await self._pre_dispatch_hook(handle)
            await self._quota_manager.mark_dispatch_started(handle.reservation_id)
            dispatch_started = True
        except _StaleLeaseAbortedError:
            raise
        except BaseException:
            if not dispatch_started:
                await asyncio.shield(self._quota_manager.release_pre_dispatch(handle.reservation_id))
            raise

        try:
            raw_eval = await self._inner.evaluate(
                inp,
                consent_cloud_text=consent_cloud_text,
                examiner_role=examiner_role,
                repair_feedback=repair_feedback,
            )
        except ValueError:
            # HTTP 200 payload returned from upstream but failed schema parse -> 1 request unit was consumed
            if not await self._verify_lease_fn():
                raise _StaleLeaseAbortedError() from None
            try:
                await self._quota_manager.commit_usage(handle.reservation_id)
            except QuotaError as q_exc:
                if q_exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                    raise _StaleLeaseAbortedError() from None
                raise
            raise
        except ProviderRateLimitError:
            # Authoritative HTTP 429 rejection -> 0 inference units executed; release reserved & in-flight via 0-unit commit
            if not await self._verify_lease_fn():
                raise _StaleLeaseAbortedError() from None
            try:
                await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
            except QuotaError as q_exc:
                if q_exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                    raise _StaleLeaseAbortedError() from None
                raise
            raise
        except ProviderPolicyError as exc:
            if exc.reason_code == "provider_auth_rejected":
                await asyncio.shield(self._quota_manager.halt_on_provider_auth_error(handle.reservation_id))
            elif await self._verify_lease_fn():
                try:
                    await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                except QuotaError:
                    await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
            raise
        except BaseException:
            # Post-dispatch timeout, task cancellation (asyncio.wait_for), network error, or upstream 5xx ambiguity:
            # NEVER blind-refund; transition to reconcile_pending_unknown_usage and forbid blind retries!
            self._ctx.post_dispatch_ambiguity = True
            await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
            raise

        # Successful response: verify worker still owns the lease before settling quota!
        if not await self._verify_lease_fn():
            raise _StaleLeaseAbortedError()

        actual_units = getattr(raw_eval, "actual_units", None)
        provider_reported_units = getattr(raw_eval, "provider_reported_units", None)
        try:
            await self._quota_manager.commit_usage(
                handle.reservation_id,
                actual_units=actual_units,
                provider_reported_units=provider_reported_units,
            )
        except QuotaError as q_exc:
            if q_exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                raise _StaleLeaseAbortedError() from None
            raise

        return raw_eval


class AssessmentWorker:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        examiner_resolver: Callable[..., ExaminerPort],
        secondary_examiner_resolver: Callable[..., ExaminerPort | None] | None = None,
        tie_breaker_resolver: Callable[..., ExaminerPort | None] | None = None,
        retriever: SafeBM25Retriever | None = None,
        calibration_version: str | None = None,
        quota_manager: QuotaManager | None = None,
        quota_budget_limit: int = 100,
        quota_max_concurrent: int = 2,
        quota_period_bucket_fn: Callable[[datetime], str] | None = None,
        pre_dispatch_hook: Callable[[ReservationHandle], Awaitable[None]] | None = None,
        worker_id: str | None = None,
        lease_ttl_seconds: int = 60,
        call_timeout_seconds: float = 30.0,
    ) -> None:
        self._session_factory = session_factory
        self._examiner_resolver = examiner_resolver
        self._secondary_resolver = secondary_examiner_resolver
        self._tie_breaker_resolver = tie_breaker_resolver
        self._retriever = retriever
        self._calibration_version = calibration_version
        self._quota_manager = quota_manager if quota_manager is not None else QuotaManager(session_factory)
        self._quota_budget_limit = max(0, int(quota_budget_limit))
        self._quota_max_concurrent = max(1, int(quota_max_concurrent))
        self._quota_period_bucket_fn = quota_period_bucket_fn or (lambda dt: dt.strftime("%Y-%m-%d"))
        self._pre_dispatch_hook = pre_dispatch_hook
        self.worker_id = worker_id or f"worker-{secrets.token_hex(4)}"
        self._lease_ttl_seconds = max(5, lease_ttl_seconds)
        self._call_timeout_seconds = max(1.0, call_timeout_seconds)

    async def _is_lease_still_owned(self, job_id: str, lease_token: str) -> bool:
        async with self._session_factory() as session:
            matched = (
                await session.execute(
                    select(AssessmentJob.id).where(
                        AssessmentJob.id == job_id,
                        AssessmentJob.state == "processing",
                        AssessmentJob.lease_owner == lease_token,
                    )
                )
            ).scalar_one_or_none()
            return matched is not None

    def _wrap_examiner(
        self,
        examiner: ExaminerPort | None,
        *,
        claimed: ClaimedJobPayload,
        ctx: _JobDispatchMeterContext,
        ts: datetime,
    ) -> ExaminerPort | None:
        if examiner is None:
            return None
        return QuotaMeteredExaminer(
            inner=examiner,
            quota_manager=self._quota_manager,
            ctx=ctx,
            job_id=claimed.job_id,
            user_id=claimed.user_id,
            attempt_count=claimed.attempt_count,
            period_bucket=self._quota_period_bucket_fn(ts),
            budget_limit=self._quota_budget_limit,
            max_concurrent=self._quota_max_concurrent,
            verify_lease_fn=lambda: self._is_lease_still_owned(claimed.job_id, claimed.lease_token),
            pre_dispatch_hook=self._pre_dispatch_hook,
        )

    async def claim_next_job(
        self,
        *,
        target_job_id: str | None = None,
        now: datetime | None = None,
    ) -> ClaimedJobPayload | None:
        """Short transaction (`<10ms`): atomically claim 1 eligible job with a unique per-claim `lease_token`."""
        ts = now or utc_now()
        lease_until = ts + timedelta(seconds=self._lease_ttl_seconds)
        lease_token = f"{self.worker_id}:{secrets.token_hex(8)}"

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                stmt = (
                    select(AssessmentJob)
                    .where(
                        AssessmentJob.state.in_(("queued", "deferred")),
                        AssessmentJob.attempt_count < AssessmentJob.max_attempts,
                        or_(
                            AssessmentJob.next_attempt_at.is_(None),
                            AssessmentJob.next_attempt_at <= ts,
                        ),
                        or_(
                            AssessmentJob.state != "deferred",
                            AssessmentJob.next_attempt_at.is_not(None),
                            AssessmentJob.reason_code.is_(None),
                            AssessmentJob.reason_code.not_in(tuple(CONFIG_HOLD_REASONS)),
                        ),
                    )
                    .order_by(AssessmentJob.created_at.asc())
                    .limit(1)
                )
                if target_job_id is not None:
                    stmt = stmt.where(AssessmentJob.id == target_job_id)
                if dialect == "postgresql":
                    stmt = stmt.with_for_update(skip_locked=True)

                candidate = (await session.execute(stmt)).scalar_one_or_none()
                if candidate is None:
                    return None

                upd = (
                    update(AssessmentJob)
                    .where(
                        AssessmentJob.id == candidate.id,
                        AssessmentJob.state.in_(("queued", "deferred")),
                        AssessmentJob.attempt_count < AssessmentJob.max_attempts,
                    )
                    .values(
                        state="processing",
                        lease_owner=lease_token,
                        lease_expires_at=lease_until,
                        attempt_count=AssessmentJob.attempt_count + 1,
                        updated_at=ts,
                    )
                )
                res = await session.execute(upd)
                if res.rowcount != 1:
                    return None
                await session.refresh(candidate)

                # Mark transactional outbox row(s) dispatched
                await session.execute(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.job_id == candidate.id,
                        OutboxEvent.dispatched_at.is_(None),
                    )
                    .values(dispatched_at=ts)
                )

                assessment = (
                    await session.execute(
                        select(Assessment).where(Assessment.id == candidate.assessment_id)
                    )
                ).scalar_one()
                submission = (
                    await session.execute(
                        select(Submission).where(Submission.id == assessment.submission_id)
                    )
                ).scalar_one()

                byok_guard_failure: tuple[str, str] | None = None
                if candidate.byok_connection_id is not None:
                    byok_row = (
                        await session.execute(
                            select(ByokConnection).where(ByokConnection.id == candidate.byok_connection_id)
                        )
                    ).scalar_one_or_none()
                    if byok_row is None:
                        byok_guard_failure = ("cancelled", "byok_disconnected")
                    elif byok_row.user_id != candidate.user_id:
                        byok_guard_failure = ("failed", "cross_user_key_borrowing_forbidden")
                    elif byok_row.status != "active" or not byok_row.ciphertext_b64:
                        byok_guard_failure = ("cancelled", "byok_disconnected")

                return ClaimedJobPayload(
                    job_id=candidate.id,
                    user_id=candidate.user_id,
                    assessment_id=assessment.id,
                    submission_id=submission.id,
                    byok_connection_id=candidate.byok_connection_id,
                    byok_guard_failure=byok_guard_failure,
                    task=submission.task,
                    mode=submission.mode,
                    prompt=submission.prompt,
                    answer=submission.answer,
                    consent_cloud_text=submission.consent_cloud_text,
                    provider_id=submission.provider_id,
                    locale=submission.locale or "en",
                    attempt_count=candidate.attempt_count,
                    max_attempts=candidate.max_attempts,
                    lease_token=lease_token,
                )

    async def release_config_holds(
        self,
        *,
        reason_codes: Iterable[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Explicitly wake parked configuration-held jobs when credentials/calibration become available."""
        ts = now or utc_now()
        target_reasons = tuple(reason_codes) if reason_codes is not None else tuple(CONFIG_HOLD_REASONS)
        if not target_reasons:
            return 0
        async with self._session_factory() as session:
            async with session.begin():
                res = await session.execute(
                    update(AssessmentJob)
                    .where(
                        AssessmentJob.state == "deferred",
                        AssessmentJob.next_attempt_at.is_(None),
                        AssessmentJob.reason_code.in_(target_reasons),
                    )
                    .values(
                        attempt_count=0,
                        next_attempt_at=ts,
                        updated_at=ts,
                    )
                )
                return int(res.rowcount or 0)

    async def process_one(
        self,
        *,
        target_job_id: str | None = None,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        claimed = await self.claim_next_job(target_job_id=target_job_id, now=ts)
        if claimed is None:
            return WorkerStepOutcome(processed=False)

        # BE-TKT-009: Enforce BYOK ownership and active connection guard before any execution!
        if claimed.byok_guard_failure is not None:
            guard_state, guard_reason = claimed.byok_guard_failure
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state=guard_state,
                reason_code=guard_reason,
                retry_after_seconds=None,
                now=ts,
            )

        # Practice (`daily`/`advanced`) vs `mock` separation: NEVER silently downgrade `mock` when uncalibrated!
        if claimed.mode == "mock" and not _is_mock_calibration_ready(self._calibration_version):
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code="mock_calibration_unavailable",
                retry_after_seconds=300,
                schedule_wakeup=False,
                now=ts,
            )

        if claimed.task != "task2":
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="task_feature_gated",
                retry_after_seconds=None,
                now=ts,
            )

        meter_ctx = _JobDispatchMeterContext()

        # External scoring runs strictly OUTSIDE any DB session/transaction
        try:
            raw_primary = _invoke_resolver(
                self._examiner_resolver,
                claimed.provider_id,
                claimed.consent_cloud_text,
                mode=claimed.mode,
            )
            raw_secondary = (
                _invoke_resolver(
                    self._secondary_resolver,
                    claimed.provider_id,
                    claimed.consent_cloud_text,
                    mode=claimed.mode,
                )
                if self._secondary_resolver is not None
                else None
            )
            if claimed.mode in {"advanced", "mock"} and raw_secondary is None:
                raise ProviderPolicyError(
                    "dual_examiner",
                    "dual_examiner_family_unavailable",
                    f"Mode '{claimed.mode}' requires dual-examiner cross-scoring across two distinct verified model families.",
                )
            raw_tie_breaker = (
                _invoke_resolver(
                    self._tie_breaker_resolver,
                    claimed.provider_id,
                    claimed.consent_cloud_text,
                    mode=claimed.mode,
                )
                if self._tie_breaker_resolver is not None and raw_secondary is not None
                else None
            )

            primary = self._wrap_examiner(raw_primary, claimed=claimed, ctx=meter_ctx, ts=ts)
            assert primary is not None
            secondary = self._wrap_examiner(raw_secondary, claimed=claimed, ctx=meter_ctx, ts=ts)
            tie_breaker = self._wrap_examiner(raw_tie_breaker, claimed=claimed, ctx=meter_ctx, ts=ts)

            result = await asyncio.wait_for(
                execute_blind_task2_scoring(
                    prompt=claimed.prompt,
                    answer=claimed.answer,
                    mode=claimed.mode,
                    locale=claimed.locale,
                    consent_cloud_text=claimed.consent_cloud_text,
                    primary_examiner=primary,
                    secondary_examiner=secondary,
                    tie_breaker_examiner=tie_breaker,
                    retriever=self._retriever,
                    calibration_version=self._calibration_version,
                    max_repairs=1,
                ),
                timeout=self._call_timeout_seconds,
            )
        except _StaleLeaseAbortedError:
            return WorkerStepOutcome(
                processed=False,
                job_id=claimed.job_id,
                final_state="stale_fenced",
                reason_code="lease_lost",
            )
        except ProviderMissingCredentialsError as exc:
            # Missing-config hold: park in `deferred` (`next_attempt_at=None`) without tight-loop re-claiming!
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code=exc.reason_code,
                retry_after_seconds=60,
                schedule_wakeup=False,
                now=ts,
            )
        except ProviderRateLimitError as exc:
            # BE-009: Enforce max_attempts budget AND honor full Retry-After (even when > 300s)!
            if claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(
                    exc.retry_after_seconds,
                    claimed.attempt_count,
                    min_floor_seconds=exc.retry_after_seconds,
                )
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code="provider_rate_limited",
                    retry_after_seconds=delay,
                    now=ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="provider_rate_limited",
                retry_after_seconds=None,
                now=ts,
            )
        except ProviderTransientError as exc:
            # BE-006 & BE-009: Zero blind retries if ambiguity occurred AFTER outbound cloud dispatch started!
            if meter_ctx.post_dispatch_ambiguity:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code=exc.reason_code,
                    retry_after_seconds=None,
                    now=ts,
                )
            if claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(
                    exc.retry_after_seconds,
                    claimed.attempt_count,
                    min_floor_seconds=exc.retry_after_seconds,
                )
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.reason_code,
                    retry_after_seconds=delay,
                    now=ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=ts,
            )
        except TimeoutError:
            # BE-006 & BE-009: Zero blind retries when timeout occurred AFTER outbound cloud dispatch started!
            if meter_ctx.post_dispatch_ambiguity or claimed.attempt_count >= claimed.max_attempts:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code="worker_timeout",
                    retry_after_seconds=None,
                    now=ts,
                )
            delay = _compute_jittered_backoff(10, claimed.attempt_count)
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code="worker_timeout",
                retry_after_seconds=delay,
                now=ts,
            )
        except QuotaConcurrencyError as exc:
            if not meter_ctx.post_dispatch_ambiguity and claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(5, claimed.attempt_count)
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.code,
                    retry_after_seconds=delay,
                    now=ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                now=ts,
            )
        except (QuotaExhaustedError, QuotaError) as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                now=ts,
            )
        except ProviderPolicyError as exc:
            if exc.reason_code in CONFIG_HOLD_REASONS:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.reason_code,
                    retry_after_seconds=300,
                    schedule_wakeup=False,
                    now=ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=ts,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="internal_scoring_error",
                retry_after_seconds=None,
                now=ts,
            )

        # BE-005 & BE-010: Isolate DB persistence errors per job so one bad result never crashes the worker loop!
        try:
            return await self._materialize_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                assessment_id=claimed.assessment_id,
                result=result,
                now=ts,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="persistence_invariant_error",
                retry_after_seconds=None,
                now=ts,
            )

    async def _transition_non_success(
        self,
        *,
        job_id: str,
        lease_token: str,
        new_state: str,
        reason_code: str,
        retry_after_seconds: int | None,
        schedule_wakeup: bool = True,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        next_at = (
            ts + timedelta(seconds=retry_after_seconds)
            if new_state == "deferred" and retry_after_seconds is not None and schedule_wakeup
            else None
        )
        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                if dialect == "postgresql":
                    await session.execute(
                        select(AssessmentJob.id).where(AssessmentJob.id == job_id).with_for_update()
                    )
                fence_upd = await session.execute(
                    update(AssessmentJob)
                    .where(
                        AssessmentJob.id == job_id,
                        AssessmentJob.state == "processing",
                        AssessmentJob.lease_owner == lease_token,
                    )
                    .values(
                        state=new_state,
                        reason_code=reason_code,
                        retry_after_seconds=retry_after_seconds,
                        next_attempt_at=next_at,
                        lease_owner=None,
                        lease_expires_at=None,
                        updated_at=ts,
                    )
                )
                if fence_upd.rowcount != 1:
                    return WorkerStepOutcome(
                        processed=False,
                        job_id=job_id,
                        final_state="stale_fenced",
                        reason_code="lease_lost",
                    )

        return WorkerStepOutcome(
            processed=True,
            job_id=job_id,
            final_state=new_state,
            reason_code=reason_code,
        )

    async def _materialize_success(
        self,
        *,
        job_id: str,
        lease_token: str,
        assessment_id: str,
        result: MaterializedAssessmentResult,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        reason = "needs_human_review" if result.quality == "needs_human_review" else None

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                if dialect == "postgresql":
                    await session.execute(
                        select(AssessmentJob.id).where(AssessmentJob.id == job_id).with_for_update()
                    )

                # Atomic DB fencing FIRST inside the same transaction as Assessment/Criteria/Evidence writes!
                fence_upd = await session.execute(
                    update(AssessmentJob)
                    .where(
                        AssessmentJob.id == job_id,
                        AssessmentJob.state == "processing",
                        AssessmentJob.lease_owner == lease_token,
                    )
                    .values(
                        state="succeeded",
                        reason_code=reason,
                        retry_after_seconds=None,
                        next_attempt_at=None,
                        lease_owner=None,
                        lease_expires_at=None,
                        updated_at=ts,
                    )
                )
                if fence_upd.rowcount != 1:
                    return WorkerStepOutcome(
                        processed=False,
                        job_id=job_id,
                        final_state="stale_fenced",
                        reason_code="lease_lost",
                    )

                assessment = (
                    await session.execute(select(Assessment).where(Assessment.id == assessment_id))
                ).scalar_one()

                await session.execute(
                    delete(AssessmentCriterion).where(AssessmentCriterion.assessment_id == assessment_id)
                )
                await session.execute(
                    delete(AssessmentEvidence).where(AssessmentEvidence.assessment_id == assessment_id)
                )

                assessment.is_materialized = True
                assessment.quality = result.quality
                assessment.overall_estimate = result.overall_estimate
                assessment.limitations_json = json.dumps(
                    [
                        {"code": lim.code, "message": lim.message, "message_vi": lim.message_vi}
                        for lim in result.limitations
                    ],
                    ensure_ascii=False,
                )
                assessment.version_rubric = result.version_rubric
                assessment.version_protocol = result.version_protocol
                assessment.version_model = result.version_model
                assessment.version_calibration = result.version_calibration
                assessment.materialized_at = ts

                for pos, crit in enumerate(result.criteria):
                    session.add(
                        AssessmentCriterion(
                            assessment_id=assessment_id,
                            position=pos,
                            code=crit.code,
                            band=crit.band,
                            rationale=crit.rationale,
                            rationale_vi=crit.rationale_vi,
                        )
                    )

                for pos, ev in enumerate(result.evidence):
                    session.add(
                        AssessmentEvidence(
                            assessment_id=assessment_id,
                            position=pos,
                            evidence_key=ev.id,
                            kind="text",
                            criterion=ev.criterion,
                            quote=ev.quote,
                            start_offset=ev.start,
                            end_offset=ev.end,
                            comment=ev.comment,
                        )
                    )

        return WorkerStepOutcome(
            processed=True,
            job_id=job_id,
            final_state="succeeded",
            reason_code=reason,
        )

    # Keep compatibility alias for callers referencing `_persist_materialized_result`
    _persist_materialized_result = _materialize_success

    async def reconcile_stale_leases(self, *, now: datetime | None = None) -> int:
        """Atomically fence and recover orphaned `processing` jobs whose worker lease expired (no blind quota refund)."""
        ts = now or utc_now()
        reaped_job_ids: list[str] = []

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                stale_stmt = select(AssessmentJob).where(
                    AssessmentJob.state == "processing",
                    AssessmentJob.lease_expires_at.is_not(None),
                    AssessmentJob.lease_expires_at <= ts,
                )
                if dialect == "postgresql":
                    stale_stmt = stale_stmt.with_for_update(skip_locked=True)

                stale_jobs = (await session.execute(stale_stmt)).scalars().all()
                for job in stale_jobs:
                    expected_owner = job.lease_owner
                    new_state: str
                    new_reason: str
                    retry_sec: int | None = None
                    next_at: datetime | None = None

                    if job.byok_connection_id is not None:
                        byok_row = (
                            await session.execute(
                                select(ByokConnection).where(ByokConnection.id == job.byok_connection_id)
                            )
                        ).scalar_one_or_none()
                        if byok_row is not None and byok_row.user_id != job.user_id:
                            new_state = "failed"
                            new_reason = "cross_user_key_borrowing_forbidden"
                        elif byok_row is None or byok_row.status != "active" or not byok_row.ciphertext_b64:
                            new_state = "cancelled"
                            new_reason = "byok_disconnected"
                        elif job.attempt_count < job.max_attempts:
                            new_state = "deferred"
                            new_reason = "lease_expired_reconciled"
                            retry_sec = 10
                            next_at = ts + timedelta(seconds=10)
                        else:
                            new_state = "failed"
                            new_reason = "lease_expired_max_attempts"
                    elif job.attempt_count < job.max_attempts:
                        new_state = "deferred"
                        new_reason = "lease_expired_reconciled"
                        retry_sec = 10
                        next_at = ts + timedelta(seconds=10)
                    else:
                        new_state = "failed"
                        new_reason = "lease_expired_max_attempts"

                    where_clauses: list[Any] = [
                        AssessmentJob.id == job.id,
                        AssessmentJob.state == "processing",
                        AssessmentJob.lease_expires_at.is_not(None),
                        AssessmentJob.lease_expires_at <= ts,
                    ]
                    if expected_owner is None:
                        where_clauses.append(AssessmentJob.lease_owner.is_(None))
                    else:
                        where_clauses.append(AssessmentJob.lease_owner == expected_owner)

                    upd = await session.execute(
                        update(AssessmentJob)
                        .where(*where_clauses)
                        .values(
                            state=new_state,
                            reason_code=new_reason,
                            retry_after_seconds=retry_sec,
                            next_attempt_at=next_at,
                            reconciled_count=AssessmentJob.reconciled_count + 1,
                            lease_owner=None,
                            lease_expires_at=None,
                            updated_at=ts,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    if upd.rowcount == 1:
                        reaped_job_ids.append(job.id)

        for reaped_jid in reaped_job_ids:
            await self._quota_manager.reconcile_job_reservations(reaped_jid)

        return len(reaped_job_ids)
