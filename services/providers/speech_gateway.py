"""Mandatory worker speech policy, lease-fencing, consent, F0-verification, and quota gateway (`C13-BE-05..07`).

Every cloud Speaking ASR (`speech_stt_audio`) and Azure Short-Audio Pronunciation Assessment (`speech_pa_audio`)
dispatch in the background worker MUST pass through `MandatorySpeechPolicyQuotaGateway`:
1. Refuses construction or execution when `quota_manager`, `job_id`, `user_id`, `lease_token`, `verify_lease_fn`,
   or `period_bucket` is missing, or when the job lease is inactive (`0` outbound calls).
2. Enforces `consent_cloud_audio=True` fail-closed before credential access or quota reservation.
3. Enforces Groq Whisper `10s` minimum billed floor (`max(min_billed_seconds, decoded_seconds)`) on both
   pre-dispatch admission reservation and post-dispatch `commit_usage` (`C13-BE-06`).
4. Enforces owner-scoped Personal Azure `F0` BYOK with `f0_tier_verified=True` (`blocked_unverified_f0_tier`),
   verified short-audio eligibility (`<= 30,000 ms`, `16 kHz mono PCM WAV` or `Ogg/Opus`), strict `max_concurrent=1`
   on `speech_pa_audio`, and unscripted PA (`reference_text=""`) (`C13-BE-07`).
5. Distinguishes pre-dispatch release (`released_pre_dispatch`) from post-dispatch timeout/network ambiguity
   (`reconcile_pending_unknown_usage`) and permanent auth halts (`provider_auth_halted` on `401/403`).
"""
from __future__ import annotations

import asyncio
import inspect
import math
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, Literal

from app.db.models import ByokConnection
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.byok.vault import ByokOwnershipError, ByokPolicyError
from services.providers.base import (
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
)
from services.providers.speech_adapters import (
    GROQ_WHISPER_MIN_BILLED_SECONDS,
    AzurePronunciationAdapter,
    PronunciationAssessmentPayload,
    PronunciationAssessmentPort,
    SpeakingPartLiteral,
    SpeechAsrPort,
    TranscriptResult,
)
from services.quota.manager import (
    QuotaError,
    QuotaManager,
    ReservationHandle,
    lease_nonce_from_token,
)
from services.storage.audio_probe import classify_audio_for_artifact
from services.storage.guards import (
    AZURE_SHORT_PA_MAX_DURATION_MS,
    GROQ_FREE_MAX_AUDIO_BYTES,
    StorageGuardError,
    inspect_and_validate_audio_bytes,
)


class SpeechGatewayLeaseExpiredError(Exception):
    """Raised when a worker's job lease is missing or revoked before or during speech dispatch."""

    def __init__(
        self,
        message: str = "Active worker job lease could not be verified; aborting speech dispatch.",
    ) -> None:
        super().__init__(message)
        self.code = "stale_lease_aborted"
        self.message = message


def _is_cloud_speech_adapter(adapter: Any) -> bool:
    if getattr(adapter, "is_cloud", True) is False and getattr(adapter, "requires_cloud_consent", False) is False:
        return False
    return True


