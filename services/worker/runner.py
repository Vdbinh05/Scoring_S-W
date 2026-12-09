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
import hashlib
import inspect
import json
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.db.models import (
    Assessment,
    AssessmentCriterion,
    AssessmentEvidence,
    AssessmentJob,
    ByokConnection,
    OutboxEvent,
    PrivacyReceipt,
    QuotaLedger,
    SpeakingAudioArtifact,
    Submission,
    WritingVisualAsset,
)
from app.ids import utc_now
from app.schemas_v2 import PromptSnapshotV2DTO, SpeakingPromptSnapshotPartV2DTO
from app.security import sha256_hex
from app.services.speaking_binding import SingleQuestionAudioBinding
from pydantic import ValidationError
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
from services.providers.cache import (
    ScopedEvalCacheKey,
    ScopedEvaluationCache,
    build_consent_fingerprint,
    build_input_sha256,
)
from services.providers.speech_adapters import (
    GROQ_WHISPER_MIN_BILLED_SECONDS,
    FakeAzurePronunciationAdapter,
    FakeWhisperAsrAdapter,
    PronunciationAssessmentPayload,
    PronunciationAssessmentPort,
    SpeechAsrPort,
    TranscriptResult,
)
from services.providers.speech_gateway import (
    MandatorySpeechPolicyQuotaGateway,
    SpeechGatewayLeaseExpiredError,
)
from services.quota.manager import (
    QuotaConcurrencyError,
    QuotaError,
    QuotaExhaustedError,
    QuotaManager,
    ReservationHandle,
    lease_nonce_from_token,
)
from services.scoring.engine import (
    MaterializedAssessmentResult,
    ValidatedCriterionResult,
    execute_blind_task2_scoring,
    execute_blind_writing_scoring,
)
from services.scoring.invariants import LimitationNotice
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import SafeBM25Retriever
from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION, SPEAKING_CRITERIA_ORDER
from services.scoring.speaking_guards import (
    SpeakingV2PartInput,
    evaluate_speaking_v2_assessment,
)
from services.scoring.visual_grounding import (
    DeterministicVisualFixtureExtractor,
    VisualExtractionPort,
    build_grounded_writing_prompt,
    resolve_writing_visual_grounding,
)
from services.storage.audio_probe import read_private_audio_bytes
from services.storage.guards import StorageGuardError, resolve_safe_private_path
from services.verifier.audio_verifier import CandidateAudioEvidence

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
    skill: str = "writing"
    module: str | None = None
    task_subtype: str | None = None
    gt_letter_context_json: str | None = None
    stimulus_source: str | None = None
    approved_stimulus_id: str | None = None
    visual_asset_id: str | None = None
    structured_visual_context_json: str | None = None
    speaking_parts_json: str | None = None
    assessment_scope: str | None = None
    consent_cloud_image: bool = False
    consent_cloud_audio: bool = False
    prompt_snapshot_json: str | None = None


def _load_single_question_snapshot(
    claimed: ClaimedJobPayload,
) -> tuple[SpeakingPromptSnapshotPartV2DTO, SingleQuestionAudioBinding]:
    invalid = StorageGuardError(
        "invalid_single_question_snapshot", "Single-question practice requires one immutable, bound prompt snapshot."
    )
    try:
        snapshot = PromptSnapshotV2DTO.model_validate_json(claimed.prompt_snapshot_json or "")
    except ValidationError as exc:
        raise invalid from exc
    if (
        snapshot.skill != "speaking"
        or snapshot.assessment_scope != "single_question"
        or snapshot.task != claimed.task
        or not snapshot.speaking_parts
        or len(snapshot.speaking_parts) != 1
    ):
        raise invalid
    part = snapshot.speaking_parts[0]
    if (
        part.part not in {"part1", "part3"}
        or part.part != claimed.task
        or not part.question_item_id
        or part.question_item_id != snapshot.question_item_id
        or part.prompt != snapshot.prompt
        or part.question_version != snapshot.prompt_version
        or part.questions != snapshot.questions
        or part.question_text_sha256 != sha256_hex(part.prompt)
    ):
        raise invalid
    if part.questions is not None:
        if len(part.questions) != 1:
            raise invalid
        item = part.questions[0]
        if item.question_item_id != part.question_item_id or item.text != part.prompt:
            raise invalid
    binding = SingleQuestionAudioBinding(
        part=part.part,
        question_id=part.question_id,
        question_version=part.question_version,
        question_item_id=part.question_item_id,
        question_text_sha256=part.question_text_sha256,
        custom_question_id=str(snapshot.custom_question_id) if snapshot.custom_question_id else None,
        custom_question_version=snapshot.custom_question_version,
    )
    return part, binding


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


def _finalize_speaking_substage_statuses(
    new_state: str,
    asr_status: str,
    pa_status: str,
) -> tuple[str, str]:
    """Normalize speaking substage statuses on non-success transitions (`C20-SPEECH-03`, `C20-A-01`).

    Terminal failed/cancelled jobs and deferred jobs never leave `asr_status` or `pa_status`
    stuck in `"pending"` or `"running"`.
    """
    out_asr = asr_status
    out_pa = pa_status
    if new_state == "cancelled":
        if out_asr in {"pending", "running"}:
            out_asr = "withheld"
        if out_pa in {"pending", "running"}:
            out_pa = "withheld"
    elif new_state == "failed":
        if out_asr in {"pending", "running"}:
            out_asr = "failed"
        if out_pa in {"pending", "running"}:
            out_pa = "failed" if out_asr == "succeeded" else "withheld"
    elif new_state == "deferred":
        if out_asr in {"pending", "running"}:
            out_asr = "deferred"
        if out_pa in {"pending", "running"}:
            out_pa = "deferred"
    return out_asr, out_pa


@dataclass(slots=True, frozen=True)
class PrivacyCleanupSweepOutcome:
    checked_receipts: int
    completed_receipts: int
    unlinked_files: int
    remaining_pending: int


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
    task: str = "task2",
    api_version: str = "v1",
) -> Any:
    params = inspect.signature(resolver).parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kw: dict[str, Any] = {}
    if "consent_cloud_text" in params or accepts_var_kw:
        kw["consent_cloud_text"] = consent_cloud_text
    if "mode" in params or accepts_var_kw:
        kw["mode"] = mode
    if "task" in params or accepts_var_kw:
        kw["task"] = task
    if "api_version" in params or accepts_var_kw:
        kw["api_version"] = api_version
    return resolver(provider_id, **kw)


MAX_RETRY_AFTER_SECONDS: int = 31_536_000


def _clamp_retry_seconds(value: int) -> int:
    return max(1, min(MAX_RETRY_AFTER_SECONDS, int(value)))


