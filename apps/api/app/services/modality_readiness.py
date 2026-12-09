"""Shared static modality & BYOK vault readiness evaluators (`C20-CAPS-01`).

Ensures `/api/v2/capabilities`, BYOK vault endpoints, and `scripts/live_smoke.py` preflight
share the exact same allowlist and master-key decode checks as worker dispatch and vault instantiation.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from services.byok.vault import ByokError, decode_master_key_b64
from services.providers.speech_adapters import GROQ_WHISPER_FREE_ALLOWLIST


@dataclass(slots=True, frozen=True)
class ModalityReadinessDecision:
    ready: bool
    reason_code: str
    reason: str


def evaluate_groq_whisper_asr_readiness(
    settings: Settings,
    *,
    enforce_free_only: bool | None = None,
) -> ModalityReadinessDecision:
    """Evaluate Groq Whisper ASR static readiness matching `GroqWhisperAsrAdapter.__init__`."""
    free_only = (not settings.allow_paid_providers) if enforce_free_only is None else enforce_free_only
    if settings.groq_api_key is None:
        return ModalityReadinessDecision(
            ready=False,
            reason_code="missing_credentials",
            reason="missing_credentials: GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true required for cloud Whisper ASR.",
        )
    if free_only and not settings.groq_free_tier_verified:
        return ModalityReadinessDecision(
            ready=False,
            reason_code="unverified_free_tier",
            reason="unverified_free_tier: GROQ_FREE_TIER_VERIFIED=true is required under free-only policy for Groq Whisper ASR.",
        )
    if settings.groq_whisper_model not in GROQ_WHISPER_FREE_ALLOWLIST:
        return ModalityReadinessDecision(
            ready=False,
            reason_code="unallowlisted_model",
            reason=(
                f"unallowlisted_model: Groq ASR model '{settings.groq_whisper_model}' is not in "
                f"allowlist {sorted(GROQ_WHISPER_FREE_ALLOWLIST)}."
            ),
        )
    return ModalityReadinessDecision(
        ready=True,
        reason_code="ready",
        reason=(
            f"Groq Whisper ASR ('{settings.groq_whisper_model}', "
            f"{settings.groq_whisper_min_billed_seconds}s billing floor) ready when cloud_audio consent is granted."
        ),
    )


def evaluate_byok_vault_readiness(settings: Settings) -> ModalityReadinessDecision:
    """Evaluate BYOK vault master-key readiness using the exact same `decode_master_key_b64` check as vault instantiation."""
    if settings.byok_master_key_b64 is None:
        return ModalityReadinessDecision(
            ready=False,
            reason_code="byok_master_key_missing",
            reason="byok_master_key_missing: BYOK_MASTER_KEY_B64 is not configured on this server.",
        )
    try:
        decode_master_key_b64(settings.byok_master_key_b64.get_secret_value())
    except ByokError as exc:
        return ModalityReadinessDecision(
            ready=False,
            reason_code=exc.code,
            reason=f"{exc.code}: {exc.message}",
        )
    return ModalityReadinessDecision(
        ready=True,
        reason_code="ready_for_vault_encryption",
        reason=(
            "Personal Azure Speech F0 BYOK vault active "
            "(live outbound PA requires Azure Portal F0 tier verification + cloud_audio consent)."
        ),
    )


def evaluate_writing_prompt_ocr_readiness(settings: Settings) -> ModalityReadinessDecision:
    """Honest prompt-text OCR readiness gate (`Campaign 22A`: `OCR_AUTO=UNAVAILABLE`)."""
    del settings
    return ModalityReadinessDecision(
        ready=False,
        reason_code="ocr_auto_unavailable",
        reason=(
            "OCR_AUTO=UNAVAILABLE: automated prompt-text OCR from uploaded images is not available; "
            "paste or transcribe the prompt text manually (and optionally attach a chart/diagram image "
            "via POST /api/v2/writing/visual-assets)."
        ),
    )
