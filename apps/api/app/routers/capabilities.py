"""Truthful feature and provider capabilities matrix (`GET /api/v1/capabilities`)."""
from __future__ import annotations

from fastapi import APIRouter

from app.deps import RateLimitDep, SettingsDep
from app.schemas import (
    CapabilitiesResponse,
    FeatureCapability,
    ProviderCapability,
)
from app.services.provider_policy import has_configured_cloud_provider

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def get_capabilities(
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> CapabilitiesResponse:
    has_live_text = has_configured_cloud_provider(settings) or bool(
        settings.enable_ollama_local and settings.ollama_model
    )

    # BE-TKT-006: Never report writing.task2.scoring as "ready" when every provider is unavailable!
    if has_live_text:
        t2_status = "ready"
        t2_reason = (
            "Writing Task 2 intake, blind rubric scoring, and 0-based Unicode code-point verifier active "
            "(mock mode requires CALIBRATION_VERSION; otherwise mock jobs defer honestly)."
        )
    elif settings.enable_deterministic_fixture_examiner:
        t2_status = "experimental"
        t2_reason = (
            "Explicit deterministic fixture examiner active for local loopback testing; "
            "no live cloud API keys configured."
        )
    else:
        t2_status = "unavailable"
        t2_reason = (
            "missing_credentials: submission/outbox pipeline is active, but no scoring provider is configured."
        )

    features = [
        FeatureCapability(
            id="auth.invitation_session",
            skill="platform",
            task=None,
            status="ready",
            reason="Invitation-only Argon2id cookie session + X-CSRF-Token protection active.",
            modes=[],
        ),
        FeatureCapability(
            id="writing.task2.scoring",
            skill="writing",
            task="task2",
            status=t2_status,
            reason=t2_reason,
            modes=["daily", "advanced", "mock"],
        ),
        FeatureCapability(
            id="writing.task1.scoring",
            skill="writing",
            task="task1",
            status="unavailable",
            reason="Schema-ready (TA/CC/LR/GRA) in sw-api-v1; feature-gated outside Writing Task 2 vertical.",
            modes=["daily", "advanced", "mock"],
        ),
        FeatureCapability(
            id="speaking.assessment",
            skill="speaking",
            task="speaking_full",
            status="unavailable",
            reason="Audio evidence & FC/LR/GRA/P schema defined; Speaking runtime is feature-gated in Milestone B2.",
            modes=["daily", "mock"],
        ),
        FeatureCapability(
            id="disputes.intake",
            skill="platform",
            task=None,
            status="ready",
            reason="Idempotent, owner-scoped dispute intake (self_report, human_same_submission, observable_error) active.",
            modes=[],
        ),
    ]

    if settings.gemini_api_key is None:
        gemini_status = "unavailable"
        gemini_reason = "missing_credentials: GEMINI_API_KEY is not configured in server environment."
    elif settings.gemini_tier.lower() == "free" and not settings.allow_training_tier_providers:
        gemini_status = "unavailable"
        gemini_reason = (
            "training_tier_blocked: Gemini free tier may train on prompts; blocked unless "
            "ALLOW_TRAINING_TIER_PROVIDERS=true or paid billing tier is configured."
        )
    else:
        gemini_status = "ready"
        gemini_reason = f"Configured with allowlisted model '{settings.gemini_model}' (tier={settings.gemini_tier})."

    providers: list[ProviderCapability] = [
        ProviderCapability(
            provider_id="groq",
            modality="text",
            status="ready" if settings.groq_api_key else "unavailable",
            reason=(
                f"Configured with model '{settings.groq_model}'."
                if settings.groq_api_key
                else "missing_credentials: GROQ_API_KEY is not configured in server environment."
            ),
            requires_cloud_consent=True,
            supports_byok=True,
        ),
        ProviderCapability(
            provider_id="gemini",
            modality="text",
            status=gemini_status,
            reason=gemini_reason,
            requires_cloud_consent=True,
            supports_byok=True,
        ),
        ProviderCapability(
            provider_id="openrouter",
            modality="text",
            status="ready" if settings.openrouter_api_key else "unavailable",
            reason=(
                f"Configured with `:free` model '{settings.openrouter_model}' and data_collection='deny'."
                if settings.openrouter_api_key
                else "missing_credentials: OPENROUTER_API_KEY is not configured in server environment."
            ),
            requires_cloud_consent=True,
            supports_byok=True,
        ),
        ProviderCapability(
            provider_id="azure-speech",
            modality="pronunciation",
            status="unavailable",
            reason=(
                "feature_gated: Speaking pipeline is feature-gated in Milestone B2."
                if settings.azure_speech_key
                else "missing_credentials: AZURE_SPEECH_KEY is not configured and Speaking pipeline is feature-gated."
            ),
            requires_cloud_consent=True,
            supports_byok=False,
        ),
        ProviderCapability(
            provider_id="claude",
            modality="text",
            status="ready" if (settings.enable_claude_provider and settings.claude_api_key) else "unavailable",
            reason=(
                "Configured."
                if (settings.enable_claude_provider and settings.claude_api_key)
                else "disabled_by_policy: ENABLE_CLAUDE_PROVIDER=false."
            ),
            requires_cloud_consent=True,
            supports_byok=False,
        ),
        ProviderCapability(
            provider_id="ollama_local",
            modality="text",
            status="ready" if (settings.enable_ollama_local and settings.ollama_model) else "unavailable",
            reason=(
                f"Local Ollama model '{settings.ollama_model}' enabled."
                if (settings.enable_ollama_local and settings.ollama_model)
                else "disabled_by_policy: ENABLE_OLLAMA_LOCAL=false (no local model pulled)."
            ),
            requires_cloud_consent=False,
            supports_byok=False,
        ),
    ]

    if settings.enable_deterministic_fixture_examiner:
        providers.insert(
            0,
            ProviderCapability(
                provider_id="deterministic-synthetic-stub",
                modality="text",
                status="experimental",
                reason="Explicit deterministic test/fixture examiner enabled; not a calibrated IELTS examiner.",
                requires_cloud_consent=False,
                supports_byok=False,
            ),
        )

    return CapabilitiesResponse(
        contract_version="sw-api-v1",
        features=features,
        providers=providers,
    )
