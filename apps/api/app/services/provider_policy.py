"""Authoritative provider readiness, free-only tier verification, dual-family selection, and consent policy registry.

Shared across:
- `GET /api/v1/capabilities` (`apps/api/app/routers/capabilities.py`)
- `POST /api/v1/submissions` (`apps/api/app/routers/submissions.py`)
- `build_examiner_resolver` & `build_dual_examiner_resolvers` (`apps/api/app/main.py`)
- `sw-bench` (`services/benchmark/cli.py`)

Consent Revocation Authority Note (`FE-001` / `sw-api-v1` handoff):
- `User` in `sw-api-v1` has no server-side persisted account-wide cloud-consent revocation column
  (the FE Settings default-consent toggle in `FE-001` is browser-local state).
- Backend enforces strict per-submission `Submission.consent_cloud_text` + server free-only/tier-verification
  policy gates at both intake and outbound resolver boundaries (`0` cloud calls whenever `consent_cloud_text=False`,
  free tier is unverified, model ID is retired/paid, or adapter is disabled). Any cross-device account-level
  consent preference or revocation requires a future `sw-api-v2` user-preference schema addition.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import httpx

from app.config import Settings
from services.providers.adapters import (
    GEMINI_ACTIVE_ALLOWLIST,
    GEMINI_DEPRECATED_MODELS,
    GROQ_TEXT_ALLOWLIST,
    OPENROUTER_FREE_ALLOWLIST,
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
)
from services.providers.base import (
    ExaminerPort,
    ProviderMissingCredentialsError,
    ProviderPolicyError,
    infer_provider_model_family,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.providers.fixture_examiner import DeterministicFixtureExaminer

CLOUD_PROVIDER_IDS: frozenset[str] = frozenset({"groq", "gemini", "openrouter", "claude"})
KNOWN_PROVIDER_IDS: frozenset[str] = frozenset(
    {"groq", "gemini", "openrouter", "claude", "ollama_local", "deterministic-synthetic-stub"}
)
CLOUD_TEXT_PRIORITY_ORDER: tuple[str, ...] = ("groq", "openrouter", "gemini", "claude")

CONSENT_AUTHORITY_NOTE = (
    "User table has no server-persisted global cloud-consent toggle in sw-api-v1 (FE Settings toggle is browser-local); "
    "BE enforces immutable per-submission consent_cloud_text plus server free-only/tier-verification gates."
)


@dataclass(slots=True, frozen=True)
class ProviderPolicyDecision:
    provider_id: str
    modality: Literal["text", "audio_asr", "pronunciation"]
    status: Literal["ready", "unavailable", "experimental"]
    reason_code: str
    reason: str
    requires_cloud_consent: bool
    supports_byok: bool
    is_cloud: bool
    is_fixture: bool
    is_paid: bool
    model_id: str | None
    model_family: str
    eligible_for_dual_family: bool


def evaluate_provider_policy(provider_id: str, settings: Settings) -> ProviderPolicyDecision:
    """Single source of truth for `/api/v1/capabilities`, `build_examiner_resolver`, and `sw-bench` (`BE-011`)."""
    if provider_id == "deterministic-synthetic-stub":
        if settings.enable_deterministic_fixture_examiner:
            return ProviderPolicyDecision(
                provider_id="deterministic-synthetic-stub",
                modality="text",
                status="experimental",
                reason_code="experimental_fixture",
                reason="Explicit deterministic test/fixture examiner enabled; not a calibrated IELTS examiner.",
                requires_cloud_consent=False,
                supports_byok=False,
                is_cloud=False,
                is_fixture=True,
                is_paid=False,
                model_id="deterministic-synthetic-stub-v1",
                model_family="fixture",
                eligible_for_dual_family=False,
            )
        return ProviderPolicyDecision(
            provider_id="deterministic-synthetic-stub",
            modality="text",
            status="unavailable",
            reason_code="missing_credentials",
            reason="disabled_by_policy: ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false.",
            requires_cloud_consent=False,
            supports_byok=False,
            is_cloud=False,
            is_fixture=True,
            is_paid=False,
            model_id="deterministic-synthetic-stub-v1",
            model_family="fixture",
            eligible_for_dual_family=False,
        )

    if provider_id == "groq":
        fam = infer_provider_model_family(settings.groq_model, provider_id="groq")
        if settings.groq_api_key is None:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="text",
                status="unavailable",
                reason_code="missing_credentials",
                reason="missing_credentials: GROQ_API_KEY is not configured in server environment.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.groq_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if settings.groq_model not in GROQ_TEXT_ALLOWLIST:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="text",
                status="unavailable",
                reason_code="unallowlisted_model",
                reason=f"unallowlisted_model: Groq model '{settings.groq_model}' is not in the server allowlist.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.groq_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if not settings.allow_paid_providers:
            if settings.groq_model not in settings.groq_free_tier_model_allowlist:
                return ProviderPolicyDecision(
                    provider_id="groq",
                    modality="text",
                    status="unavailable",
                    reason_code="retired_free_tier_model",
                    reason=(
                        f"retired_free_tier_model: Groq model '{settings.groq_model}' is not in active "
                        "GROQ_FREE_TIER_MODEL_ALLOWLIST; select an active free-allowlisted model with GROQ_FREE_TIER_VERIFIED=true."
                    ),
                    requires_cloud_consent=True,
                    supports_byok=False,
                    is_cloud=True,
                    is_fixture=False,
                    is_paid=True,
                    model_id=settings.groq_model,
                    model_family=fam,
                    eligible_for_dual_family=False,
                )
            if not settings.groq_free_tier_verified:
                return ProviderPolicyDecision(
                    provider_id="groq",
                    modality="text",
                    status="unavailable",
                    reason_code="unverified_free_tier",
                    reason=(
                        "unverified_free_tier: GROQ_FREE_TIER_VERIFIED=true is required under free-only policy "
                        "to prevent accidental spend on a Pay-As-You-Go Groq organization."
                    ),
                    requires_cloud_consent=True,
                    supports_byok=False,
                    is_cloud=True,
                    is_fixture=False,
                    is_paid=False,
                    model_id=settings.groq_model,
                    model_family=fam,
                    eligible_for_dual_family=False,
                )
        return ProviderPolicyDecision(
            provider_id="groq",
            modality="text",
            status="ready",
            reason_code="ready",
            reason=f"Configured with verified model '{settings.groq_model}' (family={fam}).",
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=settings.allow_paid_providers,
            model_id=settings.groq_model,
            model_family=fam,
            eligible_for_dual_family=(fam not in {"unknown", "fixture"}),
        )

    if provider_id == "gemini":
        tier = settings.gemini_tier.lower().strip()
        fam = infer_provider_model_family(settings.gemini_model, provider_id="gemini")
        if settings.gemini_api_key is None:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="missing_credentials",
                reason="missing_credentials: GEMINI_API_KEY is not configured in server environment.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=(tier == "paid"),
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        effective_gem_allow = GEMINI_ACTIVE_ALLOWLIST | settings.gemini_model_allowlist
        if settings.gemini_model in GEMINI_DEPRECATED_MODELS or settings.gemini_model not in effective_gem_allow:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="deprecated_or_unallowlisted_model",
                reason=(
                    f"deprecated_or_unallowlisted_model: Gemini model '{settings.gemini_model}' is deprecated "
                    "or outside the Dec 2026 allowlist."
                ),
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=(tier == "paid"),
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if tier not in {"free", "paid"}:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="unverified_provider_tier",
                reason=f"unverified_provider_tier: Unknown GEMINI_TIER '{settings.gemini_tier}'.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if tier == "paid" and not settings.allow_paid_providers:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="paid_tier_blocked_by_free_only_policy",
                reason="paid_tier_blocked_by_free_only_policy: Paid Gemini billing tier is blocked by default free-only policy.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=True,
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if tier == "free" and not settings.allow_training_tier_providers:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="training_tier_blocked",
                reason=(
                    "training_tier_blocked: Gemini free tier may train on prompts; blocked unless "
                    "ALLOW_TRAINING_TIER_PROVIDERS=true and GEMINI_TIER_VERIFIED=true."
                ),
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if not settings.gemini_tier_verified:
            return ProviderPolicyDecision(
                provider_id="gemini",
                modality="text",
                status="unavailable",
                reason_code="unverified_provider_tier",
                reason=(
                    "unverified_provider_tier: GEMINI_TIER is a local config label; GEMINI_TIER_VERIFIED=true is "
                    "required to confirm project billing/tier status before dispatch."
                ),
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=(tier == "paid"),
                model_id=settings.gemini_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        return ProviderPolicyDecision(
            provider_id="gemini",
            modality="text",
            status="ready",
            reason_code="ready",
            reason=f"Configured with verified allowlisted model '{settings.gemini_model}' (tier={tier}, family={fam}).",
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=(tier == "paid"),
            model_id=settings.gemini_model,
            model_family=fam,
            eligible_for_dual_family=(fam not in {"unknown", "fixture"}),
        )

    if provider_id == "openrouter":
        fam = infer_provider_model_family(settings.openrouter_model, provider_id="openrouter")
        if settings.openrouter_api_key is None:
            return ProviderPolicyDecision(
                provider_id="openrouter",
                modality="text",
                status="unavailable",
                reason_code="missing_credentials",
                reason="missing_credentials: OPENROUTER_API_KEY is not configured in server environment.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.openrouter_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        if not (settings.openrouter_model == "openrouter/free" or settings.openrouter_model.endswith(":free")):
            return ProviderPolicyDecision(
                provider_id="openrouter",
                modality="text",
                status="unavailable",
                reason_code="paid_model_disallowed_in_free_adapter",
                reason=(
                    f"paid_model_disallowed_in_free_adapter: OpenRouter model '{settings.openrouter_model}' "
                    "is not a ':free' endpoint; paid models are blocked."
                ),
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=True,
                model_id=settings.openrouter_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        effective_or_allow = OPENROUTER_FREE_ALLOWLIST | settings.openrouter_free_model_allowlist
        if settings.openrouter_model not in effective_or_allow:
            return ProviderPolicyDecision(
                provider_id="openrouter",
                modality="text",
                status="unavailable",
                reason_code="unallowlisted_free_model",
                reason=(
                    f"unallowlisted_free_model: OpenRouter model '{settings.openrouter_model}' is not in "
                    "the verified Dec 2026 free allowlist."
                ),
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=settings.openrouter_model,
                model_family=fam,
                eligible_for_dual_family=False,
            )
        pinned_distinct = fam not in {"unknown", "fixture"} and settings.openrouter_model != "openrouter/free"
        return ProviderPolicyDecision(
            provider_id="openrouter",
            modality="text",
            status="ready",
            reason_code="ready",
            reason=(
                f"Configured with `:free` model '{settings.openrouter_model}' (family={fam}) "
                "and data_collection='deny', allow_fallbacks=false."
            ),
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=False,
            model_id=settings.openrouter_model,
            model_family=fam,
            eligible_for_dual_family=pinned_distinct,
        )

    if provider_id == "azure-speech":
        has_key = settings.azure_speech_key is not None
        return ProviderPolicyDecision(
            provider_id="azure-speech",
            modality="pronunciation",
            status="unavailable",
            reason_code="feature_gated" if has_key else "missing_credentials",
            reason=(
                "feature_gated: Speaking pipeline is feature-gated in Milestone B2 (BYOK vault stores F0 metadata only)."
                if has_key
                else "missing_credentials: AZURE_SPEECH_KEY is not configured and Speaking pipeline is feature-gated."
            ),
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=False,
            model_id=None,
            model_family="unknown",
            eligible_for_dual_family=False,
        )

    if provider_id == "claude":
        if not settings.allow_paid_providers:
            if settings.enable_claude_provider or settings.claude_api_key is not None:
                return ProviderPolicyDecision(
                    provider_id="claude",
                    modality="text",
                    status="unavailable",
                    reason_code="paid_provider_blocked_by_free_only_policy",
                    reason=(
                        "paid_provider_blocked_by_free_only_policy: Claude is a paid API and is blocked by "
                        "the default free-only policy (0 outbound calls)."
                    ),
                    requires_cloud_consent=True,
                    supports_byok=False,
                    is_cloud=True,
                    is_fixture=False,
                    is_paid=True,
                    model_id=None,
                    model_family="anthropic",
                    eligible_for_dual_family=False,
                )
        return ProviderPolicyDecision(
            provider_id="claude",
            modality="text",
            status="unavailable",
            reason_code="disabled_by_policy",
            reason="disabled_by_policy: Claude runtime adapter is disabled in this milestone.",
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=True,
            model_id=None,
            model_family="anthropic",
            eligible_for_dual_family=False,
        )

    if provider_id == "ollama_local":
        return ProviderPolicyDecision(
            provider_id="ollama_local",
            modality="text",
            status="unavailable",
            reason_code="disabled_by_policy",
            reason=(
                "disabled_by_policy: Local Ollama dispatch adapter is not enabled in this milestone."
                if (settings.enable_ollama_local and settings.ollama_model)
                else "disabled_by_policy: ENABLE_OLLAMA_LOCAL=false (no local model pulled)."
            ),
            requires_cloud_consent=False,
            supports_byok=False,
            is_cloud=False,
            is_fixture=False,
            is_paid=False,
            model_id=settings.ollama_model,
            model_family=infer_provider_model_family(settings.ollama_model, provider_id="ollama_local"),
            eligible_for_dual_family=False,
        )

    return ProviderPolicyDecision(
        provider_id=provider_id,
        modality="text",
        status="unavailable",
        reason_code="provider_not_allowed",
        reason=f"provider_not_allowed: Provider '{provider_id}' is not in the server allowlist.",
        requires_cloud_consent=True,
        supports_byok=False,
        is_cloud=True,
        is_fixture=False,
        is_paid=False,
        model_id=None,
        model_family="unknown",
        eligible_for_dual_family=False,
    )


def list_provider_policies(settings: Settings) -> list[ProviderPolicyDecision]:
    ordered_ids = ("groq", "gemini", "openrouter", "azure-speech", "claude", "ollama_local")
    decisions = [evaluate_provider_policy(pid, settings) for pid in ordered_ids]
    if settings.enable_deterministic_fixture_examiner:
        decisions.insert(0, evaluate_provider_policy("deterministic-synthetic-stub", settings))
    return decisions


def list_ready_cloud_text_providers(settings: Settings) -> list[ProviderPolicyDecision]:
    return [
        d
        for pid in CLOUD_TEXT_PRIORITY_ORDER
        if (d := evaluate_provider_policy(pid, settings)).status == "ready" and d.modality == "text"
    ]


def select_distinct_family_providers(settings: Settings) -> list[ProviderPolicyDecision]:
    """Return ready non-fixture providers deduplicated by canonical verified `model_family` (`BE-002`)."""
    selected: list[ProviderPolicyDecision] = []
    seen_families: set[str] = set()
    for decision in list_ready_cloud_text_providers(settings):
        if not decision.eligible_for_dual_family:
            continue
        if decision.model_family in seen_families:
            continue
        seen_families.add(decision.model_family)
        selected.append(decision)
    return selected


def has_distinct_dual_examiner_families(settings: Settings) -> bool:
    return len(select_distinct_family_providers(settings)) >= 2


def is_mock_calibration_verified(settings: Settings) -> bool:
    """Delegate to `services.scoring.calibration.has_verified_mock_calibration` when present; fail-closed otherwise (`BE-001`)."""
    if not settings.calibration_version:
        return False
    distinct = select_distinct_family_providers(settings)
    if len(distinct) < 2:
        return False
    try:
        from services.scoring.calibration import has_verified_mock_calibration  # type: ignore[import-not-found]
    except ImportError:
        return False
    p0, p1 = distinct[0], distinct[1]
    try:
        return bool(
            has_verified_mock_calibration(
                settings.calibration_version,
                model_id=f"{p0.provider_id}:{p0.model_id}",
                secondary_model_id=f"{p1.provider_id}:{p1.model_id}",
                provider_id=p0.provider_id,
                secondary_provider_id=p1.provider_id,
                is_fixture=p0.is_fixture,
                secondary_is_fixture=p1.is_fixture,
            )
        )
    except TypeError:
        return bool(has_verified_mock_calibration(settings.calibration_version))


def is_task2_daily_mode_ready(settings: Settings) -> bool:
    return has_ready_text_provider(settings) or bool(settings.enable_deterministic_fixture_examiner)


def is_task2_advanced_mode_ready(settings: Settings) -> bool:
    return has_distinct_dual_examiner_families(settings)


def is_task2_mock_mode_ready(settings: Settings) -> bool:
    return is_mock_calibration_verified(settings) and has_distinct_dual_examiner_families(settings)


def list_task2_ready_modes(settings: Settings) -> list[Literal["daily", "advanced", "mock"]]:
    modes: list[Literal["daily", "advanced", "mock"]] = []
    if is_task2_daily_mode_ready(settings):
        modes.append("daily")
    if is_task2_advanced_mode_ready(settings):
        modes.append("advanced")
    if is_task2_mock_mode_ready(settings):
        modes.append("mock")
    return modes


def is_task1_local_vertical_ready(settings: Settings) -> bool:
    """Opt-in local fixture Writing Task 1 vertical (`BE-12-023`, `OPS-001`).

    Requires BOTH `ENABLE_WRITING_TASK1_LOCAL_VERTICAL=true` and `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`.
    Live/cloud, Advanced, and Mock Task 1 stay closed until multimodal chart contract and Task 1 calibration exist.
    """
    return bool(
        settings.enable_writing_task1_local_vertical
        and settings.enable_deterministic_fixture_examiner
    )


def list_task1_ready_modes(settings: Settings) -> list[Literal["daily", "advanced", "mock"]]:
    if is_task1_local_vertical_ready(settings):
        return ["daily"]
    return []


def has_configured_cloud_provider(settings: Settings) -> bool:
    """True when any cloud LLM API key is configured in server settings (`BE-TKT-003` upfront consent gate)."""
    return any(
        (
            settings.groq_api_key is not None,
            settings.openrouter_api_key is not None,
            settings.gemini_api_key is not None,
            settings.enable_claude_provider and settings.claude_api_key is not None,
        )
    )


def has_ready_text_provider(settings: Settings) -> bool:
    return len(list_ready_cloud_text_providers(settings)) > 0


def has_enabled_non_cloud_provider(settings: Settings) -> bool:
    return bool(settings.enable_deterministic_fixture_examiner)


def first_cloud_policy_block_decision(settings: Settings) -> ProviderPolicyDecision | None:
    """When credentials exist for a cloud provider that failed policy/tier checks, return that specific decision."""
    key_present = {
        "groq": settings.groq_api_key is not None,
        "openrouter": settings.openrouter_api_key is not None,
        "gemini": settings.gemini_api_key is not None,
        "claude": bool(settings.enable_claude_provider or settings.claude_api_key is not None),
    }
    for pid in CLOUD_TEXT_PRIORITY_ORDER:
        if key_present.get(pid):
            decision = evaluate_provider_policy(pid, settings)
            if decision.status != "ready":
                return decision
    return None


def instantiate_verified_examiner(
    provider_id: str,
    settings: Settings,
    *,
    breakers: CircuitBreakerRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ExaminerPort:
    cb = breakers or CircuitBreakerRegistry()
    decision = evaluate_provider_policy(provider_id, settings)

    if provider_id == "deterministic-synthetic-stub":
        if not settings.enable_deterministic_fixture_examiner:
            raise ProviderMissingCredentialsError("deterministic-synthetic-stub")
        return DeterministicFixtureExaminer()

    if provider_id not in KNOWN_PROVIDER_IDS:
        raise ProviderMissingCredentialsError(provider_id)

    if decision.status != "ready":
        if decision.reason_code == "missing_credentials":
            raise ProviderMissingCredentialsError(provider_id)
        raise ProviderPolicyError(provider_id, decision.reason_code, decision.reason)

    if provider_id == "groq":
        return GroqAdapter(
            api_key_getter=lambda: settings.groq_api_key.get_secret_value() if settings.groq_api_key else None,
            model=settings.groq_model,
            enforce_free_only=not settings.allow_paid_providers,
            free_tier_verified=settings.groq_free_tier_verified,
            free_tier_allowlist=settings.groq_free_tier_model_allowlist,
            breakers=cb,
            transport=transport,
        )
    if provider_id == "gemini":
        return GeminiAdapter(
            api_key_getter=lambda: settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None,
            model=settings.gemini_model,
            tier=settings.gemini_tier,
            allow_training_tier=settings.allow_training_tier_providers,
            allow_paid_tier=settings.allow_paid_providers,
            tier_verified=settings.gemini_tier_verified,
            breakers=cb,
            transport=transport,
        )
    if provider_id == "openrouter":
        return OpenRouterAdapter(
            api_key_getter=lambda: (
                settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else None
            ),
            model=settings.openrouter_model,
            breakers=cb,
            transport=transport,
        )
    raise ProviderPolicyError(provider_id, decision.reason_code, decision.reason)


def build_examiner_resolver(
    settings: Settings,
    *,
    breakers: CircuitBreakerRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Callable[..., ExaminerPort]:
    cb = breakers or CircuitBreakerRegistry()

    def _resolve(
        provider_id: str | None,
        *,
        consent_cloud_text: bool = False,
        mode: str = "daily",
        task: str = "task2",
        api_version: str = "v1",
    ) -> ExaminerPort:
        if task == "task1" and api_version != "v2":
            if not settings.enable_writing_task1_local_vertical:
                raise ProviderPolicyError(
                    "writing.task1",
                    "task_feature_gated",
                    "Writing Task 1 is feature-gated (ENABLE_WRITING_TASK1_LOCAL_VERTICAL=false).",
                )
            if not settings.enable_deterministic_fixture_examiner:
                raise ProviderMissingCredentialsError("deterministic-synthetic-stub")
            if mode != "daily":
                raise ProviderPolicyError(
                    "writing.task1",
                    "task_feature_gated",
                    f"Writing Task 1 local vertical supports only mode='daily', not '{mode}'.",
                )
            if provider_id is not None and provider_id != "deterministic-synthetic-stub":
                raise ProviderPolicyError(
                    provider_id,
                    "provider_not_allowed",
                    f"Writing Task 1 local vertical executes strictly on 'deterministic-synthetic-stub' (0 cloud calls); provider '{provider_id}' is not permitted.",
                )
            return instantiate_verified_examiner(
                "deterministic-synthetic-stub",
                settings,
                breakers=cb,
                transport=transport,
            )

        if mode in {"advanced", "mock"}:
            if not has_distinct_dual_examiner_families(settings):
                raise ProviderPolicyError(
                    "dual_examiner",
                    "dual_examiner_family_unavailable",
                    f"Mode '{mode}' requires at least two ready cloud providers from distinct verified model families.",
                )
            if not consent_cloud_text:
                raise ProviderPolicyError(
                    "dual_examiner",
                    "consent_required",
                    f"Cloud consent is required before resolving dual-family cloud providers for '{mode}' mode.",
                )

        chosen = provider_id
        if chosen is None:
            if mode in {"advanced", "mock"}:
                chosen = select_distinct_family_providers(settings)[0].provider_id
            elif consent_cloud_text:
                ready_cloud = list_ready_cloud_text_providers(settings)
                if ready_cloud:
                    chosen = ready_cloud[0].provider_id
                elif settings.enable_deterministic_fixture_examiner:
                    chosen = "deterministic-synthetic-stub"
                else:
                    blocked = first_cloud_policy_block_decision(settings)
                    if blocked is not None:
                        raise ProviderPolicyError(blocked.provider_id, blocked.reason_code, blocked.reason)
                    raise ProviderMissingCredentialsError("default")
            else:
                # BE-TKT-003: Never select a cloud provider when consent_cloud_text is False!
                if settings.enable_deterministic_fixture_examiner:
                    chosen = "deterministic-synthetic-stub"
                elif has_configured_cloud_provider(settings):
                    raise ProviderPolicyError(
                        "default",
                        "consent_required",
                        "consent.cloud_text=true is required because only cloud LLM providers are configured.",
                    )
                else:
                    raise ProviderMissingCredentialsError("default")

        if chosen == "deterministic-synthetic-stub" and mode in {"advanced", "mock"}:
            raise ProviderPolicyError(
                chosen,
                "dual_examiner_family_unavailable",
                f"Deterministic local fixture examiner is permitted only in 'daily' mode, not '{mode}'.",
            )

        if chosen in CLOUD_PROVIDER_IDS and not consent_cloud_text:
            raise ProviderPolicyError(
                chosen,
                "consent_required",
                f"Cloud consent is required before resolving cloud provider '{chosen}'.",
            )

        examiner = instantiate_verified_examiner(
            chosen,
            settings,
            breakers=cb,
            transport=transport,
        )
        if mode in {"advanced", "mock"}:
            decision = evaluate_provider_policy(chosen, settings)
            if not decision.eligible_for_dual_family:
                reason_code = (
                    "unpinned_or_non_independent_model"
                    if mode == "mock"
                    else "dual_examiner_family_unavailable"
                )
                raise ProviderPolicyError(
                    chosen,
                    reason_code,
                    f"Provider '{chosen}' model '{decision.model_id}' is not eligible for '{mode}' mode.",
                )
        return examiner

    _resolve.enable_writing_task1_local_vertical = is_task1_local_vertical_ready(settings)  # type: ignore[attr-defined]
    return _resolve


def build_dual_examiner_resolvers(
    settings: Settings,
    *,
    breakers: CircuitBreakerRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[Callable[..., ExaminerPort], Callable[..., ExaminerPort | None], Callable[..., ExaminerPort | None] | None]:
    """Build `(primary_resolver, secondary_resolver, tie_breaker_resolver)` enforcing distinct verified model families (`BE-002`, `BE-RR-002`)."""
    cb = breakers or CircuitBreakerRegistry()
    primary_resolver = build_examiner_resolver(settings, breakers=cb, transport=transport)
    distinct_pool = select_distinct_family_providers(settings)

    def _resolve_primary_family(
        provider_id: str | None,
        *,
        consent_cloud_text: bool,
        mode: str = "advanced",
    ) -> ExaminerPort:
        primary = primary_resolver(provider_id, consent_cloud_text=consent_cloud_text, mode=mode)
        p_fam = str(getattr(primary, "model_family", "unknown"))
        p_fix = bool(getattr(primary, "is_fixture", False))
        if p_fix or p_fam in {"unknown", "fixture"}:
            raise ProviderPolicyError(
                primary.provider_id,
                "dual_examiner_family_unavailable",
                f"Primary examiner '{primary.provider_id}' (family='{p_fam}') cannot anchor dual-family cross-scoring.",
            )
        return primary

    def _secondary_resolver(
        provider_id: str | None,
        *,
        consent_cloud_text: bool = False,
        mode: str = "advanced",
        task: str = "task2",
        api_version: str = "v1",
    ) -> ExaminerPort | None:
        if task == "task1" and api_version != "v2":
            return None
        if mode == "daily":
            if not settings.enable_dual_examiner or not consent_cloud_text:
                return None
            primary = primary_resolver(provider_id, consent_cloud_text=consent_cloud_text, mode="daily")
            p_fam = str(getattr(primary, "model_family", "unknown"))
            p_fix = bool(getattr(primary, "is_fixture", False))
            if p_fix or p_fam in {"unknown", "fixture"}:
                return None
            for candidate in select_distinct_family_providers(settings):
                if candidate.model_family != p_fam:
                    return instantiate_verified_examiner(
                        candidate.provider_id,
                        settings,
                        breakers=cb,
                        transport=transport,
                    )
            return None

        if not consent_cloud_text:
            if not has_distinct_dual_examiner_families(settings):
                raise ProviderPolicyError(
                    "dual_examiner",
                    "dual_examiner_family_unavailable",
                    f"Mode '{mode}' requires two ready cloud providers from distinct verified model families.",
                )
            raise ProviderPolicyError(
                "dual_examiner",
                "consent_required",
                "Cloud consent is required for independent multi-family cloud cross-scoring.",
            )
        primary = _resolve_primary_family(provider_id, consent_cloud_text=consent_cloud_text, mode="daily")
        primary_fam = str(getattr(primary, "model_family", "unknown"))
        for candidate in select_distinct_family_providers(settings):
            if candidate.model_family != primary_fam:
                return instantiate_verified_examiner(
                    candidate.provider_id,
                    settings,
                    breakers=cb,
                    transport=transport,
                )
        raise ProviderPolicyError(
            "dual_examiner",
            "dual_examiner_family_unavailable",
            f"No ready secondary examiner from a verified model family distinct from '{primary_fam}'.",
        )

    def _tie_breaker_resolver(
        provider_id: str | None,
        *,
        consent_cloud_text: bool = False,
        mode: str = "advanced",
        task: str = "task2",
        api_version: str = "v1",
    ) -> ExaminerPort | None:
        if task == "task1" and api_version != "v2":
            return None
        if mode == "daily":
            if not settings.enable_dual_examiner or not consent_cloud_text:
                return None
            secondary_daily = _secondary_resolver(
                provider_id,
                consent_cloud_text=consent_cloud_text,
                mode="daily",
            )
            if secondary_daily is None:
                return None
            primary_daily = primary_resolver(provider_id, consent_cloud_text=consent_cloud_text, mode="daily")
            used_daily = {
                str(getattr(primary_daily, "model_family", "unknown")),
                str(getattr(secondary_daily, "model_family", "unknown")),
            }
            for candidate in select_distinct_family_providers(settings):
                if candidate.model_family not in used_daily:
                    return instantiate_verified_examiner(
                        candidate.provider_id,
                        settings,
                        breakers=cb,
                        transport=transport,
                    )
            return None

        if not consent_cloud_text:
            raise ProviderPolicyError(
                "dual_examiner",
                "consent_required",
                "Cloud consent is required for tie-breaker cloud cross-scoring.",
            )
        primary = _resolve_primary_family(provider_id, consent_cloud_text=consent_cloud_text, mode="daily")
        secondary = _secondary_resolver(provider_id, consent_cloud_text=consent_cloud_text, mode=mode)
        assert secondary is not None
        used_families = {
            str(getattr(primary, "model_family", "unknown")),
            str(getattr(secondary, "model_family", "unknown")),
        }
        for candidate in select_distinct_family_providers(settings):
            if candidate.model_family not in used_families:
                return instantiate_verified_examiner(
                    candidate.provider_id,
                    settings,
                    breakers=cb,
                    transport=transport,
                )
        raise ProviderPolicyError(
            "dual_examiner",
            "dual_examiner_family_unavailable",
            "No third distinct verified model family is available for tie-breaker adjudication.",
        )

    tie_breaker = _tie_breaker_resolver if len(distinct_pool) >= 3 else None
    return primary_resolver, _secondary_resolver, tie_breaker


def evaluate_audio_provider_policy(
    provider_id: str,
    settings: Settings,
    *,
    consent_cloud_audio: bool,
    asr_model: str = "whisper-large-v3-turbo",
    has_owner_byok: bool = False,
) -> ProviderPolicyDecision:
    """Internal audio/speech consent & free-only policy gate separate from `consent_cloud_text` (`BE-12-020`).

    Note: Public `/api/v1/capabilities` keeps `speaking.assessment` and `azure-speech` `status="unavailable"`
    under frozen `sw-api-v1`. This helper governs internal `speech_adapters` foundation dispatch.
    """
    if provider_id == "local_cpu_asr":
        return ProviderPolicyDecision(
            provider_id="local_cpu_asr",
            modality="audio_asr",
            status="unavailable",
            reason_code="local_asr_runtime_not_installed",
            reason="local_asr_runtime_not_installed: Optional CPU-first local ASR runtime is not installed (0 model downloads).",
            requires_cloud_consent=False,
            supports_byok=False,
            is_cloud=False,
            is_fixture=False,
            is_paid=False,
            model_id=None,
            model_family="unknown",
            eligible_for_dual_family=False,
        )

    if provider_id == "groq":
        allowed_asr = {"whisper-large-v3-turbo", "whisper-large-v3"}
        if not consent_cloud_audio:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="audio_asr",
                status="unavailable",
                reason_code="audio_consent_required",
                reason="audio_consent_required: Explicit cloud audio consent is required before sending audio to Groq Whisper ASR.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=asr_model,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        if settings.groq_api_key is None:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="audio_asr",
                status="unavailable",
                reason_code="missing_credentials",
                reason="missing_credentials: GROQ_API_KEY is not configured.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=asr_model,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        if asr_model not in allowed_asr:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="audio_asr",
                status="unavailable",
                reason_code="unallowlisted_model",
                reason=f"unallowlisted_model: Groq ASR model '{asr_model}' is not allowlisted.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=asr_model,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        if not settings.allow_paid_providers and not settings.groq_free_tier_verified:
            return ProviderPolicyDecision(
                provider_id="groq",
                modality="audio_asr",
                status="unavailable",
                reason_code="unverified_free_tier",
                reason="unverified_free_tier: GROQ_FREE_TIER_VERIFIED=true is required under free-only policy.",
                requires_cloud_consent=True,
                supports_byok=False,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=asr_model,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        return ProviderPolicyDecision(
            provider_id="groq",
            modality="audio_asr",
            status="ready",
            reason_code="ready",
            reason=f"Groq Whisper ASR ready with model '{asr_model}' and cloud audio consent.",
            requires_cloud_consent=True,
            supports_byok=False,
            is_cloud=True,
            is_fixture=False,
            is_paid=settings.allow_paid_providers,
            model_id=asr_model,
            model_family="unknown",
            eligible_for_dual_family=False,
        )

    if provider_id in {"azure-speech", "azure_speech"}:
        if not consent_cloud_audio:
            return ProviderPolicyDecision(
                provider_id="azure-speech",
                modality="pronunciation",
                status="unavailable",
                reason_code="audio_consent_required",
                reason="audio_consent_required: Explicit cloud audio consent is required before sending audio to Azure Speech PA.",
                requires_cloud_consent=True,
                supports_byok=True,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=None,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        if not has_owner_byok and settings.azure_speech_key is None:
            return ProviderPolicyDecision(
                provider_id="azure-speech",
                modality="pronunciation",
                status="unavailable",
                reason_code="missing_credentials",
                reason="missing_credentials: No active owner Azure Speech BYOK connection or server key.",
                requires_cloud_consent=True,
                supports_byok=True,
                is_cloud=True,
                is_fixture=False,
                is_paid=False,
                model_id=None,
                model_family="unknown",
                eligible_for_dual_family=False,
            )
        return ProviderPolicyDecision(
            provider_id="azure-speech",
            modality="pronunciation",
            status="ready",
            reason_code="ready",
            reason="Azure Speech F0 short-audio Pronunciation Assessment ready with cloud audio consent.",
            requires_cloud_consent=True,
            supports_byok=True,
            is_cloud=True,
            is_fixture=False,
            is_paid=False,
            model_id=None,
            model_family="unknown",
            eligible_for_dual_family=False,
        )

    return ProviderPolicyDecision(
        provider_id=provider_id,
        modality="audio_asr",
        status="unavailable",
        reason_code="provider_not_allowed",
        reason=f"provider_not_allowed: Audio provider '{provider_id}' is not allowlisted.",
        requires_cloud_consent=True,
        supports_byok=False,
        is_cloud=True,
        is_fixture=False,
        is_paid=False,
        model_id=None,
        model_family="unknown",
        eligible_for_dual_family=False,
    )
