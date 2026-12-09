"""Provider package exports (PEP 562 lazy imports to guarantee zero circular import order sensitivity)."""
from __future__ import annotations

from typing import Any

__all__ = [
    "GEMINI_ACTIVE_ALLOWLIST",
    "GROQ_TEXT_ALLOWLIST",
    "GROQ_WHISPER_FREE_ALLOWLIST",
    "OPENROUTER_FREE_ALLOWLIST",
    "AzurePronunciationAdapter",
    "AzureSpeechShortPaAdapter",
    "CircuitBreakerRegistry",
    "DeterministicFixtureExaminer",
    "DeterministicLocalAsrStub",
    "DisabledProviderAdapter",
    "ExaminerOutputParseError",
    "ExaminerPort",
    "FakeAzurePronunciationAdapter",
    "FakeWhisperAsrAdapter",
    "GeminiAdapter",
    "GroqAdapter",
    "GroqWhisperAsrAdapter",
    "LocalCpuAsrPort",
    "OpenRouterAdapter",
    "PronunciationAssessmentPayload",
    "PronunciationAssessmentPort",
    "ProviderError",
    "ProviderMissingCredentialsError",
    "ProviderPolicyError",
    "ProviderRateLimitError",
    "ProviderTransientError",
    "RawCriterionScore",
    "RawEvidenceItem",
    "RawExaminerEvaluation",
    "SpeechAsrPort",
    "TranscriptResult",
    "TranscriptSegmentSpan",
    "TranscriptWordSpan",
    "UnavailableLocalCpuAsrAdapter",
    "WordPronunciationScore",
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
    "ExaminerOutputParseError": "services.providers.base",
    "ExaminerPort": "services.providers.base",
    "ProviderError": "services.providers.base",
    "ProviderMissingCredentialsError": "services.providers.base",
    "ProviderPolicyError": "services.providers.base",
    "ProviderRateLimitError": "services.providers.base",
    "ProviderTransientError": "services.providers.base",
    "RawCriterionScore": "services.providers.base",
    "RawEvidenceItem": "services.providers.base",
    "RawExaminerEvaluation": "services.providers.base",
    "AzurePronunciationAdapter": "services.providers.speech_adapters",
    "AzureSpeechShortPaAdapter": "services.providers.speech_adapters",
    "DeterministicLocalAsrStub": "services.providers.speech_adapters",
    "FakeAzurePronunciationAdapter": "services.providers.speech_adapters",
    "FakeWhisperAsrAdapter": "services.providers.speech_adapters",
    "GROQ_WHISPER_FREE_ALLOWLIST": "services.providers.speech_adapters",
    "GroqWhisperAsrAdapter": "services.providers.speech_adapters",
    "LocalCpuAsrPort": "services.providers.speech_adapters",
    "PronunciationAssessmentPayload": "services.providers.speech_adapters",
    "PronunciationAssessmentPort": "services.providers.speech_adapters",
    "SpeechAsrPort": "services.providers.speech_adapters",
    "TranscriptResult": "services.providers.speech_adapters",
    "TranscriptSegmentSpan": "services.providers.speech_adapters",
    "TranscriptWordSpan": "services.providers.speech_adapters",
    "UnavailableLocalCpuAsrAdapter": "services.providers.speech_adapters",
    "WordPronunciationScore": "services.providers.speech_adapters",
}


def __getattr__(name: str) -> Any:
    mod_name = _MODULE_MAP.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(mod_name)
    return getattr(mod, name)
