"""Provider package exports (PEP 562 lazy imports to guarantee zero circular import order sensitivity)."""
from __future__ import annotations

from typing import Any

__all__ = [
    "GEMINI_ACTIVE_ALLOWLIST",
    "GROQ_TEXT_ALLOWLIST",
    "OPENROUTER_FREE_ALLOWLIST",
    "CircuitBreakerRegistry",
    "DeterministicFixtureExaminer",
    "DisabledProviderAdapter",
    "ExaminerPort",
    "GeminiAdapter",
    "GroqAdapter",
    "OpenRouterAdapter",
    "ProviderError",
    "ProviderMissingCredentialsError",
    "ProviderPolicyError",
    "ProviderRateLimitError",
    "ProviderTransientError",
    "RawCriterionScore",
    "RawEvidenceItem",
    "RawExaminerEvaluation",
]

_MODULE_MAP: dict[str, str] = {
    "CircuitBreakerRegistry": "services.providers.circuit_breaker",
    "DeterministicFixtureExaminer": "services.providers.fixture_examiner",
    "DisabledProviderAdapter": "services.providers.adapters",
    "GEMINI_ACTIVE_ALLOWLIST": "services.providers.adapters",
    "GROQ_TEXT_ALLOWLIST": "services.providers.adapters",
    "GeminiAdapter": "services.providers.adapters",
    "GroqAdapter": "services.providers.adapters",
    "OPENROUTER_FREE_ALLOWLIST": "services.providers.adapters",
    "OpenRouterAdapter": "services.providers.adapters",
    "ExaminerPort": "services.providers.base",
    "ProviderError": "services.providers.base",
    "ProviderMissingCredentialsError": "services.providers.base",
    "ProviderPolicyError": "services.providers.base",
    "ProviderRateLimitError": "services.providers.base",
    "ProviderTransientError": "services.providers.base",
    "RawCriterionScore": "services.providers.base",
    "RawEvidenceItem": "services.providers.base",
    "RawExaminerEvaluation": "services.providers.base",
}


def __getattr__(name: str) -> Any:
    mod_name = _MODULE_MAP.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(mod_name)
    return getattr(mod, name)
