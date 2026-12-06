"""Transactional outbox & background job worker with short DB transactions, bounded retries, and lease reconciliation.

Key guarantees (`#7` & `#12`):
- Claim transaction (`<10ms`): uses `FOR UPDATE SKIP LOCKED` on PostgreSQL (or conditional `UPDATE` check on SQLite dev fallback), commits immediately, and releases the DB session before any external I/O.
- External LLM/Examiner execution runs with ZERO open DB transactions or row locks.
- Persist transaction (`<10ms`): verifies lease ownership (`fencing`), writes materialized assessment + criteria + evidence, and transitions job state atomically.
- `mock` mode is NEVER silently downgraded when `calibration_version` is absent (`deferred` with `mock_calibration_unavailable`).
- `429 Retry-After` transitions cleanly to `deferred` (`provider_rate_limited`) with jittered `next_attempt_at`.
- Stale `processing` leases after worker crash are reconciled via `reconcile_stale_leases()` without blind quota refunds.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import secrets
from collections.abc import Callable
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
)
from services.scoring.engine import (
    MaterializedAssessmentResult,
    execute_blind_task2_scoring,
)
from services.scoring.retrieval import SafeBM25Retriever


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


@dataclass(slots=True, frozen=True)
class WorkerStepOutcome:
    processed: bool
    job_id: str | None = None
    final_state: str | None = None
    reason_code: str | None = None


def _invoke_resolver(
    resolver: Callable[..., Any],
    provider_id: str | None,
    consent_cloud_text: bool,
) -> Any:
    params = inspect.signature(resolver).parameters
    if "consent_cloud_text" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return resolver(provider_id, consent_cloud_text=consent_cloud_text)
    return resolver(provider_id)


def _compute_jittered_backoff(base_seconds: int, attempt: int) -> int:
    exp = min(300, base_seconds * (2 ** max(0, attempt - 1)))
    jitter = secrets.randbelow(4)  # 0..3s deterministic-safe CSPRNG jitter
    return max(1, exp + jitter)


class AssessmentWorker:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        examiner_resolver: Callable[[str | None], ExaminerPort],
        secondary_examiner_resolver: Callable[[str | None], ExaminerPort | None] | None = None,
        tie_breaker_resolver: Callable[[str | None], ExaminerPort | None] | None = None,
        retriever: SafeBM25Retriever | None = None,
        calibration_version: str | None = None,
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
        self.worker_id = worker_id or f"worker-{secrets.token_hex(4)}"
        self._lease_ttl_seconds = max(5, lease_ttl_seconds)
        self._call_timeout_seconds = max(1.0, call_timeout_seconds)

    async def claim_next_job(
        self,
        *,
        target_job_id: str | None = None,
        now: datetime | None = None,
    ) -> ClaimedJobPayload | None:
        """Short transaction (`<10ms`): atomically claim 1 ready job and release connection."""
        ts = now or utc_now()
        lease_until = ts + timedelta(seconds=self._lease_ttl_seconds)

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                stmt = (
                    select(AssessmentJob)
                    .where(
                        AssessmentJob.state.in_(("queued", "deferred")),
                        or_(
                            AssessmentJob.next_attempt_at.is_(None),
                            AssessmentJob.next_attempt_at <= ts,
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

                if dialect != "postgresql":
                    # Conditional atomic state transition check on SQLite dev fallback
                    upd = (
                        update(AssessmentJob)
                        .where(
                            AssessmentJob.id == candidate.id,
                            AssessmentJob.state.in_(("queued", "deferred")),
                        )
                        .values(
                            state="processing",
                            lease_owner=self.worker_id,
                            lease_expires_at=lease_until,
                            attempt_count=AssessmentJob.attempt_count + 1,
                            updated_at=ts,
                        )
                    )
                    res = await session.execute(upd)
                    if res.rowcount != 1:
                        return None
                    await session.refresh(candidate)
                else:
                    candidate.state = "processing"
                    candidate.lease_owner = self.worker_id
                    candidate.lease_expires_at = lease_until
                    candidate.attempt_count += 1
                    candidate.updated_at = ts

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
                )

    async def process_one(
        self,
        *,
        target_job_id: str | None = None,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        claimed = await self.claim_next_job(target_job_id=target_job_id, now=now)
        if claimed is None:
            return WorkerStepOutcome(processed=False)

        # BE-TKT-009: Enforce BYOK ownership and active connection guard before any execution!
        if claimed.byok_guard_failure is not None:
            guard_state, guard_reason = claimed.byok_guard_failure
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state=guard_state,
                reason_code=guard_reason,
                retry_after_seconds=None,
                now=now,
            )

        # Practice (`daily`/`advanced`) vs `mock` separation: NEVER silently downgrade `mock` when uncalibrated!
        if claimed.mode == "mock" and not self._calibration_version:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="deferred",
                reason_code="mock_calibration_unavailable",
                retry_after_seconds=300,
                now=now,
            )

        if claimed.task != "task2":
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="failed",
                reason_code="task_feature_gated",
                retry_after_seconds=None,
                now=now,
            )

        # External scoring runs strictly OUTSIDE any DB session/transaction
        try:
            primary = _invoke_resolver(
                self._examiner_resolver, claimed.provider_id, claimed.consent_cloud_text
            )
            secondary = (
                _invoke_resolver(
                    self._secondary_resolver, claimed.provider_id, claimed.consent_cloud_text
                )
                if self._secondary_resolver is not None
                else None
            )
            tie_breaker = (
                _invoke_resolver(
                    self._tie_breaker_resolver, claimed.provider_id, claimed.consent_cloud_text
                )
                if self._tie_breaker_resolver is not None
                else None
            )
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
        except ProviderMissingCredentialsError as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="deferred",
                reason_code=exc.reason_code,
                retry_after_seconds=60,
                now=now,
            )
        except ProviderRateLimitError as exc:
            delay = _compute_jittered_backoff(exc.retry_after_seconds, 1)
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="deferred",
                reason_code="provider_rate_limited",
                retry_after_seconds=delay,
                now=now,
            )
        except ProviderTransientError as exc:
            if claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(exc.retry_after_seconds, claimed.attempt_count)
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    new_state="deferred",
                    reason_code=exc.reason_code,
                    retry_after_seconds=delay,
                    now=now,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=now,
            )
        except TimeoutError:
            if claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(10, claimed.attempt_count)
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    new_state="deferred",
                    reason_code="worker_timeout",
                    retry_after_seconds=delay,
                    now=now,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="failed",
                reason_code="worker_timeout",
                retry_after_seconds=None,
                now=now,
            )
        except ProviderPolicyError as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=now,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                new_state="failed",
                reason_code="internal_scoring_error",
                retry_after_seconds=None,
                now=now,
            )

        return await self._persist_materialized_result(
            job_id=claimed.job_id,
            assessment_id=claimed.assessment_id,
            result=result,
            now=now,
        )

    async def _transition_non_success(
        self,
        *,
        job_id: str,
        new_state: str,
        reason_code: str,
        retry_after_seconds: int | None,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        next_at = (
            ts + timedelta(seconds=retry_after_seconds)
            if new_state == "deferred" and retry_after_seconds is not None
            else None
        )
        async with self._session_factory() as session:
            async with session.begin():
                job = (
                    await session.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))
                ).scalar_one_or_none()
                if job is None or job.state != "processing" or job.lease_owner != self.worker_id:
                    return WorkerStepOutcome(processed=False, job_id=job_id, final_state="stale_fenced")
                job.state = new_state
                job.reason_code = reason_code
                job.retry_after_seconds = retry_after_seconds
                job.next_attempt_at = next_at
                job.lease_owner = None
                job.lease_expires_at = None
                job.updated_at = ts

        return WorkerStepOutcome(
            processed=True,
            job_id=job_id,
            final_state=new_state,
            reason_code=reason_code,
        )

    async def _persist_materialized_result(
        self,
        *,
        job_id: str,
        assessment_id: str,
        result: MaterializedAssessmentResult,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                job = (
                    await session.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))
                ).scalar_one_or_none()
                if job is None or job.state != "processing" or job.lease_owner != self.worker_id:
                    return WorkerStepOutcome(processed=False, job_id=job_id, final_state="stale_fenced")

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

                reason = "needs_human_review" if result.quality == "needs_human_review" else None
                job.state = "succeeded"
                job.reason_code = reason
                job.retry_after_seconds = None
                job.next_attempt_at = None
                job.lease_owner = None
                job.lease_expires_at = None
                job.updated_at = ts

        return WorkerStepOutcome(
            processed=True,
            job_id=job_id,
            final_state="succeeded",
            reason_code="needs_human_review" if result.quality == "needs_human_review" else None,
        )

    async def reconcile_stale_leases(self, *, now: datetime | None = None) -> int:
        """Recover orphaned `processing` jobs whose worker lease expired (no blind quota refund)."""
        ts = now or utc_now()
        recovered = 0
        async with self._session_factory() as session:
            async with session.begin():
                stale_jobs = (
                    await session.execute(
                        select(AssessmentJob).where(
                            AssessmentJob.state == "processing",
                            AssessmentJob.lease_expires_at.is_not(None),
                            AssessmentJob.lease_expires_at <= ts,
                        )
                    )
                ).scalars().all()
                for job in stale_jobs:
                    job.reconciled_count += 1
                    job.lease_owner = None
                    job.lease_expires_at = None
                    job.updated_at = ts

                    if job.byok_connection_id is not None:
                        byok_row = (
                            await session.execute(
                                select(ByokConnection).where(ByokConnection.id == job.byok_connection_id)
                            )
                        ).scalar_one_or_none()
                        if byok_row is not None and byok_row.user_id != job.user_id:
                            job.state = "failed"
                            job.reason_code = "cross_user_key_borrowing_forbidden"
                            job.retry_after_seconds = None
                            job.next_attempt_at = None
                            recovered += 1
                            continue
                        if byok_row is None or byok_row.status != "active" or not byok_row.ciphertext_b64:
                            job.state = "cancelled"
                            job.reason_code = "byok_disconnected"
                            job.retry_after_seconds = None
                            job.next_attempt_at = None
                            recovered += 1
                            continue

                    if job.attempt_count < job.max_attempts:
                        job.state = "deferred"
                        job.reason_code = "lease_expired_reconciled"
                        job.retry_after_seconds = 10
                        job.next_attempt_at = ts + timedelta(seconds=10)
                    else:
                        job.state = "failed"
                        job.reason_code = "lease_expired_max_attempts"
                        job.retry_after_seconds = None
                        job.next_attempt_at = None
                    recovered += 1
        return recovered