def _compute_jittered_backoff(
    base_seconds: int,
    attempt: int,
    *,
    min_floor_seconds: int | None = None,
) -> int:
    """Compute bounded exponential backoff while NEVER clamping below an explicit `min_floor_seconds`
    (e.g. `Retry-After > 300s`) and capping upper overflow at `MAX_RETRY_AFTER_SECONDS` (`BE-12-008`).
    """
    safe_base = _clamp_retry_seconds(base_seconds)
    floor = _clamp_retry_seconds(min_floor_seconds) if min_floor_seconds is not None else 1
    exp = max(floor, min(300, safe_base * (2 ** max(0, attempt - 1))))
    jitter = secrets.randbelow(4)  # 0..3s CSPRNG jitter
    return min(MAX_RETRY_AFTER_SECONDS, max(floor, exp + jitter))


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
        lease_token: str = "",
        pre_dispatch_hook: Callable[[ReservationHandle], Awaitable[None]] | None = None,
        eval_cache: ScopedEvaluationCache | None = None,
        claimed_mode: str = "daily",
        claimed_module: str | None = None,
        calibration_version: str | None = None,
        consent_cloud_image: bool = False,
        consent_cloud_audio: bool = False,
        grounding_fingerprint: str = "",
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
        self._lease_nonce = lease_nonce_from_token(lease_token)
        self._pre_dispatch_hook = pre_dispatch_hook
        self._eval_cache = eval_cache
        self._claimed_mode = claimed_mode
        self._claimed_module = claimed_module
        self._calibration_version = calibration_version or ""
        self._consent_cloud_image = consent_cloud_image
        self._consent_cloud_audio = consent_cloud_audio
        self._grounding_fingerprint = grounding_fingerprint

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

        cache_key: ScopedEvalCacheKey | None = None
        if self._eval_cache is not None and repair_feedback is None:
            inner_model = str(
                getattr(self._inner, "model", None) or getattr(self._inner, "model_id", "unknown")
            )
            cache_key = ScopedEvalCacheKey(
                owner_user_id=self._user_id,
                input_sha256=build_input_sha256(
                    skill="speaking" if inp.task in {"speaking_full", "part1", "part2", "part3"} else "writing",
                    task=inp.task,
                    module=self._claimed_module,
                    prompt=inp.prompt,
                    answer=inp.answer,
                    extra_grounding_fingerprint=self._grounding_fingerprint,
                ),
                consent_fingerprint=build_consent_fingerprint(
                    cloud_text=consent_cloud_text,
                    cloud_image=self._consent_cloud_image,
                    cloud_audio=self._consent_cloud_audio,
                ),
                mode=self._claimed_mode,
                protocol_version=PROTOCOL_VERSION,
                provider_id=self.provider_id,
                model_version=inner_model,
                rubric_version=RUBRIC_VERSION,
                calibration_version=self._calibration_version,
                examiner_role=examiner_role,
            )
            cached_eval = self._eval_cache.get(cache_key)
            if isinstance(cached_eval, RawExaminerEvaluation):
                return cached_eval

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
        if self._lease_nonce:
            usage_event_key = (
                f"job:{self._job_id}:att:{self._attempt_count}:lease:{self._lease_nonce}:call:{call_seq}:{role_tag}"
            )
        else:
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
        except QuotaError as exc:
            if not dispatch_started and exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                raise _StaleLeaseAbortedError() from None
            if not dispatch_started:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self._ctx.post_dispatch_ambiguity = True
            raise
        except BaseException:
            if not dispatch_started:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self._ctx.post_dispatch_ambiguity = True
            raise

        settled = False
        try:
            try:
                raw_eval = await self._inner.evaluate(
                    inp,
                    consent_cloud_text=consent_cloud_text,
                    examiner_role=examiner_role,
                    repair_feedback=repair_feedback,
                )
            except ValueError as val_exc:
                # HTTP 200 payload returned from upstream but failed schema parse -> 1 request unit was consumed
                if not await self._verify_lease_fn():
                    raise _StaleLeaseAbortedError() from None
                err_reported_units = getattr(val_exc, "provider_reported_units", None)
                try:
                    await self._quota_manager.commit_usage(
                        handle.reservation_id,
                        provider_reported_units=err_reported_units,
                    )
                    settled = True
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
                    settled = True
                except QuotaError as q_exc:
                    if q_exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                        raise _StaleLeaseAbortedError() from None
                    raise
                raise
            except ProviderPolicyError as exc:
                if exc.reason_code == "provider_auth_rejected":
                    await asyncio.shield(self._quota_manager.halt_on_provider_auth_error(handle.reservation_id))
                    settled = True
                elif await self._verify_lease_fn():
                    try:
                        await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                        settled = True
                    except QuotaError:
                        await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                        settled = True
                raise
            except BaseException:
                # Post-dispatch timeout, task cancellation (asyncio.wait_for), network error, or upstream 5xx ambiguity:
                # NEVER blind-refund; transition to reconcile_pending_unknown_usage and forbid blind retries!
                self._ctx.post_dispatch_ambiguity = True
                await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                settled = True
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
                settled = True
            except QuotaError as q_exc:
                if q_exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                    raise _StaleLeaseAbortedError() from None
                raise

            if cache_key is not None and self._eval_cache is not None:
                self._eval_cache.put(cache_key, raw_eval)
            return raw_eval
        finally:
            if not settled:
                self._ctx.post_dispatch_ambiguity = True
                await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))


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
        enable_writing_task1_local_vertical: bool | None = None,
        enable_deterministic_fixture_examiner: bool = False,
        private_storage_dir: Path | None = None,
        visual_extractor_resolver: Callable[..., VisualExtractionPort | None] | None = None,
        chart_tesseract_path: Path | None = None,
        chart_tessdata_dir: Path | None = None,
        asr_adapter_resolver: Callable[..., SpeechAsrPort | None] | None = None,
        pa_adapter_resolver: Callable[..., PronunciationAssessmentPort | None] | None = None,
        min_billed_stt_seconds: int = GROQ_WHISPER_MIN_BILLED_SECONDS,
        eval_cache: ScopedEvaluationCache | None = None,
        enable_scoped_eval_cache: bool = False,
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
        self._enable_writing_task1_local_vertical = (
            bool(enable_writing_task1_local_vertical)
            if enable_writing_task1_local_vertical is not None
            else bool(getattr(examiner_resolver, "enable_writing_task1_local_vertical", False))
        )
        self._enable_deterministic_fixture_examiner = bool(enable_deterministic_fixture_examiner)
        self._private_storage_dir = private_storage_dir
        self._visual_extractor_resolver = visual_extractor_resolver
        self._chart_tesseract_path = chart_tesseract_path
        self._chart_tessdata_dir = chart_tessdata_dir
        self._asr_adapter_resolver = asr_adapter_resolver
        self._pa_adapter_resolver = pa_adapter_resolver
        self._min_billed_stt_seconds = max(1, int(min_billed_stt_seconds))
        self._eval_cache = eval_cache
        self._enable_scoped_eval_cache = bool(enable_scoped_eval_cache)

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
        grounding_fingerprint: str = "",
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
            lease_token=claimed.lease_token,
            pre_dispatch_hook=self._pre_dispatch_hook,
            eval_cache=self._eval_cache if self._enable_scoped_eval_cache else None,
            claimed_mode=claimed.mode,
            claimed_module=claimed.module,
            calibration_version=self._calibration_version,
            consent_cloud_image=claimed.consent_cloud_image,
            consent_cloud_audio=claimed.consent_cloud_audio,
            grounding_fingerprint=grounding_fingerprint,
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
                    skill=submission.skill,
                    module=submission.module,
                    task_subtype=submission.task_subtype,
                    gt_letter_context_json=submission.gt_letter_context_json,
                    stimulus_source=submission.stimulus_source,
                    approved_stimulus_id=submission.approved_stimulus_id,
                    visual_asset_id=submission.visual_asset_id,
                    structured_visual_context_json=submission.structured_visual_context_json,
                    speaking_parts_json=submission.speaking_parts_json,
                    assessment_scope=submission.assessment_scope,
                    consent_cloud_image=bool(submission.consent_cloud_image),
                    consent_cloud_audio=bool(submission.consent_cloud_audio),
                    prompt_snapshot_json=submission.prompt_snapshot_json,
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
                woken_ids = list(
                    (
                        await session.execute(
                            select(AssessmentJob.id).where(
                                AssessmentJob.state == "deferred",
                                AssessmentJob.next_attempt_at.is_(None),
                                AssessmentJob.reason_code.in_(target_reasons),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if not woken_ids:
                    return 0
                res = await session.execute(
                    update(AssessmentJob)
                    .where(
                        AssessmentJob.id.in_(woken_ids),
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
                await session.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id.in_(woken_ids))
                    .values(dispatched_at=None)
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
            spk_asr = "pending" if claimed.skill == "speaking" else None
            spk_pa = (
                ("pending" if claimed.byok_connection_id else "skipped_no_byok")
                if claimed.skill == "speaking"
                else None
            )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state=guard_state,
                reason_code=guard_reason,
                retry_after_seconds=None,
                asr_status=spk_asr,
                pa_status=spk_pa,
                now=ts,
            )

        # Practice (`daily`/`advanced`) vs `mock` separation: NEVER silently downgrade `mock` when uncalibrated!
        if claimed.mode == "mock" and not _is_mock_calibration_ready(self._calibration_version):
            spk_asr = "pending" if claimed.skill == "speaking" else None
            spk_pa = (
                ("pending" if claimed.byok_connection_id else "skipped_no_byok")
                if claimed.skill == "speaking"
                else None
            )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code="mock_calibration_unavailable",
                retry_after_seconds=300,
                schedule_wakeup=False,
                asr_status=spk_asr,
                pa_status=spk_pa,
                now=ts,
            )

        is_v2_writing = claimed.skill == "writing" and claimed.module is not None
        is_v2_speaking = claimed.skill == "speaking" and (
            claimed.speaking_parts_json is not None or claimed.assessment_scope == "single_question"
        )

        if is_v2_speaking:
            return await self._process_v2_speaking_job(claimed=claimed, ts=ts, now=now)

        if not is_v2_writing:
            if claimed.task == "task1":
                if not self._enable_writing_task1_local_vertical or claimed.mode != "daily":
                    return await self._transition_non_success(
                        job_id=claimed.job_id,
                        lease_token=claimed.lease_token,
                        new_state="failed",
                        reason_code="task_feature_gated",
                        retry_after_seconds=None,
                        now=ts,
                    )
                if claimed.provider_id is not None and claimed.provider_id != "deterministic-synthetic-stub":
                    return await self._transition_non_success(
                        job_id=claimed.job_id,
                        lease_token=claimed.lease_token,
                        new_state="failed",
                        reason_code="provider_not_allowed",
                        retry_after_seconds=None,
                        now=ts,
                    )
            elif claimed.task != "task2":
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code="task_feature_gated",
                    retry_after_seconds=None,
                    now=ts,
                )
        elif claimed.task not in {"task1", "task2"}:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="task_feature_gated",
                retry_after_seconds=None,
                now=ts,
            )

        meter_ctx = _JobDispatchMeterContext()
        api_ver = "v2" if is_v2_writing else "v1"
        visual_grounding_json_out: str | None = None
        visual_source_evidence_json_out: str | None = None
        grounding_fingerprint = ""
        model_runs_out: list[dict[str, str]] = []

        # External scoring runs strictly OUTSIDE any DB session/transaction
        try:
            effective_prompt = claimed.prompt
            academic_visual_grounded: bool | None = None
            if is_v2_writing and claimed.task == "task1":
                visual_row: WritingVisualAsset | None = None
                if claimed.visual_asset_id:
                    async with self._session_factory() as ro_sess:
                        visual_row = (
                            await ro_sess.execute(
                                select(WritingVisualAsset).where(
                                    WritingVisualAsset.id == claimed.visual_asset_id,
                                    WritingVisualAsset.user_id == claimed.user_id,
                                )
                            )
                        ).scalar_one_or_none()
                vis_extractor: VisualExtractionPort | None = None
                if self._visual_extractor_resolver is not None:
                    vis_extractor = self._visual_extractor_resolver(claimed)
                elif self._enable_deterministic_fixture_examiner:
                    vis_extractor = DeterministicVisualFixtureExtractor(
                        enable_deterministic_fixture_examiner=True
                    )

                lease_nonce = lease_nonce_from_token(claimed.lease_token)
                vis_usage_key = (
                    f"job:{claimed.job_id}:att:{claimed.attempt_count}:lease:{lease_nonce}:vis:1"
                    if lease_nonce
                    else f"job:{claimed.job_id}:att:{claimed.attempt_count}:vis:1"
                )
                resolved_vis = await resolve_writing_visual_grounding(
                    module=claimed.module,
                    task=claimed.task,
                    task_prompt=claimed.prompt,
                    stimulus_source=claimed.stimulus_source,
                    approved_stimulus_id=claimed.approved_stimulus_id,
                    visual_asset_row=visual_row,
                    private_storage_dir=self._private_storage_dir,
                    structured_visual_context=claimed.structured_visual_context_json,
                    consent_cloud_image=claimed.consent_cloud_image,
                    extractor=vis_extractor,
                    user_id=claimed.user_id,
                    job_id=claimed.job_id,
                    usage_event_key=vis_usage_key,
                    prompt_snapshot_json=claimed.prompt_snapshot_json,
                    chart_tesseract_path=self._chart_tesseract_path,
                    chart_tessdata_dir=self._chart_tessdata_dir,
                )
                if resolved_vis.is_applicable and resolved_vis.summary is not None:
                    visual_record = resolved_vis.summary.model_dump(mode="json")
                    if resolved_vis.source_evidence is not None:
                        visual_source_evidence_json_out = json.dumps(
                            resolved_vis.source_evidence, ensure_ascii=False, sort_keys=True,
                        )
                    visual_grounding_json_out = json.dumps(visual_record, ensure_ascii=False, sort_keys=True)
                    if resolved_vis.stimulus_source == "private_upload":
                        grounding_fingerprint = visual_source_evidence_json_out or visual_grounding_json_out
                if claimed.module == "academic":
                    academic_visual_grounded = bool(
                        resolved_vis.grounding_status == "grounded"
                        and resolved_vis.verified_facts_count > 0
                    )
                if resolved_vis.model_run is not None:
                    model_runs_out.append(resolved_vis.model_run.model_dump(mode="json"))
                effective_prompt = build_grounded_writing_prompt(
                    claimed.prompt,
                    module=claimed.module,
                    task=claimed.task,
                    gt_letter_context=claimed.gt_letter_context_json,
                    resolved_visual=resolved_vis,
                )

            raw_primary = _invoke_resolver(
                self._examiner_resolver,
                claimed.provider_id,
                claimed.consent_cloud_text,
                mode=claimed.mode,
                task=claimed.task,
                api_version=api_ver,
            )
            if claimed.task == "task1" and not is_v2_writing and _is_cloud_examiner(raw_primary):
                raise ProviderPolicyError(
                    getattr(raw_primary, "provider_id", "cloud"),
                    "provider_not_allowed",
                    "Writing Task 1 local vertical executes strictly on local deterministic fixture examiner (0 cloud calls).",
                )
            raw_secondary = (
                _invoke_resolver(
                    self._secondary_resolver,
                    claimed.provider_id,
                    claimed.consent_cloud_text,
                    mode=claimed.mode,
                    task=claimed.task,
                    api_version=api_ver,
                )
                if (self._secondary_resolver is not None and (claimed.task != "task1" or is_v2_writing))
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
                    task=claimed.task,
                    api_version=api_ver,
                )
                if (
                    self._tie_breaker_resolver is not None
                    and raw_secondary is not None
                    and (claimed.task != "task1" or is_v2_writing)
                )
                else None
            )

            primary = self._wrap_examiner(
                raw_primary, claimed=claimed, ctx=meter_ctx, ts=ts, grounding_fingerprint=grounding_fingerprint,
            )
            assert primary is not None
            secondary = self._wrap_examiner(
                raw_secondary, claimed=claimed, ctx=meter_ctx, ts=ts, grounding_fingerprint=grounding_fingerprint,
            )
            tie_breaker = self._wrap_examiner(
                raw_tie_breaker, claimed=claimed, ctx=meter_ctx, ts=ts, grounding_fingerprint=grounding_fingerprint,
            )

            if claimed.task == "task1":
                scoring_coro = execute_blind_writing_scoring(
                    task="task1",
                    prompt=effective_prompt,
                    answer=claimed.answer,
                    mode=claimed.mode,
                    locale=claimed.locale,
                    consent_cloud_text=claimed.consent_cloud_text if is_v2_writing else False,
                    primary_examiner=primary,
                    secondary_examiner=secondary if is_v2_writing else None,
                    tie_breaker_examiner=tie_breaker if is_v2_writing else None,
                    retriever=None,
                    calibration_version=self._calibration_version if is_v2_writing else None,
                    max_repairs=1,
                    academic_visual_grounded=academic_visual_grounded,
                )
            else:
                scoring_coro = execute_blind_task2_scoring(
                    prompt=effective_prompt,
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
                )

            result = await asyncio.wait_for(
                scoring_coro,
                timeout=self._call_timeout_seconds,
            )
            if is_v2_writing:
                model_runs_out.append(
                    {
                        "role": "primary",
                        "provider_id": str(getattr(raw_primary, "provider_id", "unknown")),
                        "model_version": result.version_model or str(getattr(raw_primary, "model_id", "unknown")),
                    }
                )
                if raw_secondary is not None:
                    model_runs_out.append(
                        {
                            "role": "secondary",
                            "provider_id": str(getattr(raw_secondary, "provider_id", "unknown")),
                            "model_version": str(
                                getattr(raw_secondary, "model", None)
                                or getattr(raw_secondary, "model_id", "unknown")
                            ),
                        }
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
                now=now if now is not None else utc_now(),
            )
        except ProviderRateLimitError as exc:
            # BE-009 & BE-12-007: Enforce max_attempts budget, honor full Retry-After, and sample post-I/O finish timestamp!
            finish_ts = now if now is not None else utc_now()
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
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="provider_rate_limited",
                retry_after_seconds=None,
                now=finish_ts,
            )
        except ProviderTransientError as exc:
            # BE-006 & BE-009: Zero blind retries if ambiguity occurred AFTER outbound cloud dispatch started!
            finish_ts = now if now is not None else utc_now()
            if meter_ctx.post_dispatch_ambiguity:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code=exc.reason_code,
                    retry_after_seconds=None,
                    now=finish_ts,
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
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=finish_ts,
            )
        except TimeoutError:
            # BE-006 & BE-009: Zero blind retries when timeout occurred AFTER outbound cloud dispatch started!
            finish_ts = now if now is not None else utc_now()
            if meter_ctx.post_dispatch_ambiguity or claimed.attempt_count >= claimed.max_attempts:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code="worker_timeout",
                    retry_after_seconds=None,
                    now=finish_ts,
                )
            delay = _compute_jittered_backoff(10, claimed.attempt_count)
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code="worker_timeout",
                retry_after_seconds=delay,
                now=finish_ts,
            )
        except QuotaConcurrencyError as exc:
            finish_ts = now if now is not None else utc_now()
            if not meter_ctx.post_dispatch_ambiguity and claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(5, claimed.attempt_count)
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.code,
                    retry_after_seconds=delay,
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                now=finish_ts,
            )
        except (QuotaExhaustedError, QuotaError) as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                now=now if now is not None else utc_now(),
            )
        except ProviderPolicyError as exc:
            finish_ts = now if now is not None else utc_now()
            if exc.reason_code in CONFIG_HOLD_REASONS:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.reason_code,
                    retry_after_seconds=300,
                    schedule_wakeup=False,
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                now=finish_ts,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="internal_scoring_error",
                retry_after_seconds=None,
                now=now if now is not None else utc_now(),
            )

        # BE-005, BE-010, & BE-12-007: Isolate DB persistence errors per job & stamp fresh post-I/O completion time!
        finish_ts = now if now is not None else utc_now()
        try:
            return await self._materialize_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                assessment_id=claimed.assessment_id,
                result=result,
                visual_grounding_json=visual_grounding_json_out,
                visual_source_evidence_json=visual_source_evidence_json_out,
                model_runs_json=json.dumps(model_runs_out, ensure_ascii=False) if model_runs_out else None,
                now=finish_ts,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="persistence_invariant_error",
                retry_after_seconds=None,
                now=finish_ts,
            )

    async def _process_v2_speaking_job(
        self,
        *,
        claimed: ClaimedJobPayload,
        ts: datetime,
        now: datetime | None,
    ) -> WorkerStepOutcome:
        """Execute `sw-api-v2` Speaking (`part1..3` & `speaking_full`) via `MandatorySpeechPolicyQuotaGateway`."""
        meter_ctx = _JobDispatchMeterContext()
        asr_status = "pending"
        pa_status = "pending" if claimed.byok_connection_id else "skipped_no_byok"

        try:
            single_question_binding = None
            if claimed.assessment_scope == "single_question":
                part, single_question_binding = _load_single_question_snapshot(claimed)
                raw_parts = [part.model_dump(mode="json")]
            else:
                raw_parts = json.loads(claimed.speaking_parts_json or "[]")
            if not isinstance(raw_parts, list) or not raw_parts:
                raise ValueError("Speaking submission contains zero parts.")

            # 1. Load owned SpeakingAudioArtifact rows & verify private disk bytes
            part_rows: list[tuple[dict[str, Any], SpeakingAudioArtifact, bytes]] = []
            async with self._session_factory() as ro_sess:
                for p_obj in raw_parts:
                    art_id = str(p_obj.get("audio_artifact_id", ""))
                    art_row = (
                        await ro_sess.execute(
                            select(SpeakingAudioArtifact).where(
                                SpeakingAudioArtifact.id == art_id,
                                SpeakingAudioArtifact.user_id == claimed.user_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if art_row is None or self._private_storage_dir is None:
                        return await self._transition_non_success(
                            job_id=claimed.job_id,
                            lease_token=claimed.lease_token,
                            new_state="failed",
                            reason_code="missing_audio_artifact",
                            retry_after_seconds=None,
                            asr_status="failed",
                            pa_status=pa_status,
                            now=now if now is not None else utc_now(),
                        )
                    if single_question_binding is not None:
                        mismatch = StorageGuardError(
                            "audio_question_mismatch", "Audio artifact does not match the accepted question snapshot."
                        )
                        try:
                            artifact_binding = SingleQuestionAudioBinding.model_validate_json(
                                art_row.single_question_binding_json or ""
                            )
                        except ValidationError as exc:
                            raise mismatch from exc
                        if (
                            artifact_binding != single_question_binding
                            or art_row.part != p_obj["part"]
                            or art_row.sha256 != p_obj["audio_artifact_sha256"]
                        ):
                            raise mismatch
                    try:
                        audio_root = (
                            self._private_storage_dir / "audio"
                            if (self._private_storage_dir / "audio").is_dir()
                            else self._private_storage_dir
                        )
                        audio_bytes = read_private_audio_bytes(
                            audio_root,
                            object_key=art_row.object_key,
                            expected_sha256=art_row.sha256,
                        )
                    except StorageGuardError:
                        return await self._transition_non_success(
                            job_id=claimed.job_id,
                            lease_token=claimed.lease_token,
                            new_state="failed",
                            reason_code="audio_artifact_corrupt_or_missing",
                            retry_after_seconds=None,
                            asr_status="failed",
                            pa_status=pa_status,
                            now=now if now is not None else utc_now(),
                        )
                    part_rows.append((p_obj, art_row, audio_bytes))

            # 1.5 Preflight downstream text-examiner policy, consent, credentials, and quota BEFORE spending ASR (`C20-SPEECH-03`).
            if claimed.mode == "mock":
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code="mock_speaking_unvalidated",
                    retry_after_seconds=300,
                    schedule_wakeup=False,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=now if now is not None else utc_now(),
                )

            raw_primary = _invoke_resolver(
                self._examiner_resolver,
                claimed.provider_id,
                claimed.consent_cloud_text,
                mode=claimed.mode,
                task=claimed.task,
                api_version="v2",
            )
            primary = self._wrap_examiner(raw_primary, claimed=claimed, ctx=meter_ctx, ts=ts)
            assert primary is not None
            if _is_cloud_examiner(raw_primary):
                primary._preflight_local_adapter_checks(consent_cloud_text=claimed.consent_cloud_text)
                text_resource_key = getattr(raw_primary, "stable_resource_key", None) or f"provider:{primary.provider_id}"
                text_period_bucket = self._quota_period_bucket_fn(ts)
                async with self._session_factory() as ro_sess:
                    text_ledger = (
                        await ro_sess.execute(
                            select(QuotaLedger).where(
                                QuotaLedger.stable_resource_key == text_resource_key,
                                QuotaLedger.modality_meter == "writing_text",
                                QuotaLedger.period_bucket == text_period_bucket,
                                QuotaLedger.user_id == claimed.user_id,
                            )
                        )
                    ).scalar_one_or_none()
                if text_ledger is not None:
                    if (
                        text_ledger.app_observed_usage
                        + text_ledger.reserved_usage
                        + text_ledger.unknown_reconcile_usage
                        + 1
                        > text_ledger.budget_limit
                    ):
                        raise QuotaExhaustedError(
                            f"Downstream text quota budget exhausted for {text_resource_key} ({text_period_bucket}) before ASR."
                        )
                    if text_ledger.active_in_flight >= text_ledger.max_concurrent:
                        raise QuotaConcurrencyError(
                            f"Downstream text concurrency limit reached for {text_resource_key} ({text_period_bucket}) before ASR."
                        )
                elif self._quota_budget_limit < 1:
                    raise QuotaExhaustedError(
                        f"Downstream text quota budget is zero ({self._quota_budget_limit}) for {text_resource_key} before ASR."
                    )

            # 2. Resolve ASR adapter & MandatorySpeechPolicyQuotaGateway
            speech_gw = MandatorySpeechPolicyQuotaGateway(
                quota_manager=self._quota_manager,
                job_id=claimed.job_id,
                user_id=claimed.user_id,
                attempt_count=claimed.attempt_count,
                lease_token=claimed.lease_token,
                verify_lease_fn=lambda: self._is_lease_still_owned(claimed.job_id, claimed.lease_token),
                period_bucket=self._quota_period_bucket_fn(ts),
                session_factory=self._session_factory,
                min_billed_seconds=self._min_billed_stt_seconds,
                pre_dispatch_hook=self._pre_dispatch_hook,
            )

            if self._asr_adapter_resolver is not None:
                asr_adapter = self._asr_adapter_resolver(claimed)
            elif self._enable_deterministic_fixture_examiner:
                asr_adapter = FakeWhisperAsrAdapter()
            else:
                asr_status = "deferred"
                raise ProviderMissingCredentialsError("groq_whisper")

            transcripts_by_part: list[tuple[dict[str, Any], SpeakingAudioArtifact, bytes, TranscriptResult]] = []
            try:
                for p_obj, art_row, audio_bytes in part_rows:
                    p_name = str(p_obj["part"])
                    tr = await speech_gw.transcribe_metered(
                        asr_adapter,
                        audio_bytes,
                        content_type=art_row.media_type,
                        consent_cloud_audio=claimed.consent_cloud_audio,
                        part=p_name,  # type: ignore[arg-type]
                    )
                    transcripts_by_part.append((p_obj, art_row, audio_bytes, tr))
                asr_status = "succeeded"
            finally:
                if speech_gw.post_dispatch_ambiguity:
                    meter_ctx.post_dispatch_ambiguity = True

            # 3. Execute optional unscripted Pronunciation Assessment (`P`) when BYOK + short-audio gates are satisfied
            pa_by_part: dict[str, PronunciationAssessmentPayload] = {}
            pa_skipped_reason: str | None = None
            pa_region: str | None = None

            if not claimed.byok_connection_id:
                pa_status = "skipped_no_byok"
                pa_skipped_reason = "skipped_no_byok"
            elif any(not art_row.pa_short_audio_eligible for _, art_row, _, _ in transcripts_by_part):
                inelig = next(
                    (art_row.pa_ineligible_reason for _, art_row, _, _ in transcripts_by_part if not art_row.pa_short_audio_eligible),
                    "duration_exceeds_30s_short_rest_limit",
                )
                pa_status = "withheld"
                pa_skipped_reason = inelig or "pa_short_audio_ineligible"
            elif self._pa_adapter_resolver is not None:
                pa_adapter = self._pa_adapter_resolver(claimed)
                if pa_adapter is None:
                    pa_status = "withheld"
                    pa_skipped_reason = "pa_adapter_unavailable"
                else:
                    try:
                        for p_obj, art_row, audio_bytes, _tr in transcripts_by_part:
                            p_name = str(p_obj["part"])
                            pa_res = await speech_gw.assess_pronunciation_metered(
                                pa_adapter,
                                audio_bytes,
                                content_type=art_row.media_type,
                                consent_cloud_audio=claimed.consent_cloud_audio,
                                byok_connection_id=claimed.byok_connection_id,
                                part=p_name,  # type: ignore[arg-type]
                            )
                            pa_by_part[p_name] = pa_res
                            pa_region = pa_res.region
                        pa_status = "succeeded"
                    except ProviderPolicyError as pa_pol_exc:
                        if speech_gw.post_dispatch_ambiguity:
                            meter_ctx.post_dispatch_ambiguity = True
                        if pa_pol_exc.reason_code in {
                            "blocked_unverified_f0_tier",
                            "audio_consent_required",
                            "byok_reconnect_required",
                        }:
                            pa_by_part.clear()
                            pa_status = "withheld"
                            pa_skipped_reason = pa_pol_exc.reason_code
                        else:
                            pa_status = "failed"
                            raise
                    finally:
                        if speech_gw.post_dispatch_ambiguity:
                            meter_ctx.post_dispatch_ambiguity = True
            elif self._enable_deterministic_fixture_examiner:
                async with self._session_factory() as ro_sess:
                    byok_row = (
                        await ro_sess.execute(
                            select(ByokConnection).where(
                                ByokConnection.id == claimed.byok_connection_id,
                                ByokConnection.user_id == claimed.user_id,
                            )
                        )
                    ).scalar_one_or_none()
                if byok_row is None or byok_row.status != "active":
                    pa_status = "withheld"
                    pa_skipped_reason = "byok_disconnected"
                elif not claimed.consent_cloud_audio:
                    pa_status = "withheld"
                    pa_skipped_reason = "audio_consent_required"
                elif not byok_row.f0_tier_verified:
                    pa_status = "withheld"
                    pa_skipped_reason = "blocked_unverified_f0_tier"
                else:
                    fake_pa = FakeAzurePronunciationAdapter()
                    for p_obj, art_row, audio_bytes, _tr in transcripts_by_part:
                        p_name = str(p_obj["part"])
                        pa_res = await fake_pa.assess_short_audio(
                            audio_bytes,
                            content_type=art_row.media_type,
                            consent_cloud_audio=True,
                        )
                        pa_by_part[p_name] = pa_res
                        pa_region = byok_row.region
                    pa_status = "succeeded"
            else:
                pa_status = "withheld"
                pa_skipped_reason = "pa_adapter_unavailable"

            # 4. Score Speaking rubric on VERBATIM ASR transcript (`raw_text`, never cleaned/normalized text!)
            effective_scope = (
                claimed.assessment_scope
                if claimed.assessment_scope in {"single_question", "single_part", "full_speaking"}
                else ("full_speaking" if claimed.task == "speaking_full" else "single_part")
            )
            pa_executed = (pa_status == "succeeded") and (len(pa_by_part) == len(transcripts_by_part))
            verbatim_lines = [
                f"[{p_obj['part']}] {tr.raw_text}" for p_obj, _art, _ab, tr in transcripts_by_part
            ]
            verbatim_joined = "\n".join(verbatim_lines)
            pa_context_header = (
                f"[acoustic_pa_evidence_stored_separately={'true' if pa_executed else 'false'}] "
                "(Evaluate FC/LR/GRA from verbatim transcript only; Pronunciation (P) requires a validated "
                "acoustic rubric and is withheld as null; never map 0-100 linearly to IELTS 1.0-9.0.)\n"
            )
            structured_prompt_blocks: list[str] = [f"[assessment_scope={effective_scope}]"]
            for p_obj in raw_parts:
                p_label = str(p_obj.get("part") or claimed.task)
                p_lines = [f"[{p_label}]"]
                if p_obj.get("question_item_id"):
                    p_lines.append(f"Question Item ID: {p_obj['question_item_id']}")
                if p_obj.get("prompt"):
                    p_lines.append(f"Prompt: {p_obj['prompt']}")
                if effective_scope == "single_question":
                    structured_prompt_blocks.append("\n".join(p_lines))
                    continue
                if p_obj.get("topic_context"):
                    p_lines.append(f"Topic Context: {p_obj['topic_context']}")
                if p_obj.get("cue_card_topic"):
                    p_lines.append(f"Cue Card Topic: {p_obj['cue_card_topic']}")
                cue_bullets = p_obj.get("cue_card_bullets")
                if isinstance(cue_bullets, list) and cue_bullets:
                    p_lines.append("Cue Card Bullets:\n" + "\n".join(f"- {b}" for b in cue_bullets))
                if p_obj.get("preparation_seconds") is not None:
                    p_lines.append(f"Preparation Seconds (metadata only): {p_obj['preparation_seconds']}")
                q_items = p_obj.get("questions")
                if isinstance(q_items, list) and q_items:
                    q_lines = [
                        f"  {q.get('position')}. ({q.get('question_item_id')}) {q.get('text')}"
                        for q in q_items
                        if isinstance(q, dict)
                    ]
                    if q_lines:
                        p_lines.append("Ordered Questions:\n" + "\n".join(q_lines))
                structured_prompt_blocks.append("\n".join(p_lines))
            transient_speaking_prompt = "\n\n".join(structured_prompt_blocks)
            raw_eval: RawExaminerEvaluation | None = None
            downstream_text_failure_reason: str | None = None
            try:
                raw_eval = await asyncio.wait_for(
                    primary.evaluate(
                        BlindScoringInput(
                            task=claimed.task,
                            mode=claimed.mode,
                            prompt=pa_context_header + transient_speaking_prompt,
                            answer=verbatim_joined,
                            locale=claimed.locale,
                        ),
                        consent_cloud_text=claimed.consent_cloud_text,
                    ),
                    timeout=self._call_timeout_seconds,
                )
            except (ProviderTransientError, ProviderRateLimitError, TimeoutError) as text_exc:
                # C20-SPEECH-03: ASR already succeeded and consumed audio quota; preserve verbatim
                # transcript + verified audio evidence as an honest `incomplete` partial result
                # instead of throwing away ASR output or triggering blind ASR re-billing retries.
                downstream_text_failure_reason = getattr(text_exc, "reason_code", None) or (
                    "worker_timeout" if isinstance(text_exc, TimeoutError) else "provider_rate_limited"
                )

            # 5. Build part inputs, asset-bound AudioEvidence, and run evaluate_speaking_v2_assessment
            cand_crit_map: dict[str, Decimal | float | int | str | None] = {}
            rat_by_code: dict[str, tuple[str, str | None]] = {}
            if raw_eval is not None:
                for c_item in raw_eval.criteria:
                    cand_crit_map[c_item.code] = c_item.band
                    rat_by_code[c_item.code] = (c_item.rationale, c_item.rationale_vi)
            else:
                for code in SPEAKING_CRITERIA_ORDER:
                    cand_crit_map[code] = None

            v2_parts: list[SpeakingV2PartInput] = []
            part_durations: dict[tuple[str, str], int] = {}
            cand_audio_ev: list[CandidateAudioEvidence] = []
            seg_dtos: list[dict[str, Any]] = []
            word_dtos: list[dict[str, Any]] = []
            total_decoded_ms = 0
            total_admission_sec = 0
            total_reported_sec = 0
            has_reported_sec = False
            total_billed_sec = 0
            asr_model_ver = transcripts_by_part[0][3].model_id

            for idx, (p_obj, art_row, _ab, tr) in enumerate(transcripts_by_part):
                p_name = str(p_obj["part"])
                dur_ms = int(art_row.duration_ms or tr.decoded_duration_ms or tr.duration_ms)
                part_durations[(art_row.id, p_name)] = dur_ms

                # C20-SPEECH-02: Preserve only actual in-bounds provider intervals against decoded audio (never clamp/fabricate).
                valid_segs = tuple(
                    seg
                    for seg in tr.segments
                    if seg.part == p_name
                    and not isinstance(seg.start_ms, bool)
                    and not isinstance(seg.end_ms, bool)
                    and 0 <= seg.start_ms < seg.end_ms <= dur_ms
                )
                valid_words = tuple(
                    w
                    for w in tr.words
                    if not isinstance(w.start_ms, bool)
                    and not isinstance(w.end_ms, bool)
                    and 0 <= w.start_ms < w.end_ms <= dur_ms
                )

                v2_parts.append(
                    SpeakingV2PartInput(
                        part=p_name,  # type: ignore[arg-type]
                        audio_artifact_id=art_row.id,
                        audio_duration_ms=dur_ms,
                        prompt=str(p_obj["prompt"]),
                        segments=valid_segs,
                        pronunciation_assessment=pa_by_part.get(p_name),
                        raw_text=tr.raw_text,
                    )
                )
                total_decoded_ms += dur_ms
                dec_sec = max(1, (dur_ms + 999) // 1000)
                is_cloud_asr = bool(getattr(asr_adapter, "is_cloud", False))
                part_floor = self._min_billed_stt_seconds if is_cloud_asr else 1
                total_admission_sec += max(part_floor, dec_sec)
                if tr.provider_reported_audio_seconds is not None:
                    has_reported_sec = True
                    total_reported_sec += tr.provider_reported_audio_seconds
                total_billed_sec += (
                    tr.estimated_billed_units
                    or tr.billed_audio_seconds
                    or max(part_floor, dec_sec)
                )

                for s_i, seg in enumerate(valid_segs):
                    seg_dtos.append(
                        {
                            "id": f"seg-{p_name}-{s_i + 1}",
                            "part": p_name,
                            "audio_artifact_id": art_row.id,
                            "verbatim_text": seg.text,
                            "start_ms": seg.start_ms,
                            "end_ms": seg.end_ms,
                        }
                    )
                for w in valid_words:
                    word_dtos.append(
                        {
                            "word": w.word,
                            "part": p_name,
                            "start_ms": w.start_ms,
                            "end_ms": w.end_ms,
                        }
                    )

                # Anchor FC/LR/GRA AudioEvidence ONLY when actual valid provider segment timecodes exist (`C20-SPEECH-02`).
                if valid_segs:
                    first_seg = valid_segs[0]
                    ev_start = first_seg.start_ms
                    ev_end = first_seg.end_ms
                    ev_quote = first_seg.text
                    crit_for_part = ("FC", "LR", "GRA")[idx % 3]
                    cand_audio_ev.append(
                        CandidateAudioEvidence(
                            id=f"ev-asr-{p_name}-{idx + 1}",
                            criterion=crit_for_part,
                            start_ms=ev_start,
                            end_ms=ev_end,
                            quote=ev_quote,
                            comment=f"Verbatim ASR turn evidence ({p_name}).",
                            part=p_name,
                            audio_artifact_id=art_row.id,
                            evidence_source="asr_transcript",
                            source_model_version=tr.model_id,
                        )
                    )
                    if idx == 0 and len(transcripts_by_part) == 1:
                        for extra_c in ("LR", "GRA"):
                            cand_audio_ev.append(
                                CandidateAudioEvidence(
                                    id=f"ev-asr-{p_name}-{extra_c.lower()}",
                                    criterion=extra_c,
                                    start_ms=ev_start,
                                    end_ms=ev_end,
                                    quote=ev_quote,
                                    comment=f"Verbatim ASR {extra_c} evidence ({p_name}).",
                                    part=p_name,
                                    audio_artifact_id=art_row.id,
                                    evidence_source="asr_transcript",
                                    source_model_version=tr.model_id,
                                )
                            )

                if pa_executed and p_name in pa_by_part:
                    pa_item = pa_by_part[p_name]
                    valid_pa_word = next(
                        (w for w in pa_item.words if 0 <= w.start_ms < w.end_ms <= dur_ms),
                        None,
                    )
                    if valid_pa_word is not None:
                        cand_audio_ev.append(
                            CandidateAudioEvidence(
                                id=f"ev-pa-{p_name}",
                                criterion="P",
                                start_ms=valid_pa_word.start_ms,
                                end_ms=valid_pa_word.end_ms,
                                quote=pa_item.recognized_text,
                                comment=f"Unscripted acoustic word evidence ({valid_pa_word.word}, error={valid_pa_word.error_type}).",
                                part=p_name,
                                audio_artifact_id=art_row.id,
                                evidence_source="azure_pa_unscripted",
                                source_model_version=f"{pa_item.provider_id}:unscripted_short_rest_v1",
                            )
                        )

            spk_eval = evaluate_speaking_v2_assessment(
                task=claimed.task,  # type: ignore[arg-type]
                mode=claimed.mode,  # type: ignore[arg-type]
                parts=v2_parts,
                candidate_criteria=cand_crit_map,
                candidate_audio_evidence=cand_audio_ev,
                part_artifact_durations_ms=part_durations,
                pronunciation_assessments=pa_by_part if pa_executed else None,
                pa_skipped_reason=None if pa_executed else (pa_skipped_reason or "pronunciation_requires_audio_assessment"),
                speaking_calibration_validated=False,
                acoustic_p_rubric_verified=False,
                assessment_scope=effective_scope,  # type: ignore[arg-type]
            )
            if spk_eval.defer_job:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=spk_eval.reason_code or "mock_speaking_unvalidated",
                    retry_after_seconds=300,
                    schedule_wakeup=False,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=now if now is not None else utc_now(),
                )

            validated_criteria: list[ValidatedCriterionResult] = []
            for code in SPEAKING_CRITERIA_ORDER:
                band_val = spk_eval.criteria_bands.get(code)
                orig_rat, orig_vi = rat_by_code.get(
                    code,
                    (f"{code} evaluated against Speaking clean-room rubric.", None),
                )
                if code == "P" and band_val is None:
                    p_reason = spk_eval.reason_code or pa_skipped_reason or "acoustic PA not executed"
                    rat_en = (
                        f"Pronunciation (P) withheld as null ({p_reason}); "
                        "P is never guessed from ASR transcript text or assigned 0."
                    )
                    rat_vi = (
                        f"Giữ tiêu chí Phát âm (P) là null ({p_reason}); "
                        "tuyệt đối không đoán từ văn bản ASR hoặc gán 0."
                        if claimed.locale == "vi"
                        else None
                    )
                elif downstream_text_failure_reason is not None and band_val is None:
                    rat_en = (
                        f"{code} withheld as null because downstream text scoring was unavailable "
                        f"({downstream_text_failure_reason}); verbatim ASR transcript was preserved."
                    )
                    rat_vi = (
                        f"Giữ tiêu chí {code} là null do chấm điểm văn bản phía sau không khả dụng "
                        f"({downstream_text_failure_reason}); bản chép lời ASR nguyên văn đã được bảo toàn."
                        if claimed.locale == "vi"
                        else None
                    )
                else:
                    rat_en = orig_rat
                    rat_vi = orig_vi
                validated_criteria.append(
                    ValidatedCriterionResult(
                        code=code,
                        band=band_val,
                        rationale=rat_en,
                        rationale_vi=rat_vi,
                    )
                )

            if pa_executed:
                all_pa = list(pa_by_part.values())
                words_cnt = sum(len(x.words) for x in all_pa)
                avg_acc = round(sum(x.accuracy_score for x in all_pa) / len(all_pa), 2)
                avg_flu = round(sum(x.fluency_score for x in all_pa) / len(all_pa), 2)
                pa_summary_obj = {
                    "executed": True,
                    "mode": "unscripted_short_rest",
                    "region": pa_region,
                    "assessed_words_count": words_cnt,
                    "accuracy_score_0_100": avg_acc,
                    "fluency_score_0_100": avg_flu,
                    "note": "Unscripted acoustic word/phoneme evidence collected (never mapped linearly to IELTS 1.0-9.0).",
                }
            else:
                pa_summary_obj = {
                    "executed": False,
                    "mode": "not_executed",
                    "region": None,
                    "assessed_words_count": 0,
                    "accuracy_score_0_100": None,
                    "fluency_score_0_100": None,
                    "note": f"Acoustic PA not executed ({pa_skipped_reason or 'no_pa'}); Pronunciation (P) withheld as null.",
                }

            raw_text_out = (
                " ".join(s.verbatim_text for s in spk_eval.transcript_pair.raw_transcript)
                if spk_eval.transcript_pair.raw_transcript
                else " ".join(tr.raw_text.strip() for _, _, _, tr in transcripts_by_part if tr.raw_text.strip())
            )
            transcript_bundle = {
                "raw_text": raw_text_out,
                "normalized_text": spk_eval.transcript_pair.normalized_transcript,
                "segments": seg_dtos,
                "words": word_dtos,
                "asr_model_version": asr_model_ver,
                "decoded_duration_ms": max(1, total_decoded_ms),
                "admission_estimated_seconds": max(1, total_admission_sec),
                "provider_reported_seconds": max(1, total_reported_sec) if has_reported_sec else None,
                "billed_seconds": max(1, total_billed_sec),
                "pa_summary": pa_summary_obj,
            }

            model_runs_spk: list[dict[str, str]] = [
                {
                    "role": "asr",
                    "provider_id": str(getattr(asr_adapter, "provider_id", "asr")),
                    "model_version": asr_model_ver,
                }
            ]
            if pa_executed:
                pa_p0 = next(iter(pa_by_part.values()))
                model_runs_spk.append(
                    {
                        "role": "pronunciation_assessment",
                        "provider_id": pa_p0.provider_id,
                        "model_version": f"{pa_p0.provider_id}:unscripted_short_rest_v1",
                    }
                )
            if raw_eval is not None:
                model_runs_spk.append(
                    {
                        "role": "primary",
                        "provider_id": str(getattr(raw_primary, "provider_id", "examiner")),
                        "model_version": raw_eval.model_id,
                    }
                )
                combined_model_ver = f"asr={asr_model_ver};examiner_a={raw_eval.model_id}"
            else:
                combined_model_ver = f"asr={asr_model_ver};examiner_a=unavailable"
            if pa_executed:
                combined_model_ver += ";pa=unscripted_short_rest_v1"

            audio_ev_rows = [
                {
                    "id": v_ev.id,
                    "criterion": v_ev.criterion,
                    "audio_artifact_id": v_ev.audio_artifact_id,
                    "part": v_ev.part,
                    "start_ms": v_ev.start_ms,
                    "end_ms": v_ev.end_ms,
                    "transcript_quote": v_ev.quote,
                    "evidence_source": v_ev.evidence_source,
                    "source_model_version": v_ev.source_model_version,
                    "comment": v_ev.comment,
                }
                for v_ev in spk_eval.verified_audio_evidence
            ]

            limitations_out = list(spk_eval.limitations)
            if bool(getattr(asr_adapter, "is_cloud", False)) and any(
                tr.billing_basis != "authoritative_provider_usage" for _, _, _, tr in transcripts_by_part
            ):
                limitations_out.append(
                    LimitationNotice(
                        code="speech_billing_estimate_unverified_by_provider",
                        message=(
                            "Speech transcription billed seconds reflect a conservative local estimate derived from "
                            "decoded audio duration and provider minimum billing floor (not an authoritative provider "
                            "billing usage field); provider_reported_seconds is preserved separately when returned."
                        ),
                        message_vi=(
                            "Số giây tính cước nhận dạng giọng nói là ước tính bảo thủ cục bộ dựa trên thời lượng "
                            "âm thanh đã giải mã và mức sàn tối thiểu của nhà cung cấp (không phải số liệu tính cước "
                            "chính thức từ nhà cung cấp); provider_reported_seconds được lưu tách biệt nếu có."
                        ),
                    )
                )
            if downstream_text_failure_reason is not None:
                limitations_out.append(
                    LimitationNotice(
                        code="downstream_text_scoring_unavailable_transcript_preserved",
                        message=(
                            f"Downstream text scoring failed after ASR completed ({downstream_text_failure_reason}); "
                            "the verbatim ASR transcript and verified audio evidence were preserved with all bands "
                            "withheld as null (no blind ASR re-billing retry was triggered)."
                        ),
                        message_vi=(
                            f"Chấm điểm văn bản phía sau gặp lỗi sau khi ASR đã hoàn tất ({downstream_text_failure_reason}); "
                            "bản chép lời ASR nguyên văn và bằng chứng âm thanh đã xác minh được bảo toàn với toàn bộ "
                            "band giữ là null (không thử lại ASR gây tính cước lặp)."
                        ),
                    )
                )

            mat_res = MaterializedAssessmentResult(
                quality=spk_eval.quality or "incomplete",
                overall_estimate=(
                    None
                    if (downstream_text_failure_reason is not None or effective_scope == "single_question")
                    else spk_eval.overall_estimate
                ),
                criteria=validated_criteria,
                evidence=[],
                limitations=limitations_out,
                version_rubric=RUBRIC_VERSION,
                version_protocol=PROTOCOL_VERSION,
                version_model=combined_model_ver,
                version_calibration=None,
            )

        except (_StaleLeaseAbortedError, SpeechGatewayLeaseExpiredError):
            return WorkerStepOutcome(
                processed=False,
                job_id=claimed.job_id,
                final_state="stale_fenced",
                reason_code="lease_lost",
            )
        except ProviderMissingCredentialsError as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code=exc.reason_code,
                retry_after_seconds=60,
                schedule_wakeup=False,
                asr_status=asr_status,
                pa_status=pa_status,
                now=now if now is not None else utc_now(),
            )
        except ProviderRateLimitError as exc:
            finish_ts = now if now is not None else utc_now()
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
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="provider_rate_limited",
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except ProviderTransientError as exc:
            finish_ts = now if now is not None else utc_now()
            if meter_ctx.post_dispatch_ambiguity or claimed.attempt_count >= claimed.max_attempts:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code=exc.reason_code,
                    retry_after_seconds=None,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=finish_ts,
                )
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
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except TimeoutError:
            finish_ts = now if now is not None else utc_now()
            if meter_ctx.post_dispatch_ambiguity or claimed.attempt_count >= claimed.max_attempts:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="failed",
                    reason_code="worker_timeout",
                    retry_after_seconds=None,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=finish_ts,
                )
            delay = _compute_jittered_backoff(10, claimed.attempt_count)
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="deferred",
                reason_code="worker_timeout",
                retry_after_seconds=delay,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except QuotaConcurrencyError as exc:
            finish_ts = now if now is not None else utc_now()
            if not meter_ctx.post_dispatch_ambiguity and claimed.attempt_count < claimed.max_attempts:
                delay = _compute_jittered_backoff(5, claimed.attempt_count)
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.code,
                    retry_after_seconds=delay,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except (QuotaExhaustedError, QuotaError) as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=now if now is not None else utc_now(),
            )
        except ProviderPolicyError as exc:
            finish_ts = now if now is not None else utc_now()
            if exc.reason_code in CONFIG_HOLD_REASONS:
                return await self._transition_non_success(
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    new_state="deferred",
                    reason_code=exc.reason_code,
                    retry_after_seconds=300,
                    schedule_wakeup=False,
                    asr_status=asr_status,
                    pa_status=pa_status,
                    now=finish_ts,
                )
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.reason_code,
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except StorageGuardError as exc:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code=exc.code,
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=now if now is not None else utc_now(),
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="internal_scoring_error",
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=now if now is not None else utc_now(),
            )

        finish_ts = now if now is not None else utc_now()
        try:
            return await self._materialize_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                assessment_id=claimed.assessment_id,
                result=mat_res,
                speaking_transcript_json=json.dumps(transcript_bundle, ensure_ascii=False),
                model_runs_json=json.dumps(model_runs_spk, ensure_ascii=False),
                audio_evidence_rows=audio_ev_rows,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
            )
        except Exception:
            return await self._transition_non_success(
                job_id=claimed.job_id,
                lease_token=claimed.lease_token,
                new_state="failed",
                reason_code="persistence_invariant_error",
                retry_after_seconds=None,
                asr_status=asr_status,
                pa_status=pa_status,
                now=finish_ts,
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
        pipeline_stage: str | None = None,
        asr_status: str | None = None,
        pa_status: str | None = None,
        now: datetime | None = None,
    ) -> WorkerStepOutcome:
        ts = now or utc_now()
        safe_retry = _clamp_retry_seconds(retry_after_seconds) if retry_after_seconds is not None else None
        next_at = (
            ts + timedelta(seconds=safe_retry)
            if new_state == "deferred" and safe_retry is not None and schedule_wakeup
            else None
        )
        eff_stage = pipeline_stage or ("terminal" if new_state in {"failed", "cancelled"} else "queued")
        upd_vals: dict[str, Any] = {
            "state": new_state,
            "pipeline_stage": eff_stage,
            "reason_code": reason_code,
            "retry_after_seconds": safe_retry,
            "next_attempt_at": next_at,
            "lease_owner": None,
            "lease_expires_at": None,
            "updated_at": ts,
        }
        if asr_status is not None and pa_status is not None:
            asr_status, pa_status = _finalize_speaking_substage_statuses(new_state, asr_status, pa_status)
        if asr_status is not None:
            upd_vals["asr_status"] = asr_status
        if pa_status is not None:
            upd_vals["pa_status"] = pa_status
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
                    .values(**upd_vals)
                )
                if fence_upd.rowcount != 1:
                    return WorkerStepOutcome(
                        processed=False,
                        job_id=job_id,
                        final_state="stale_fenced",
                        reason_code="lease_lost",
                    )

                # Defense-in-depth (`BE-12-002`, `CHAL-12-P2-B-02`): reconcile any remaining in-flight
                # `reserved` rows atomically INSIDE the lease-fenced transaction!
                await self._quota_manager.reconcile_job_reservations_in_session(
                    session,
                    job_id=job_id,
                    attempt_count=None,
                    now=ts,
                    lease_owner=lease_token,
                )

                if new_state == "deferred" and next_at is not None:
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.job_id == job_id)
                        .values(dispatched_at=None)
                    )
                else:
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.job_id == job_id, OutboxEvent.dispatched_at.is_(None))
                        .values(dispatched_at=ts)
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
        speaking_transcript_json: str | None = None,
        visual_grounding_json: str | None = None,
        visual_source_evidence_json: str | None = None,
        model_runs_json: str | None = None,
        audio_evidence_rows: list[dict[str, Any]] | None = None,
        asr_status: str = "not_applicable",
        pa_status: str = "not_applicable",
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
                        pipeline_stage="terminal",
                        asr_status=asr_status,
                        pa_status=pa_status,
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

                await session.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id == job_id, OutboxEvent.dispatched_at.is_(None))
                    .values(dispatched_at=ts)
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
                assessment.speaking_transcript_json = speaking_transcript_json
                assessment.visual_grounding_json = visual_grounding_json
                assessment.visual_source_evidence_json = visual_source_evidence_json
                assessment.model_runs_json = model_runs_json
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

                if audio_evidence_rows is not None:
                    for pos, a_ev in enumerate(audio_evidence_rows):
                        session.add(
                            AssessmentEvidence(
                                assessment_id=assessment_id,
                                position=pos,
                                evidence_key=a_ev["id"],
                                kind="audio",
                                criterion=a_ev["criterion"],
                                start_ms=a_ev["start_ms"],
                                end_ms=a_ev["end_ms"],
                                transcript_quote=a_ev.get("transcript_quote"),
                                audio_artifact_id=a_ev.get("audio_artifact_id"),
                                part=a_ev.get("part"),
                                evidence_source=a_ev.get("evidence_source"),
                                source_model_version=a_ev.get("source_model_version"),
                                comment=a_ev.get("comment"),
                            )
                        )
                else:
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
        """Atomically fence and recover orphaned `processing` jobs whose worker lease expired
        (`BE-010`, `BE-12-001`, `BE-12-004`: no blind quota refund, zero blind post-dispatch retries,
        and idempotent orphan-reservation cleanup).
        """
        ts = now or utc_now()
        await self._quota_manager.reconcile_orphaned_reservations()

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
                    async with session.begin_nested() as nested:
                        had_post_dispatch = await self._quota_manager.reconcile_job_reservations_in_session(
                            session,
                            job_id=job.id,
                            attempt_count=job.attempt_count,
                            now=ts,
                            lease_owner=expected_owner,
                        )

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
                            elif had_post_dispatch:
                                new_state = "failed"
                                new_reason = "post_dispatch_lease_expired_ambiguous"
                            elif job.attempt_count < job.max_attempts:
                                new_state = "deferred"
                                new_reason = "lease_expired_reconciled"
                                retry_sec = 10
                                next_at = ts + timedelta(seconds=10)
                            else:
                                new_state = "failed"
                                new_reason = "lease_expired_max_attempts"
                        elif had_post_dispatch:
                            new_state = "failed"
                            new_reason = "post_dispatch_lease_expired_ambiguous"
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

                        new_stage = "terminal" if new_state in {"failed", "cancelled"} else "queued"
                        new_asr_status, new_pa_status = _finalize_speaking_substage_statuses(
                            new_state,
                            job.asr_status or "not_applicable",
                            job.pa_status or "not_applicable",
                        )

                        upd = await session.execute(
                            update(AssessmentJob)
                            .where(*where_clauses)
                            .values(
                                state=new_state,
                                pipeline_stage=new_stage,
                                asr_status=new_asr_status,
                                pa_status=new_pa_status,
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
                        if upd.rowcount != 1:
                            await nested.rollback()
                            continue

                        reaped_job_ids.append(job.id)
                        if new_state == "deferred" and next_at is not None:
                            await session.execute(
                                update(OutboxEvent)
                                .where(OutboxEvent.job_id == job.id)
                                .values(dispatched_at=None)
                            )
                        else:
                            await session.execute(
                                update(OutboxEvent)
                                .where(OutboxEvent.job_id == job.id, OutboxEvent.dispatched_at.is_(None))
                                .values(dispatched_at=ts)
                            )

        await self._quota_manager.reconcile_orphaned_reservations()
        await self.reconcile_pending_privacy_deletions(now=ts)
        return len(reaped_job_ids)

    async def reconcile_pending_privacy_deletions(
        self,
        *,
        now: datetime | None = None,
    ) -> PrivacyCleanupSweepOutcome:
        """Durable, owner-scoped, idempotent recovery consumer for pending privacy erasure & media cleanup (`C20-PRIV-01`)."""
        if self._private_storage_dir is None:
            return PrivacyCleanupSweepOutcome(0, 0, 0, 0)

        ts = now or utc_now()
        storage_root = self._private_storage_dir
        checked = 0
        completed = 0
        unlinked = 0
        remaining_pending = 0

        async def _try_owner_scoped_unlink(
            session: AsyncSession,
            *,
            owner_sha: str,
            kind: str,
            storage_subdir: str,
            object_key: str,
            target_owner_sha: str | None,
        ) -> tuple[bool, str | None]:
            if target_owner_sha is not None and target_owner_sha != owner_sha:
                return False, "owner_scope_mismatch"
            if storage_subdir not in {"visual", "audio"}:
                if kind == "visual_asset":
                    storage_subdir = "visual"
                elif kind == "audio_artifact":
                    storage_subdir = "audio"
                else:
                    return False, f"invalid_storage_subdir:{storage_subdir}"
            if not object_key:
                return False, "missing_object_key"

            # Verify no active media row belonging to a DIFFERENT user owns this object_key
            if storage_subdir == "visual":
                active_owners = (
                    await session.execute(
                        select(WritingVisualAsset.user_id).where(WritingVisualAsset.object_key == object_key)
                    )
                ).scalars().all()
            else:
                active_owners = (
                    await session.execute(
                        select(SpeakingAudioArtifact.user_id).where(SpeakingAudioArtifact.object_key == object_key)
                    )
                ).scalars().all()
            for active_uid in active_owners:
                if hashlib.sha256(str(active_uid).encode("utf-8")).hexdigest() != owner_sha:
                    return False, "cross_owner_active_media_refused"

            try:
                target_path = resolve_safe_private_path(storage_root / storage_subdir, object_key)
            except (StorageGuardError, ValueError, OSError) as exc:
                return False, f"{type(exc).__name__}: {exc}"

            try:
                target_path.unlink(missing_ok=True)
                return True, None
            except OSError as exc:
                return False, f"{type(exc).__name__}: {exc}"

        handled_comp_ids: set[str] = set()

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

                del_stmt = select(PrivacyReceipt).where(
                    PrivacyReceipt.receipt_kind == "delete",
                    PrivacyReceipt.status == "pending",
                )
                if dialect == "postgresql":
                    del_stmt = del_stmt.with_for_update(skip_locked=True)
                pending_deletes = (await session.execute(del_stmt)).scalars().all()

                for rec in pending_deletes:
                    checked += 1
                    try:
                        details = json.loads(rec.details_json or "{}")
                        if not isinstance(details, dict):
                            details = {}
                    except ValueError:
                        details = {}

                    targets = details.get("pending_targets")
                    if not isinstance(targets, list):
                        targets = []

                    purged_so_far = int(details.get("purged_private_artifacts", 0) or 0)
                    still_pending = 0
                    last_err: str | None = None

                    for tgt in targets:
                        if not isinstance(tgt, dict):
                            still_pending += 1
                            last_err = "malformed_pending_target"
                            continue
                        if tgt.get("resolved") is True:
                            continue
                        comp_id = tgt.get("compensation_receipt_id")
                        if isinstance(comp_id, str) and comp_id:
                            handled_comp_ids.add(comp_id)

                        tgt_attempts = int(tgt.get("attempts", 0) or 0) + 1
                        ok, err_msg = await _try_owner_scoped_unlink(
                            session,
                            owner_sha=rec.user_id_sha256,
                            kind=str(tgt.get("kind", "")),
                            storage_subdir=str(tgt.get("storage_subdir", "")),
                            object_key=str(tgt.get("object_key", "")),
                            target_owner_sha=(
                                str(tgt.get("owner_id_sha256"))
                                if tgt.get("owner_id_sha256") is not None
                                else None
                            ),
                        )
                        tgt["attempts"] = tgt_attempts
                        if ok:
                            tgt["resolved"] = True
                            tgt["resolved_at"] = ts.isoformat()
                            tgt["last_error"] = None
                            purged_so_far += 1
                            unlinked += 1
                            if isinstance(comp_id, str) and comp_id:
                                comp_row = (
                                    await session.execute(
                                        select(PrivacyReceipt).where(
                                            PrivacyReceipt.id == comp_id,
                                            PrivacyReceipt.user_id_sha256 == rec.user_id_sha256,
                                        )
                                    )
                                ).scalar_one_or_none()
                                if comp_row is not None:
                                    try:
                                        cd = json.loads(comp_row.details_json or "{}")
                                        if not isinstance(cd, dict):
                                            cd = {}
                                    except ValueError:
                                        cd = {}
                                    cd["attempts"] = tgt_attempts
                                    cd["last_error"] = None
                                    cd["resolved_at"] = ts.isoformat()
                                    comp_row.status = "completed"
                                    comp_row.details_json = json.dumps(cd, separators=(",", ":"), sort_keys=True)
                        else:
                            tgt["resolved"] = False
                            tgt["last_error"] = err_msg or "unlink_failed"
                            still_pending += 1
                            last_err = tgt["last_error"]
                            if isinstance(comp_id, str) and comp_id:
                                comp_row = (
                                    await session.execute(
                                        select(PrivacyReceipt).where(
                                            PrivacyReceipt.id == comp_id,
                                            PrivacyReceipt.user_id_sha256 == rec.user_id_sha256,
                                        )
                                    )
                                ).scalar_one_or_none()
                                if comp_row is not None:
                                    try:
                                        cd = json.loads(comp_row.details_json or "{}")
                                        if not isinstance(cd, dict):
                                            cd = {}
                                    except ValueError:
                                        cd = {}
                                    cd["attempts"] = tgt_attempts
                                    cd["last_error"] = tgt["last_error"]
                                    comp_row.details_json = json.dumps(cd, separators=(",", ":"), sort_keys=True)

                    details["purged_private_artifacts"] = purged_so_far
                    details["pending_storage_compensations"] = still_pending
                    details["attempts"] = int(details.get("attempts", 0) or 0) + 1
                    details["pending_targets"] = targets
                    if still_pending == 0:
                        details["erasure_status"] = "erased"
                        details["last_error"] = None
                        details["completed_at"] = ts.isoformat()
                        rec.status = "completed"
                        completed += 1
                    else:
                        details["erasure_status"] = "pending_cleanup"
                        details["last_error"] = last_err
                        rec.status = "pending"
                        remaining_pending += 1
                    rec.details_json = json.dumps(details, separators=(",", ":"), sort_keys=True)

                # Sweep standalone media_delete_compensation rows not already updated above
                comp_stmt = select(PrivacyReceipt).where(
                    PrivacyReceipt.receipt_kind == "media_delete_compensation",
                    PrivacyReceipt.status == "pending_compensation_retry",
                )
                if dialect == "postgresql":
                    comp_stmt = comp_stmt.with_for_update(skip_locked=True)
                pending_comps = (await session.execute(comp_stmt)).scalars().all()
                for comp_rec in pending_comps:
                    if comp_rec.id in handled_comp_ids:
                        continue
                    checked += 1
                    try:
                        cd = json.loads(comp_rec.details_json or "{}")
                        if not isinstance(cd, dict):
                            cd = {}
                    except ValueError:
                        cd = {}
                    attempts = int(cd.get("attempts", 0) or 0) + 1
                    ok, err_msg = await _try_owner_scoped_unlink(
                        session,
                        owner_sha=comp_rec.user_id_sha256,
                        kind=str(cd.get("asset_kind", "")),
                        storage_subdir=str(cd.get("storage_subdir", "")),
                        object_key=str(cd.get("object_key", "")),
                        target_owner_sha=(
                            str(cd.get("owner_id_sha256"))
                            if cd.get("owner_id_sha256") is not None
                            else None
                        ),
                    )
                    cd["attempts"] = attempts
                    if ok:
                        cd["last_error"] = None
                        cd["resolved_at"] = ts.isoformat()
                        comp_rec.status = "completed"
                        completed += 1
                        unlinked += 1
                    else:
                        cd["last_error"] = err_msg or "unlink_failed"
                        remaining_pending += 1
                    comp_rec.details_json = json.dumps(cd, separators=(",", ":"), sort_keys=True)

        return PrivacyCleanupSweepOutcome(
            checked_receipts=checked,
            completed_receipts=completed,
            unlinked_files=unlinked,
            remaining_pending=remaining_pending,
        )
