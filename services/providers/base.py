"""Provider interfaces, raw examiner DTOs, and typed provider exceptions."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from services.scoring.invariants import LimitationNotice
from services.scoring.prompts import BlindScoringInput


class ProviderError(Exception):
    def __init__(self, provider_id: str, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.reason_code = reason_code
        self.message = message


class ProviderMissingCredentialsError(ProviderError):
    def __init__(self, provider_id: str) -> None:
        super().__init__(
            provider_id=provider_id,
            reason_code="missing_credentials",
            message=f"Provider '{provider_id}' has no configured credentials.",
        )


class ProviderPolicyError(ProviderError):
    pass


class ProviderRateLimitError(ProviderError):
    def __init__(self, provider_id: str, retry_after_seconds: int = 30, message: str = "Provider rate limited.") -> None:
        super().__init__(provider_id=provider_id, reason_code="provider_rate_limited", message=message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class ProviderTransientError(ProviderError):
    def __init__(
        self,
        provider_id: str,
        reason_code: str = "provider_unavailable",
        retry_after_seconds: int = 15,
        message: str = "Temporary provider failure.",
    ) -> None:
        super().__init__(provider_id=provider_id, reason_code=reason_code, message=message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


@dataclass(slots=True, frozen=True)
class RawCriterionScore:
    code: str
    band: Decimal | float | int | str | None
    rationale: str
    rationale_vi: str | None = None


@dataclass(slots=True, frozen=True)
class RawEvidenceItem:
    id: str
    criterion: str
    quote: str
    start: int
    end: int
    comment: str | None = None


@dataclass(slots=True, frozen=True)
class RawExaminerEvaluation:
    model_id: str
    criteria: list[RawCriterionScore]
    evidence: list[RawEvidenceItem]
    extra_limitations: tuple[LimitationNotice, ...] = field(default_factory=tuple)


class ExaminerPort(Protocol):
    provider_id: str

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation: ...


_KNOWN_PROVIDER_PREFIXES: tuple[str, ...] = (
    "groq:",
    "gemini:",
    "openrouter:",
    "claude:",
    "ollama_local:",
)


def infer_provider_model_family(
    model_id: str | None,
    *,
    provider_id: str | None = None,
    is_fixture: bool = False,
) -> str:
    """Resolve canonical model family so aliases across providers never masquerade as independent families (`BE-002`)."""
    if is_fixture or provider_id == "deterministic-synthetic-stub":
        return "fixture"
    if not isinstance(model_id, str) or not model_id.strip():
        return "unknown"

    norm = model_id.strip().lower()
    if "deterministic-synthetic-stub" in norm or norm.startswith("fixture:"):
        return "fixture"
    if "unverified-config:" in norm:
        return "unknown"

    for prefix in _KNOWN_PROVIDER_PREFIXES:
        if norm.startswith(prefix):
            norm = norm[len(prefix) :].strip()
            break

    if norm.endswith(":free"):
        norm = norm[: -len(":free")].strip()

    if norm in {"openrouter/free", "free", "auto", "unknown", ""}:
        return "unknown"

    if norm.startswith(("gemini-", "models/gemini-", "google/gemma", "gemma-", "google/gemini")):
        return "google"
    if norm.startswith(("llama-", "meta-llama/", "llama3")):
        return "meta-llama"
    if norm.startswith(("openai/gpt-oss", "gpt-oss", "openai/")):
        return "openai-oss"
    if norm.startswith(("nvidia/nemotron", "nemotron-")):
        return "nvidia-nemotron"
    if norm.startswith(("liquid/lfm", "lfm-")):
        return "liquid"
    if norm.startswith(("baidu/ernie", "ernie-")):
        return "baidu"
    if norm.startswith(("anthropic/claude", "claude-")):
        return "anthropic"
    if norm.startswith(("qwen/", "qwen-")):
        return "qwen"
    if norm.startswith(("mistralai/", "mistral-")):
        return "mistral"
    if norm.startswith(("deepseek/", "deepseek-")):
        return "deepseek"
    return "unknown"
