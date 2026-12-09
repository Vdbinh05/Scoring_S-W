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


class ExaminerOutputParseError(ValueError):
    """Raised when an HTTP 200 provider response fails JSON or rubric schema parsing after inference."""

    def __init__(self, message: str, *, provider_reported_units: int | None = None) -> None:
        super().__init__(message)
        self.provider_reported_units = provider_reported_units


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
    provider_reported_units: int | None = None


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


def infer_provider_model_family(
    model_id: str | None,
    *,
    provider_id: str | None = None,
    is_fixture: bool = False,
) -> str:
    """Delegate to canonical `services.scoring.calibration` resolver so all modules share one family map (`BE-12-019`)."""
    from services.scoring.calibration import is_fixture_model, resolve_model_family

    if is_fixture_model(model_id, provider_id=provider_id, is_fixture=is_fixture):
        return "fixture"
    resolved = resolve_model_family(model_id, provider_id=provider_id, is_fixture=is_fixture)
    return resolved if resolved is not None else "unknown"
