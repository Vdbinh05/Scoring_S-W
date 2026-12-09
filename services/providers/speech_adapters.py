"""Internal Speaking ASR & Azure Pronunciation Assessment foundation adapters (`BE-12-022`).

Key governance & honesty invariants (`RES-BE-06`, `RES-BE-07`, `RES-BE-08`):
1. Public `speaking.assessment` remains `unavailable` under locked `sw-api-v1`; zero public HTTP routes added.
2. Cloud audio calls (`GroqWhisperAsrAdapter`, `AzurePronunciationAdapter`) enforce `consent_cloud_audio=True`
   fail-closed BEFORE accessing credentials, decrypting BYOK keys, or serializing payloads.
3. Separate modality meters:
   - `speech_stt_audio` (seconds) for Whisper ASR transcription.
   - `speech_pa_audio` (seconds) for Azure short-audio Pronunciation Assessment on `stable_resource_key`
     (distinct from `speech_stt_audio` and `writing_text`; never assumes 5h guaranteed free PA across regions/tiers).
   - Pre-dispatch local duration estimate (`estimated_audio_seconds`) is tracked distinctly from post-dispatch
     provider-reported duration (`provider_reported_audio_seconds`).
4. `AzurePronunciationAdapter` enforces owner-only BYOK decryption (`job_owner_user_id == row.user_id`),
   `F0` free-tier policy (`enable_paid_prosody=False`, `guaranteed_pa=False`), strict `*.stt.speech.microsoft.com`
   HTTPS regional host allowlisting, `<= 30.0s` 16 kHz mono PCM WAV / Ogg-Opus short-audio validation, and zero
   secret key leakage in `repr()`, exceptions, or logs.
5. `LocalCpuAsrPort` / `UnavailableLocalCpuAsrAdapter` performs zero model weight downloads and requires zero cloud consent.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
from app.db.models import ByokConnection
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.byok.vault import (
    ByokOwnershipError,
    ByokPolicyError,
    ByokVaultService,
    build_azure_stt_endpoint,
    validate_azure_speech_endpoint,
)
from services.providers.adapters import (
    _parse_retry_after,
    validate_provider_endpoint_url,
)
from services.providers.base import (
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.quota.manager import QuotaManager
from services.storage.guards import (
    AZURE_SHORT_PA_MAX_DURATION_MS,
    GROQ_FREE_MAX_AUDIO_BYTES,
    StorageGuardError,
    inspect_and_validate_audio_bytes,
)

SpeakingPartLiteral = Literal["part1", "part2", "part3"]

GROQ_WHISPER_MIN_BILLED_SECONDS: int = 10

GROQ_WHISPER_FREE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "whisper-large-v3-turbo",
        "whisper-large-v3",
    }
)

SYNTHETIC_SPEECH_DISCLAIMER = "synthetic_input; not an accuracy measurement"


@dataclass(slots=True, frozen=True)
class TranscriptWordSpan:
    word: str
    start_ms: int
    end_ms: int


@dataclass(slots=True, frozen=True)
class TranscriptSegmentSpan:
    id: str
    part: SpeakingPartLiteral
    text: str
    start_ms: int
    end_ms: int


@dataclass(slots=True, frozen=True)
class TranscriptResult:
    provider_id: str
    model_id: str
    language: str
    duration_ms: int
    raw_text: str
    segments: tuple[TranscriptSegmentSpan, ...]
    words: tuple[TranscriptWordSpan, ...]
    estimated_audio_seconds: int
    provider_reported_audio_seconds: int | None = None
    decoded_duration_ms: int | None = None
    billed_audio_seconds: int = 0
    decoded_duration_seconds: int | None = None
    estimated_billed_units: int = 0
    billing_basis: Literal[
        "authoritative_provider_usage",
        "decoded_input_estimate",
        "unknown_reconcile",
    ] = "decoded_input_estimate"


@dataclass(slots=True, frozen=True)
class WordPronunciationScore:
    word: str
    accuracy_score: float
    error_type: str
    start_ms: int
    end_ms: int


@dataclass(slots=True, frozen=True)
class PronunciationAssessmentPayload:
    provider_id: str
    region: str
    stable_resource_key: str
    recognized_text: str
    duration_ms: int
    accuracy_score: float
    fluency_score: float
    completeness_score: float | None
    prosody_score: float | None
    pron_score: float | None
    words: tuple[WordPronunciationScore, ...]
    estimated_audio_seconds: int
    provider_reported_audio_seconds: int | None = None
    guaranteed_pa: bool = False


class SpeechAsrPort(Protocol):
    provider_id: str
    requires_cloud_consent: bool

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool = False,
        part: SpeakingPartLiteral = "part1",
    ) -> TranscriptResult: ...


class LocalCpuAsrPort(Protocol):
    provider_id: str
    requires_cloud_consent: bool

    def is_available(self) -> bool: ...

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool = False,
        part: SpeakingPartLiteral = "part1",
    ) -> TranscriptResult: ...


class PronunciationAssessmentPort(Protocol):
    provider_id: str

    async def assess_short_audio(
        self,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool = False,
    ) -> PronunciationAssessmentPayload: ...


def _estimate_audio_seconds(*, duration_ms: int | None, byte_length: int) -> int:
    if duration_ms is not None and duration_ms > 0:
        return max(1, math.ceil(duration_ms / 1000.0))
    # Conservative compressed-audio fallback estimate (~16 KB/s) when container lacks PCM header duration
    return max(1, math.ceil(byte_length / 16_000.0))


def _ticks_100ns_to_ms(raw_ticks: Any) -> int:
    if isinstance(raw_ticks, bool) or not isinstance(raw_ticks, (int, float)):
        raise ValueError("Azure Speech timestamp field must be numeric 100ns ticks.")
    if not math.isfinite(float(raw_ticks)) or float(raw_ticks) < 0:
        raise ValueError("Azure Speech timestamp ticks must be finite and non-negative.")
    return round(float(raw_ticks) / 10_000.0)


def _require_finite_score_0_100(raw_score: Any, field_name: str) -> float:
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        raise ValueError(f"Field '{field_name}' must be a numeric 0..100 score.")
    val = float(raw_score)
    if not math.isfinite(val) or val < 0.0 or val > 100.0:
        raise ValueError(f"Field '{field_name}' ({val}) outside valid [0.0, 100.0] range.")
    return val


class GroqWhisperAsrAdapter:
    """MockTransport-testable Groq Whisper ASR adapter (`whisper-large-v3-turbo`) metered on `speech_stt_audio`."""

    provider_id = "groq"
    is_cloud = True
    requires_cloud_consent = True

    def __init__(
        self,
        *,
        api_key_getter: Callable[[], str | None],
        model: str = "whisper-large-v3-turbo",
        enforce_free_only: bool = True,
        free_tier_verified: bool = False,
        min_billed_seconds: int = GROQ_WHISPER_MIN_BILLED_SECONDS,
        max_audio_bytes: int = GROQ_FREE_MAX_AUDIO_BYTES,
        base_url: str = "https://api.groq.com/openai/v1/audio/transcriptions",
        breakers: CircuitBreakerRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if isinstance(min_billed_seconds, bool) or not isinstance(min_billed_seconds, int) or min_billed_seconds < 1:
            raise ValueError("min_billed_seconds must be an integer >= 1.")
        validated_url = validate_provider_endpoint_url("groq", base_url)
        if model not in GROQ_WHISPER_FREE_ALLOWLIST:
            raise ProviderPolicyError(
                "groq",
                "unallowlisted_model",
                f"Groq ASR model '{model}' is not in allowlist {sorted(GROQ_WHISPER_FREE_ALLOWLIST)}.",
            )
        if enforce_free_only and not free_tier_verified:
            raise ProviderPolicyError(
                "groq",
                "unverified_free_tier",
                "GROQ_FREE_TIER_VERIFIED=true is required under free-only policy for Groq Whisper ASR.",
            )
        self._api_key_getter = api_key_getter
        self.model = model
        self._min_billed_seconds = min_billed_seconds
        self._max_audio_bytes = min(max_audio_bytes, GROQ_FREE_MAX_AUDIO_BYTES) if enforce_free_only else max_audio_bytes
        self._endpoint_url = validated_url
        self._breakers = breakers or CircuitBreakerRegistry()
        self._transport = transport

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool = False,
        part: SpeakingPartLiteral = "part1",
        language: str = "en",
        quota_manager: QuotaManager | None = None,
        user_id: str | None = None,
        job_id: str | None = None,
        usage_event_key: str | None = None,
        period_bucket: str = "default",
        budget_limit: int = 7200,
        max_concurrent: int = 2,
    ) -> TranscriptResult:
        if not consent_cloud_audio:
            raise ProviderPolicyError(
                "groq",
                "audio_consent_required",
                "Explicit cloud audio consent is required before dispatching audio to Groq Whisper ASR.",
            )
        url = validate_provider_endpoint_url("groq", self._endpoint_url)
        audio_meta = inspect_and_validate_audio_bytes(
            audio_bytes,
            content_type,
            max_bytes=self._max_audio_bytes,
            min_duration_ms=100,
            allow_ffprobe=True,
        )
        if audio_meta.duration_ms is None:
            raise StorageGuardError(
                "audio_duration_unverifiable",
                "Verified decoded audio duration is required before cloud ASR dispatch.",
            )
        decoded_duration_ms = audio_meta.duration_ms
        raw_estimated_seconds = max(1, math.ceil(decoded_duration_ms / 1000.0))
        admission_units = max(self._min_billed_seconds, raw_estimated_seconds)

        api_key = self._api_key_getter()
        if not api_key:
            raise ProviderMissingCredentialsError("groq")

        self._breakers.check_before_call("groq_asr")

        handle = None
        if quota_manager is not None:
            if not user_id or not usage_event_key:
                raise ValueError("user_id and usage_event_key are required when quota_manager is supplied.")
            ledger_id = await quota_manager.ensure_ledger(
                stable_resource_key="provider:groq",
                modality_meter="speech_stt_audio",
                period_bucket=period_bucket,
                user_id=user_id,
                budget_limit=budget_limit,
                max_concurrent=max_concurrent,
            )
            handle = await quota_manager.reserve(
                ledger_id=ledger_id,
                user_id=user_id,
                usage_event_key=usage_event_key,
                amount=admission_units,
                job_id=job_id,
            )

        ext = {
            "audio/wav": "wav",
            "audio/ogg": "ogg",
            "audio/webm": "webm",
            "audio/flac": "flac",
            "audio/mpeg": "mp3",
        }.get(audio_meta.content_type, "wav")

        settled = handle is None
        try:
            if quota_manager is not None and handle is not None:
                await quota_manager.mark_dispatch_started(handle.reservation_id)
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(40.0, connect=5.0),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    resp = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {api_key}"},
                        data={
                            "model": self.model,
                            "response_format": "verbose_json",
                            "language": language,
                            "timestamp_granularities[]": ["segment", "word"],
                        },
                        files={"file": (f"submission.{ext}", audio_bytes, audio_meta.content_type)},
                    )
            except httpx.RequestError:
                self._breakers.record_failure("groq_asr")
                raise ProviderTransientError(
                    "groq",
                    "network_error",
                    15,
                    "Groq Whisper ASR network request failed.",
                ) from None

            if 300 <= resp.status_code < 400:
                raise ProviderPolicyError("groq", "provider_redirect_blocked", "Groq ASR redirect blocked.")
            if resp.status_code == 429:
                if quota_manager is not None and handle is not None:
                    await quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise ProviderRateLimitError(
                    "groq",
                    _parse_retry_after(resp.headers, 30),
                    "Groq Whisper ASR rate limit exceeded.",
                )
            if resp.status_code in {401, 403}:
                if quota_manager is not None and handle is not None:
                    await asyncio.shield(quota_manager.halt_on_provider_auth_error(handle.reservation_id))
                    settled = True
                raise ProviderPolicyError("groq", "provider_auth_rejected", "Groq rejected ASR credentials.")
            if resp.status_code == 408:
                self._breakers.record_failure("groq_asr")
                raise ProviderTransientError("groq", "upstream_timeout", 15, "Groq ASR HTTP 408 Request Timeout.")
            if resp.status_code >= 500:
                self._breakers.record_failure("groq_asr")
                raise ProviderTransientError("groq", "upstream_5xx", 20, f"Groq ASR HTTP {resp.status_code}.")
            if resp.status_code >= 400:
                if quota_manager is not None and handle is not None:
                    await quota_manager.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise ProviderPolicyError("groq", "upstream_4xx", f"Groq ASR HTTP {resp.status_code}.")

            self._breakers.record_success("groq_asr")
            try:
                result = _parse_whisper_verbose_json(
                    resp,
                    model_id=f"groq:{self.model}",
                    part=part,
                    fallback_duration_ms=decoded_duration_ms,
                    estimated_audio_seconds=raw_estimated_seconds,
                    min_billed_seconds=self._min_billed_seconds,
                )
            except ValueError:
                if quota_manager is not None and handle is not None and not settled:
                    await quota_manager.commit_usage(handle.reservation_id, actual_units=admission_units)
                    settled = True
                raise
            decoded_seconds = (
                result.decoded_duration_seconds
                if result.decoded_duration_seconds is not None
                else raw_estimated_seconds
            )
            estimated_billed_units = max(
                self._min_billed_seconds,
                raw_estimated_seconds,
                decoded_seconds,
                result.provider_reported_audio_seconds or 0,
            )
            if quota_manager is not None and handle is not None:
                await quota_manager.commit_usage(
                    handle.reservation_id,
                    actual_units=estimated_billed_units,
                    provider_reported_units=result.provider_reported_audio_seconds,
                )
                settled = True
            return result
        finally:
            if quota_manager is not None and handle is not None and not settled:
                await asyncio.shield(quota_manager.reconcile_failure_or_crash(handle.reservation_id))


def _validate_whisper_span_ms(
    *,
    s_sec: Any,
    e_sec: Any,
    max_duration_ms: int,
) -> tuple[int, int] | None:
    """Validate provider Whisper segment/word timestamps strictly against decoded audio bounds (`C20-SPEECH-02`).

    Returns `(start_ms, end_ms)` ONLY when `0 <= start_ms < end_ms <= max_duration_ms`.
    Returns `None` for negative, inverted, zero-length, non-finite, or out-of-decoded-range
    timestamps without clamping or fabricating intervals.
    """
    if (
        isinstance(s_sec, bool)
        or not isinstance(s_sec, (int, float))
        or isinstance(e_sec, bool)
        or not isinstance(e_sec, (int, float))
    ):
        return None
    sf = float(s_sec)
    ef = float(e_sec)
    if not math.isfinite(sf) or not math.isfinite(ef) or sf < 0.0 or ef <= sf:
        return None
    start_ms = round(sf * 1000.0)
    end_ms = round(ef * 1000.0)
    if start_ms < 0 or end_ms <= start_ms or end_ms > max_duration_ms:
        return None
    return start_ms, end_ms


def _parse_whisper_verbose_json(
    resp: httpx.Response,
    *,
    model_id: str,
    part: SpeakingPartLiteral,
    fallback_duration_ms: int | None,
    estimated_audio_seconds: int,
    min_billed_seconds: int = GROQ_WHISPER_MIN_BILLED_SECONDS,
) -> TranscriptResult:
    try:
        payload = resp.json()
    except ValueError as exc:
        raise ValueError("Groq Whisper ASR returned non-JSON HTTP 200 payload.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Groq Whisper ASR payload is not a JSON object.")

    raw_text = payload.get("text")
    if not isinstance(raw_text, str) or "\x00" in raw_text:
        raise ValueError("Groq Whisper ASR payload missing valid 'text' string.")

    lang_raw = payload.get("language")
    language = lang_raw.strip() if isinstance(lang_raw, str) and lang_raw.strip() else "en"

    dur_raw = payload.get("duration")
    reported_seconds: int | None = None
    if not isinstance(dur_raw, bool) and isinstance(dur_raw, (int, float)) and math.isfinite(float(dur_raw)) and float(dur_raw) > 0:
        duration_ms = max(1, round(float(dur_raw) * 1000.0))
        reported_seconds = max(1, math.ceil(float(dur_raw)))
    elif fallback_duration_ms is not None and fallback_duration_ms > 0:
        duration_ms = fallback_duration_ms
    else:
        raise ValueError("Groq Whisper ASR response missing positive audio duration.")

    # Validate provider timestamps strictly against decoded audio duration when available (`C20-SPEECH-02`).
    decoded_bound_ms = (
        fallback_duration_ms
        if (fallback_duration_ms is not None and fallback_duration_ms > 0)
        else duration_ms
    )

    segments_raw = payload.get("segments")
    segments: list[TranscriptSegmentSpan] = []
    if isinstance(segments_raw, list):
        for idx, seg in enumerate(segments_raw):
            if not isinstance(seg, dict):
                raise ValueError(f"ASR segments[{idx}] must be an object.")
            s_sec = seg.get("start")
            e_sec = seg.get("end")
            s_txt = seg.get("text")
            if not isinstance(s_txt, str):
                raise ValueError(f"ASR segments[{idx}] has invalid start/end/text fields.")
            validated = _validate_whisper_span_ms(
                s_sec=s_sec,
                e_sec=e_sec,
                max_duration_ms=decoded_bound_ms,
            )
            if validated is None:
                continue
            s_ms, e_ms = validated
            segments.append(
                TranscriptSegmentSpan(
                    id=f"seg-{part}-{len(segments) + 1}",
                    part=part,
                    text=s_txt.strip(),
                    start_ms=s_ms,
                    end_ms=e_ms,
                )
            )
    # C20-SPEECH-02: Do NOT fabricate a 0..duration_ms segment when provider omitted or returned invalid segments.

    words_raw = payload.get("words")
    words: list[TranscriptWordSpan] = []
    if isinstance(words_raw, list):
        for idx, w in enumerate(words_raw):
            if not isinstance(w, dict):
                raise ValueError(f"ASR words[{idx}] must be an object.")
            w_txt = w.get("word")
            ws = w.get("start")
            we = w.get("end")
            if not isinstance(w_txt, str):
                raise ValueError(f"ASR words[{idx}] has invalid word/start/end fields.")
            validated_w = _validate_whisper_span_ms(
                s_sec=ws,
                e_sec=we,
                max_duration_ms=decoded_bound_ms,
            )
            if validated_w is None:
                continue
            ws_ms, we_ms = validated_w
            words.append(TranscriptWordSpan(word=w_txt.strip(), start_ms=ws_ms, end_ms=we_ms))

    # C20-SPEECH-04: Whisper verbose_json `duration` is audio recognition duration, NOT authoritative
    # provider billing. Never understate conservative billed units below decoded input duration or floor.
    decoded_seconds = max(1, math.ceil(decoded_bound_ms / 1000.0))
    estimated_billed_units = max(
        min_billed_seconds,
        decoded_seconds,
        reported_seconds or 0,
    )
    return TranscriptResult(
        provider_id="groq",
        model_id=model_id,
        language=language,
        duration_ms=duration_ms,
        raw_text=raw_text.strip(),
        segments=tuple(segments),
        words=tuple(words),
        estimated_audio_seconds=estimated_audio_seconds,
        provider_reported_audio_seconds=reported_seconds,
        decoded_duration_ms=decoded_bound_ms,
        billed_audio_seconds=estimated_billed_units,
        decoded_duration_seconds=decoded_seconds,
        estimated_billed_units=estimated_billed_units,
        billing_basis="decoded_input_estimate",
    )


class FakeWhisperAsrAdapter:
    """Deterministic offline fake Whisper ASR adapter (`synthetic_input; not an accuracy measurement`)."""

    provider_id = "fake_whisper_asr"
    is_cloud = False
    requires_cloud_consent = False

    def __init__(self, *, scripted_text: str | None = None) -> None:
        self._scripted_text = scripted_text

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        content_type: str = "audio/wav",
        consent_cloud_audio: bool = False,
        part: SpeakingPartLiteral = "part1",
    ) -> TranscriptResult:
        meta = inspect_and_validate_audio_bytes(audio_bytes, content_type, min_duration_ms=100)
        dur_ms = meta.duration_ms or 2000
        est_sec = _estimate_audio_seconds(duration_ms=dur_ms, byte_length=meta.byte_length)
        text = self._scripted_text or (
            f"[{SYNTHETIC_SPEECH_DISCLAIMER}] Um I usually travel by public metro uh because it is reliable."
        )
        return TranscriptResult(
            provider_id=self.provider_id,
            model_id="deterministic-fake-whisper-v1",
            language="en",
            duration_ms=dur_ms,
            raw_text=text,
            segments=(
                TranscriptSegmentSpan(
                    id=f"fake-seg-{part}-1",
                    part=part,
                    text=text,
                    start_ms=0,
                    end_ms=dur_ms,
                ),
            ),
            words=(
                TranscriptWordSpan(word="Um", start_ms=0, end_ms=min(200, dur_ms)),
                TranscriptWordSpan(word="I", start_ms=min(200, dur_ms - 1), end_ms=dur_ms),
            ),
            estimated_audio_seconds=est_sec,
            provider_reported_audio_seconds=est_sec,
            decoded_duration_ms=dur_ms,
            billed_audio_seconds=max(GROQ_WHISPER_MIN_BILLED_SECONDS, est_sec),
            decoded_duration_seconds=est_sec,
            estimated_billed_units=max(GROQ_WHISPER_MIN_BILLED_SECONDS, est_sec),
            billing_basis="decoded_input_estimate",
        )


class UnavailableLocalCpuAsrAdapter:
    """Default CPU-first `LocalCpuAsrPort` implementation when no local runtime/weights exist (0 downloads)."""

    provider_id = "local_cpu_asr"
    is_cloud = False
    requires_cloud_consent = False

    def is_available(self) -> bool:
        return False

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        content_type: str = "audio/wav",
        consent_cloud_audio: bool = False,
        part: SpeakingPartLiteral = "part1",
    ) -> TranscriptResult:
        raise ProviderPolicyError(
            self.provider_id,
            "local_asr_runtime_not_installed",
            "Optional CPU-first local ASR runtime is not installed; automatic model downloads are disabled.",
        )


class DeterministicLocalAsrStub(FakeWhisperAsrAdapter):
    """CPU-first deterministic local transcript-only stub (`requires_cloud_consent=False`, `0` downloads)."""

    provider_id = "local_cpu_asr_stub"

    def is_available(self) -> bool:
        return True


class AzurePronunciationAdapter:
    """Short-audio (`<= 30s`) Azure Speech Pronunciation Assessment adapter with BYOK owner isolation & `speech_pa_audio` metering."""

    provider_id = "azure-speech"
    is_cloud = True
    requires_cloud_consent = True

    def __init__(
        self,
        *,
        vault: ByokVaultService | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        direct_key_getter: Callable[[], str | None] | None = None,
        direct_region: str | None = None,
        direct_resource_key: str = "azure_speech:direct",
        require_verified_f0_tier: bool = False,
        azure_speech_free_tier_verified: bool = False,
        quota_manager: QuotaManager | None = None,
        breakers: CircuitBreakerRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._vault = vault
        self._session_factory = session_factory
        self._direct_key_getter = direct_key_getter
        self._direct_region = direct_region.strip().lower() if isinstance(direct_region, str) else None
        self._direct_resource_key = direct_resource_key
        self._require_verified_f0_tier = bool(require_verified_f0_tier)
        self._azure_speech_free_tier_verified = bool(azure_speech_free_tier_verified)
        self._quota_manager = quota_manager
        self._breakers = breakers or CircuitBreakerRegistry()
        self._transport = transport

    def __repr__(self) -> str:
        return "AzurePronunciationAdapter(provider_id='azure-speech', tier='F0', guaranteed_pa=False)"

    async def _resolve_credentials_and_host(
        self,
        *,
        connection_id: str | None,
        job_owner_user_id: str | None,
        must_verify_f0: bool = False,
    ) -> tuple[str, str, str]:
        """Return `(secret_api_key, region, stable_resource_key)` enforcing strict same-user BYOK ownership & F0 verification."""
        if connection_id is not None:
            if self._vault is None or self._session_factory is None or not job_owner_user_id:
                raise ByokOwnershipError(
                    "not_found",
                    "BYOK vault, session factory, and job_owner_user_id are required for BYOK execution.",
                )
            async with self._session_factory() as db:
                row = (
                    await db.execute(select(ByokConnection).where(ByokConnection.id == connection_id))
                ).scalar_one_or_none()
                if row is None:
                    raise ByokOwnershipError("not_found", "Referenced BYOK connection does not exist.")
                if row.user_id != job_owner_user_id:
                    raise ByokOwnershipError(
                        "cross_user_key_borrowing_forbidden",
                        "Personal BYOK key may only score its owner's submissions (key borrowing forbidden).",
                    )
                if row.status != "active" or not row.ciphertext_b64 or not row.nonce_b64:
                    raise ByokPolicyError("byok_connection_disconnected", "BYOK connection is disconnected.")
                if row.tier.upper() != "F0":
                    raise ByokPolicyError("paid_s0_prosody_blocked", "Only F0 free-tier BYOK connections are permitted.")
                if must_verify_f0 and not bool(row.f0_tier_verified):
                    raise ProviderPolicyError(
                        "azure-speech",
                        "blocked_unverified_f0_tier",
                        "Azure F0 tier must be verified in Azure Portal before live outbound PA dispatch.",
                    )
                redacted = await self._vault.decrypt_for_owner_execution(
                    db,
                    connection_id=connection_id,
                    job_owner_user_id=job_owner_user_id,
                )
                region = row.region.strip().lower()
                stable_resource_key = row.stable_resource_key
            return redacted.reveal_for_outbound_header_only(), region, stable_resource_key

        if self._direct_key_getter is None or not self._direct_region:
            raise ProviderMissingCredentialsError("azure-speech")
        if must_verify_f0 and not self._azure_speech_free_tier_verified:
            raise ProviderPolicyError(
                "azure-speech",
                "blocked_unverified_f0_tier",
                "Azure F0 tier must be verified in Azure Portal before live outbound PA dispatch.",
            )
        key = self._direct_key_getter()
        if not key:
            raise ProviderMissingCredentialsError("azure-speech")
        build_azure_stt_endpoint(region=self._direct_region)
        return key, self._direct_region, self._direct_resource_key

    async def assess_short_audio(
        self,
        audio_bytes: bytes,
        *,
        content_type: str,
        consent_cloud_audio: bool = False,
        reference_text: str = "",
        language: str = "en-US",
        connection_id: str | None = None,
        job_owner_user_id: str | None = None,
        job_id: str | None = None,
        usage_event_key: str | None = None,
        period_bucket: str = "default",
        budget_limit: int = 18_000,
        max_concurrent: int = 1,
        enforce_f0_verified: bool | None = None,
        _skip_internal_quota: bool = False,
    ) -> PronunciationAssessmentPayload:
        if not consent_cloud_audio:
            raise ProviderPolicyError(
                "azure-speech",
                "audio_consent_required",
                "Explicit cloud audio consent is required before dispatching audio to Azure Speech PA.",
            )

        # Validate audio format (16 kHz 16-bit mono PCM WAV or Ogg/Opus) and <= 30.0s REST PA ceiling BEFORE key access
        audio_meta = inspect_and_validate_audio_bytes(
            audio_bytes,
            content_type,
            max_bytes=GROQ_FREE_MAX_AUDIO_BYTES,
            min_duration_ms=100,
            max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
            require_azure_pa_format=True,
        )
        est_seconds = _estimate_audio_seconds(
            duration_ms=audio_meta.duration_ms,
            byte_length=audio_meta.byte_length,
        )

        must_verify_f0 = (
            self._require_verified_f0_tier
            if enforce_f0_verified is None
            else bool(enforce_f0_verified)
        )
        api_key, region, stable_resource_key = await self._resolve_credentials_and_host(
            connection_id=connection_id,
            job_owner_user_id=job_owner_user_id,
            must_verify_f0=must_verify_f0,
        )
        stt_base = build_azure_stt_endpoint(region=region)
        validate_azure_speech_endpoint(endpoint_url=stt_base, region=region)
        url = f"{stt_base}/speech/recognition/conversation/cognitiveservices/v1"

        self._breakers.check_before_call(f"azure_pa:{region}")

        # Base64 Pronunciation-Assessment header:
        # - Unscripted open-ended Speaking (`not reference_text.strip()`) OMITS ReferenceText and EnableMiscue (C13-BE-07).
        # - F0 free-only policy NEVER includes paid EnableProsodyAssessment ($0.30/hr S0 add-on).
        if reference_text.strip():
            pa_params: dict[str, Any] = {
                "ReferenceText": reference_text,
                "GradingSystem": "HundredMark",
                "Granularity": "Word",
                "Dimension": "Comprehensive",
                "EnableMiscue": True,
            }
        else:
            pa_params = {
                "GradingSystem": "HundredMark",
                "Granularity": "Word",
                "Dimension": "Comprehensive",
            }
        pa_header_b64 = base64.b64encode(json.dumps(pa_params, separators=(",", ":")).encode("utf-8")).decode("ascii")
        wire_content_type = (
            "audio/wav; codecs=audio/pcm; samplerate=16000"
            if audio_meta.content_type == "audio/wav"
            else "audio/ogg; codecs=opus"
        )

        handle = None
        qm = None if _skip_internal_quota else self._quota_manager
        if qm is not None:
            if not job_owner_user_id or not usage_event_key:
                api_key = ""
                raise ValueError(
                    "job_owner_user_id and usage_event_key are required when quota_manager is configured."
                )
            ledger_id = await qm.ensure_ledger(
                stable_resource_key=stable_resource_key,
                modality_meter="speech_pa_audio",
                period_bucket=period_bucket,
                user_id=job_owner_user_id,
                budget_limit=budget_limit,
                max_concurrent=max_concurrent,
            )
            handle = await qm.reserve(
                ledger_id=ledger_id,
                user_id=job_owner_user_id,
                usage_event_key=usage_event_key,
                amount=est_seconds,
                job_id=job_id,
            )

        settled = handle is None
        try:
            if qm is not None and handle is not None:
                await qm.mark_dispatch_started(handle.reservation_id)
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(25.0, connect=5.0),
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    resp = await client.post(
                        url,
                        params={"language": language, "format": "detailed"},
                        headers={
                            "Ocp-Apim-Subscription-Key": api_key,
                            "Pronunciation-Assessment": pa_header_b64,
                            "Content-Type": wire_content_type,
                            "Accept": "application/json",
                        },
                        content=audio_bytes,
                    )
            except httpx.RequestError:
                self._breakers.record_failure(f"azure_pa:{region}")
                raise ProviderTransientError(
                    "azure-speech",
                    "network_error",
                    15,
                    f"Azure Speech PA network request failed in region '{region}'.",
                ) from None
            finally:
                # Scrub local reference immediately after request completes
                api_key = ""

            if 300 <= resp.status_code < 400:
                raise ProviderPolicyError("azure-speech", "provider_redirect_blocked", "Azure Speech redirect blocked.")
            if resp.status_code == 429:
                if qm is not None and handle is not None:
                    await qm.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise ProviderRateLimitError(
                    "azure-speech",
                    _parse_retry_after(resp.headers, 30),
                    "Azure Speech F0 concurrency or rate limit exceeded.",
                )
            if resp.status_code in {401, 403}:
                if qm is not None and handle is not None:
                    await asyncio.shield(qm.halt_on_provider_auth_error(handle.reservation_id))
                    settled = True
                raise ProviderPolicyError(
                    "azure-speech",
                    "provider_auth_rejected",
                    "Azure Speech rejected credentials (details redacted).",
                )
            if resp.status_code == 408:
                self._breakers.record_failure(f"azure_pa:{region}")
                raise ProviderTransientError("azure-speech", "upstream_timeout", 15, "Azure Speech HTTP 408 timeout.")
            if resp.status_code >= 500:
                self._breakers.record_failure(f"azure_pa:{region}")
                raise ProviderTransientError(
                    "azure-speech",
                    "upstream_5xx",
                    20,
                    f"Azure Speech PA HTTP {resp.status_code}.",
                )
            if resp.status_code >= 400:
                if qm is not None and handle is not None:
                    await qm.commit_usage(handle.reservation_id, actual_units=0)
                    settled = True
                raise ProviderPolicyError(
                    "azure-speech",
                    "upstream_4xx",
                    f"Azure Speech PA rejected request with HTTP {resp.status_code}.",
                )

            self._breakers.record_success(f"azure_pa:{region}")
            try:
                parsed = _parse_azure_pa_response(
                    resp,
                    region=region,
                    stable_resource_key=stable_resource_key,
                    fallback_duration_ms=audio_meta.duration_ms or (est_seconds * 1000),
                    estimated_audio_seconds=est_seconds,
                )
            except ValueError:
                if qm is not None and handle is not None and not settled:
                    await qm.commit_usage(handle.reservation_id, actual_units=est_seconds)
                    settled = True
                raise
            if qm is not None and handle is not None:
                await qm.commit_usage(
                    handle.reservation_id,
                    actual_units=est_seconds,
                    provider_reported_units=parsed.provider_reported_audio_seconds,
                )
                settled = True
            return parsed
        finally:
            api_key = ""
            if qm is not None and handle is not None and not settled:
                await asyncio.shield(qm.reconcile_failure_or_crash(handle.reservation_id))


# Canonical alias matching both `12-PLAN.md` (`AzureSpeechShortPaAdapter`) and Phase C2 spec (`AzurePronunciationAdapter`)
AzureSpeechShortPaAdapter = AzurePronunciationAdapter


def _parse_azure_pa_response(
    resp: httpx.Response,
    *,
    region: str,
    stable_resource_key: str,
    fallback_duration_ms: int,
    estimated_audio_seconds: int,
) -> PronunciationAssessmentPayload:
    try:
        payload = resp.json()
    except ValueError as exc:
        raise ValueError("Azure Speech PA returned non-JSON HTTP 200 payload.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Azure Speech PA HTTP 200 payload is not a JSON object.")

    rec_status = payload.get("RecognitionStatus")
    if rec_status != "Success":
        raise ValueError(f"Azure Speech PA RecognitionStatus is {rec_status!r}, expected 'Success'.")

    dur_ticks = payload.get("Duration")
    reported_seconds: int | None = None
    if dur_ticks is not None:
        duration_ms = max(1, _ticks_100ns_to_ms(dur_ticks))
        reported_seconds = max(1, math.ceil(duration_ms / 1000.0))
    else:
        duration_ms = max(1, fallback_duration_ms)

    nbest = payload.get("NBest")
    if not isinstance(nbest, list) or not nbest or not isinstance(nbest[0], dict):
        raise ValueError("Azure Speech PA response missing NBest[0] assessment object.")
    top = nbest[0]
    pa_sub = top.get("PronunciationAssessment") if isinstance(top.get("PronunciationAssessment"), dict) else top

    accuracy = _require_finite_score_0_100(pa_sub.get("AccuracyScore"), "AccuracyScore")
    fluency = _require_finite_score_0_100(pa_sub.get("FluencyScore"), "FluencyScore")
    comp_raw = pa_sub.get("CompletenessScore")
    completeness = (
        _require_finite_score_0_100(comp_raw, "CompletenessScore")
        if comp_raw is not None
        else None
    )
    prosody_raw = pa_sub.get("ProsodyScore")
    prosody = _require_finite_score_0_100(prosody_raw, "ProsodyScore") if prosody_raw is not None else None
    pron_raw = pa_sub.get("PronScore")
    pron = _require_finite_score_0_100(pron_raw, "PronScore") if pron_raw is not None else None

    words_raw = top.get("Words")
    if not isinstance(words_raw, list) or len(words_raw) == 0:
        raise ValueError("Azure Speech PA response contains zero assessed words.")
    words: list[WordPronunciationScore] = []
    for idx, w in enumerate(words_raw):
        if not isinstance(w, dict):
            raise ValueError(f"Azure PA Words[{idx}] must be an object.")
        word_text = w.get("Word")
        if not isinstance(word_text, str) or "\x00" in word_text or not word_text.strip():
            raise ValueError(f"Azure PA Words[{idx}] missing non-empty 'Word'.")
        start_ms = _ticks_100ns_to_ms(w.get("Offset", 0))
        dur_w_ms = max(1, _ticks_100ns_to_ms(w.get("Duration", 10_000)))
        w_pa = w.get("PronunciationAssessment") if isinstance(w.get("PronunciationAssessment"), dict) else w
        w_acc = _require_finite_score_0_100(w_pa.get("AccuracyScore", accuracy), f"Words[{idx}].AccuracyScore")
        err_type = str(w_pa.get("ErrorType", "None")).strip() or "None"
        words.append(
            WordPronunciationScore(
                word=word_text.strip(),
                accuracy_score=w_acc,
                error_type=err_type,
                start_ms=start_ms,
                end_ms=start_ms + dur_w_ms,
            )
        )

    disp = payload.get("DisplayText") if payload.get("DisplayText") is not None else top.get("Display")
    recognized_text = disp.strip() if isinstance(disp, str) and "\x00" not in disp else ""
    if not recognized_text:
        raise ValueError("Azure Speech PA response missing non-empty recognized text.")

    return PronunciationAssessmentPayload(
        provider_id="azure-speech",
        region=region,
        stable_resource_key=stable_resource_key,
        recognized_text=recognized_text,
        duration_ms=duration_ms,
        accuracy_score=accuracy,
        fluency_score=fluency,
        completeness_score=completeness,
        prosody_score=prosody,
        pron_score=pron,
        words=tuple(words),
        estimated_audio_seconds=estimated_audio_seconds,
        provider_reported_audio_seconds=reported_seconds,
        guaranteed_pa=False,
    )


class FakeAzurePronunciationAdapter:
    """Deterministic offline fake Azure Pronunciation Assessment adapter (`synthetic_input; not an accuracy measurement`)."""

    provider_id = "fake_azure_pa"
    is_cloud = False
    requires_cloud_consent = False

    async def assess_short_audio(
        self,
        audio_bytes: bytes,
        *,
        content_type: str = "audio/wav",
        consent_cloud_audio: bool = False,
    ) -> PronunciationAssessmentPayload:
        meta = inspect_and_validate_audio_bytes(
            audio_bytes,
            content_type,
            min_duration_ms=100,
            max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
            require_azure_pa_format=True,
        )
        dur_ms = meta.duration_ms or 2000
        est_sec = _estimate_audio_seconds(duration_ms=dur_ms, byte_length=meta.byte_length)
        mid_ms = max(1, dur_ms // 2)
        return PronunciationAssessmentPayload(
            provider_id=self.provider_id,
            region="local-fixture",
            stable_resource_key="fixture:azure_pa",
            recognized_text=f"[{SYNTHETIC_SPEECH_DISCLAIMER}] Synthetic pronunciation fixture.",
            duration_ms=dur_ms,
            accuracy_score=82.0,
            fluency_score=80.0,
            completeness_score=95.0,
            prosody_score=None,
            pron_score=81.5,
            words=(
                WordPronunciationScore(
                    word="Synthetic",
                    accuracy_score=83.0,
                    error_type="None",
                    start_ms=0,
                    end_ms=mid_ms,
                ),
                WordPronunciationScore(
                    word="fixture",
                    accuracy_score=81.0,
                    error_type="None",
                    start_ms=mid_ms,
                    end_ms=dur_ms,
                ),
            ),
            estimated_audio_seconds=est_sec,
            provider_reported_audio_seconds=est_sec,
            guaranteed_pa=False,
        )