def _filter_supported_kwargs(callable_obj: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    params = inspect.signature(callable_obj).parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


class MandatorySpeechPolicyQuotaGateway:
    """Single mandatory outbound policy, lease, F0-verification, and quota gateway for Speaking ASR & PA."""

    def __init__(
        self,
        *,
        quota_manager: QuotaManager,
        job_id: str,
        user_id: str,
        attempt_count: int,
        lease_token: str,
        verify_lease_fn: Callable[[], Awaitable[bool]],
        period_bucket: str,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        stt_budget_limit: int = 7200,
        stt_max_concurrent: int = 2,
        pa_budget_limit: int = 18_000,
        min_billed_seconds: int = GROQ_WHISPER_MIN_BILLED_SECONDS,
        pre_dispatch_hook: Callable[[ReservationHandle], Awaitable[None]] | None = None,
    ) -> None:
        if quota_manager is None or not isinstance(quota_manager, QuotaManager):
            raise ProviderPolicyError(
                "speech_gateway",
                "quota_manager_required",
                "MandatorySpeechPolicyQuotaGateway requires a valid QuotaManager instance.",
            )
        if not isinstance(job_id, str) or not job_id.strip():
            raise ProviderPolicyError(
                "speech_gateway",
                "job_id_required",
                "MandatorySpeechPolicyQuotaGateway requires a non-empty job_id.",
            )
        if not isinstance(user_id, str) or not user_id.strip():
            raise ProviderPolicyError(
                "speech_gateway",
                "user_id_required",
                "MandatorySpeechPolicyQuotaGateway requires a non-empty user_id.",
            )
        if isinstance(attempt_count, bool) or not isinstance(attempt_count, int) or attempt_count < 1:
            raise ProviderPolicyError(
                "speech_gateway",
                "invalid_attempt_count",
                "MandatorySpeechPolicyQuotaGateway requires attempt_count >= 1.",
            )
        if not isinstance(lease_token, str) or not lease_token.strip():
            raise ProviderPolicyError(
                "speech_gateway",
                "lease_token_required",
                "MandatorySpeechPolicyQuotaGateway requires a non-empty worker lease_token.",
            )
        if not callable(verify_lease_fn):
            raise ProviderPolicyError(
                "speech_gateway",
                "verify_lease_fn_required",
                "MandatorySpeechPolicyQuotaGateway requires a callable verify_lease_fn.",
            )
        if not isinstance(period_bucket, str) or not period_bucket.strip():
            raise ProviderPolicyError(
                "speech_gateway",
                "period_bucket_required",
                "MandatorySpeechPolicyQuotaGateway requires a non-empty period_bucket.",
            )
        if isinstance(min_billed_seconds, bool) or not isinstance(min_billed_seconds, int) or min_billed_seconds < 1:
            raise ValueError("min_billed_seconds must be an integer >= 1.")

        self._quota_manager = quota_manager
        self._session_factory: async_sessionmaker[AsyncSession] | None = session_factory or getattr(
            quota_manager, "_session_factory", None
        )
        self._job_id = job_id.strip()
        self._user_id = user_id.strip()
        self._attempt_count = attempt_count
        self._lease_token = lease_token.strip()
        self._lease_nonce = lease_nonce_from_token(self._lease_token)
        self._verify_lease_fn = verify_lease_fn
        self._period_bucket = period_bucket.strip()
        self._stt_budget_limit = stt_budget_limit
        self._stt_max_concurrent = stt_max_concurrent
        self._pa_budget_limit = pa_budget_limit
        self._min_billed_seconds = min_billed_seconds
        self._pre_dispatch_hook = pre_dispatch_hook
        self._call_seq: int = 0
        self.post_dispatch_ambiguity: bool = False

    def _next_usage_event_key(self, stage_tag: str) -> str:
        self._call_seq += 1
        safe_tag = "".join(ch for ch in stage_tag if ch.isalnum() or ch in {"_", "-"})[:24] or "speech"
        return (
            f"job:{self._job_id}:att:{self._attempt_count}:lease:{self._lease_nonce}"
            f":sp:{self._call_seq}:{safe_tag}"
        )

    async def _arm_dispatch_or_release(self, handle: ReservationHandle) -> None:
        dispatch_started = False
        try:
            if not await self._verify_lease_fn():
                await asyncio.shield(self._quota_manager.release_pre_dispatch(handle.reservation_id))
                raise SpeechGatewayLeaseExpiredError()
            if self._pre_dispatch_hook is not None:
                await self._pre_dispatch_hook(handle)
            await self._quota_manager.mark_dispatch_started(handle.reservation_id)
            dispatch_started = True
        except SpeechGatewayLeaseExpiredError:
            raise
        except QuotaError as exc:
            if not dispatch_started and exc.code == "invalid_reservation_state" and not await self._verify_lease_fn():
                raise SpeechGatewayLeaseExpiredError() from None
            if not dispatch_started:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self.post_dispatch_ambiguity = True

            raise
        except BaseException:
            if not dispatch_started:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self.post_dispatch_ambiguity = True

            raise

    async def transcribe_metered(
        self,
        asr_adapter: SpeechAsrPort,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool,
        part: SpeakingPartLiteral = "part1",
        language: str = "en",
        stable_resource_key: str = "provider:groq",
        allow_ffprobe: bool = True,
    ) -> TranscriptResult:
        """Metered cloud ASR transcription enforcing consent, verified duration, 10s billing floor, and lease fencing."""
        if not _is_cloud_speech_adapter(asr_adapter):
            if not await self._verify_lease_fn():
                raise SpeechGatewayLeaseExpiredError()
            local_kw = _filter_supported_kwargs(
                asr_adapter.transcribe,
                {
                    "content_type": content_type,
                    "consent_cloud_audio": consent_cloud_audio,
                    "part": part,
                    "language": language,
                },
            )
            return await asr_adapter.transcribe(audio_bytes, **local_kw)

        provider_id = str(getattr(asr_adapter, "provider_id", "groq") or "groq")
        if not (isinstance(consent_cloud_audio, bool) and consent_cloud_audio):
            raise ProviderPolicyError(
                provider_id,
                "audio_consent_required",
                "Explicit cloud audio consent is required before dispatching audio to cloud ASR.",
            )

        key_getter = getattr(asr_adapter, "_api_key_getter", None)
        if callable(key_getter) and not key_getter():
            raise ProviderMissingCredentialsError(provider_id)

        breakers = getattr(asr_adapter, "_breakers", None)
        if breakers is not None and hasattr(breakers, "check_before_call"):
            breakers.check_before_call("groq_asr")

        max_bytes = int(getattr(asr_adapter, "_max_audio_bytes", GROQ_FREE_MAX_AUDIO_BYTES))
        inspection = classify_audio_for_artifact(
            audio_bytes,
            content_type,
            max_bytes=max_bytes,
            allow_ffprobe=allow_ffprobe,
        )
        if not inspection.duration_verified or inspection.duration_ms is None:
            raise StorageGuardError(
                "audio_duration_unverifiable",
                "Verified decoded audio duration is required before cloud ASR dispatch.",
            )

        decoded_duration_ms = inspection.duration_ms
        decoded_seconds = max(1, math.ceil(decoded_duration_ms / 1000.0))
        adapter_floor = int(getattr(asr_adapter, "_min_billed_seconds", self._min_billed_seconds))
        effective_floor = max(self._min_billed_seconds, adapter_floor)
        admission_units = max(effective_floor, decoded_seconds)

        if not await self._verify_lease_fn():
            raise SpeechGatewayLeaseExpiredError()

        ledger_id = await self._quota_manager.ensure_ledger(
            stable_resource_key=stable_resource_key,
            modality_meter="speech_stt_audio",
            period_bucket=self._period_bucket,
            user_id=self._user_id,
            budget_limit=self._stt_budget_limit,
            max_concurrent=self._stt_max_concurrent,
        )
        handle = await self._quota_manager.reserve(
            ledger_id=ledger_id,
            user_id=self._user_id,
            usage_event_key=self._next_usage_event_key(f"asr_{part}"),
            amount=admission_units,
            job_id=self._job_id,
        )

        await self._arm_dispatch_or_release(handle)

        settled = False
        try:
            call_kw = _filter_supported_kwargs(
                asr_adapter.transcribe,
                {
                    "content_type": content_type,
                    "consent_cloud_audio": True,
                    "part": part,
                    "language": language,
                    "quota_manager": None,
                },
            )
            try:
                raw_res = await asr_adapter.transcribe(audio_bytes, **call_kw)
            except ProviderRateLimitError:
                await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                settled = True
                raise
            except ProviderPolicyError as exc:
                if exc.reason_code == "provider_auth_rejected":
                    await asyncio.shield(self._quota_manager.halt_on_provider_auth_error(handle.reservation_id))
                    settled = True
                elif exc.reason_code in {
                    "upstream_4xx",
                    "audio_consent_required",
                    "unallowlisted_model",
                    "unverified_free_tier",
                }:
                    await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise
            except ValueError:
                await self._quota_manager.commit_usage(handle.reservation_id, actual_units=admission_units)
                settled = True
                raise

            # C20-SPEECH-04: Never let a shorter provider recognition `duration` understate conservative
            # billed exposure below decoded audio length or provider minimum floor unless an authoritative
            # provider billing field is explicitly supplied.
            if (
                raw_res.billing_basis == "authoritative_provider_usage"
                and (raw_res.estimated_billed_units or raw_res.billed_audio_seconds) > 0
            ):
                authoritative_units = raw_res.estimated_billed_units or raw_res.billed_audio_seconds
                estimated_billed_units = max(effective_floor, authoritative_units)
                billing_basis: Literal[
                    "authoritative_provider_usage",
                    "decoded_input_estimate",
                    "unknown_reconcile",
                ] = "authoritative_provider_usage"
            else:
                estimated_billed_units = max(
                    effective_floor,
                    decoded_seconds,
                    raw_res.provider_reported_audio_seconds or 0,
                )
                billing_basis = "decoded_input_estimate"

            await self._quota_manager.commit_usage(
                handle.reservation_id,
                actual_units=estimated_billed_units,
                provider_reported_units=raw_res.provider_reported_audio_seconds,
            )
            settled = True
            return replace(
                raw_res,
                decoded_duration_ms=decoded_duration_ms,
                decoded_duration_seconds=decoded_seconds,
                estimated_billed_units=estimated_billed_units,
                billed_audio_seconds=estimated_billed_units,
                billing_basis=billing_basis,
            )
        finally:
            if not settled:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self.post_dispatch_ambiguity = True


    async def assess_pronunciation_metered(
        self,
        pa_adapter: AzurePronunciationAdapter | PronunciationAssessmentPort,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool,
        byok_connection_id: str,
        part: SpeakingPartLiteral = "part1",
        language: str = "en-US",
    ) -> PronunciationAssessmentPayload:
        """Metered unscripted Azure F0 Short-Audio PA enforcing BYOK ownership, `f0_tier_verified`, and `max_concurrent=1`."""
        if not (isinstance(consent_cloud_audio, bool) and consent_cloud_audio):
            raise ProviderPolicyError(
                "azure-speech",
                "audio_consent_required",
                "Explicit cloud audio consent is required before dispatching audio to Azure Speech PA.",
            )
        if not isinstance(byok_connection_id, str) or not byok_connection_id.strip():
            raise ByokOwnershipError("not_found", "A valid BYOK connection_id is required for Azure PA execution.")
        if self._session_factory is None:
            raise ProviderPolicyError(
                "azure-speech",
                "session_factory_required",
                "Database session factory is required to verify BYOK ownership and F0 attestation.",
            )

        async with self._session_factory() as db:
            row = (
                await db.execute(select(ByokConnection).where(ByokConnection.id == byok_connection_id.strip()))
            ).scalar_one_or_none()
            if row is None:
                raise ByokOwnershipError("not_found", "Referenced BYOK connection does not exist.")
            if row.user_id != self._user_id:
                raise ByokOwnershipError(
                    "cross_user_key_borrowing_forbidden",
                    "Personal BYOK key may only score its owner's submissions (key borrowing forbidden).",
                )
            if row.status != "active" or not row.ciphertext_b64 or not row.nonce_b64:
                raise ByokPolicyError("byok_connection_disconnected", "BYOK connection is disconnected.")
            if row.tier.upper() != "F0":
                raise ByokPolicyError("paid_s0_prosody_blocked", "Only F0 free-tier BYOK connections are permitted.")
            if not bool(row.f0_tier_verified):
                raise ProviderPolicyError(
                    "azure-speech",
                    "blocked_unverified_f0_tier",
                    "Azure F0 tier must be verified in Azure Portal before live outbound PA dispatch.",
                )
            stable_resource_key = row.stable_resource_key
            region = row.region.strip().lower()

        # Fail-closed format + verified <= 30,000 ms duration check BEFORE quota reservation or key decryption
        audio_meta = inspect_and_validate_audio_bytes(
            audio_bytes,
            content_type,
            max_bytes=GROQ_FREE_MAX_AUDIO_BYTES,
            min_duration_ms=100,
            max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
            require_azure_pa_format=True,
            allow_ffprobe=False,
        )
        inspection = classify_audio_for_artifact(audio_bytes, content_type, allow_ffprobe=False)
        if not inspection.pa_short_audio_eligible or audio_meta.duration_ms is None:
            raise StorageGuardError(
                inspection.pa_ineligible_reason or "audio_duration_unverifiable",
                "Audio artifact is ineligible for Azure Short-Audio REST Pronunciation Assessment.",
            )
        decoded_seconds = max(1, math.ceil(audio_meta.duration_ms / 1000.0))

        breakers = getattr(pa_adapter, "_breakers", None)
        if breakers is not None and hasattr(breakers, "check_before_call"):
            breakers.check_before_call(f"azure_pa:{region}")

        if not await self._verify_lease_fn():
            raise SpeechGatewayLeaseExpiredError()

        # Strict Azure F0 concurrency ceiling: max_concurrent MUST always be 1!
        ledger_id = await self._quota_manager.ensure_ledger(
            stable_resource_key=stable_resource_key,
            modality_meter="speech_pa_audio",
            period_bucket=self._period_bucket,
            user_id=self._user_id,
            budget_limit=self._pa_budget_limit,
            max_concurrent=1,
        )
        handle = await self._quota_manager.reserve(
            ledger_id=ledger_id,
            user_id=self._user_id,
            usage_event_key=self._next_usage_event_key(f"pa_{part}"),
            amount=decoded_seconds,
            job_id=self._job_id,
        )

        await self._arm_dispatch_or_release(handle)

        settled = False
        try:
            call_kw = _filter_supported_kwargs(
                pa_adapter.assess_short_audio,
                {
                    "content_type": content_type,
                    "consent_cloud_audio": True,
                    "reference_text": "",
                    "language": language,
                    "connection_id": byok_connection_id.strip(),
                    "job_owner_user_id": self._user_id,
                    "job_id": self._job_id,
                    "enforce_f0_verified": True,
                    "_skip_internal_quota": True,
                },
            )
            try:
                pa_res = await pa_adapter.assess_short_audio(audio_bytes, **call_kw)
            except ProviderRateLimitError:
                await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                settled = True
                raise
            except ProviderPolicyError as exc:
                if exc.reason_code == "provider_auth_rejected":
                    await asyncio.shield(self._quota_manager.halt_on_provider_auth_error(handle.reservation_id))
                    settled = True
                elif exc.reason_code in {
                    "upstream_4xx",
                    "audio_consent_required",
                    "blocked_unverified_f0_tier",
                }:
                    await self._quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise
            except ValueError:
                await self._quota_manager.commit_usage(handle.reservation_id, actual_units=decoded_seconds)
                settled = True
                raise

            await self._quota_manager.commit_usage(
                handle.reservation_id,
                actual_units=decoded_seconds,
                provider_reported_units=pa_res.provider_reported_audio_seconds,
            )
            settled = True
            return pa_res
        finally:
            if not settled:
                st = await asyncio.shield(self._quota_manager.reconcile_failure_or_crash(handle.reservation_id))
                if st == "reconcile_pending_unknown_usage":
                    self.post_dispatch_ambiguity = True
