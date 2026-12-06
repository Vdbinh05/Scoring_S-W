"""Strict Pydantic v2 DTOs matching `packages/contracts/openapi.json` (`sw-api-v1`) 1:1."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictStr,
)

from services.scoring.invariants import ScoringInvariantError, normalize_band_or_none

_EMAIL_SYNTAX_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_email_syntax(v: str) -> str:
    if not _EMAIL_SYNTAX_RE.match(v) or ".." in v:
        raise ValueError("Invalid email address format.")
    return v


def _strict_band_before(v: Any) -> Decimal | None:
    """Reject booleans (`true`/`false`) and strings (`"7.5"`) before Pydantic numeric coercion (`BE-TKT-004`)."""
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        raise ValueError(
            "Band score must be a JSON number in [1.0..9.0] step 0.5 or null (booleans and strings are forbidden)."
        )
    try:
        return normalize_band_or_none(v)
    except ScoringInvariantError as exc:
        raise ValueError(str(exc)) from exc


def _strict_uuid_before(v: Any) -> Any:
    if isinstance(v, (str, UUID)):
        return v
    raise ValueError("UUID must be a string.")


EmailAddress = Annotated[
    StrictStr,
    Field(min_length=3, max_length=254, json_schema_extra={"format": "email"}),
    AfterValidator(_validate_email_syntax),
]

StrictUuid = Annotated[UUID, BeforeValidator(_strict_uuid_before)]

BandScoreField = Annotated[
    float | None,
    BeforeValidator(_strict_band_before),
    PlainSerializer(lambda v: float(v) if v is not None else None, return_type=float | None),
]

LocaleCode = Literal["en", "vi"]
CriterionCode = Literal["TR", "TA", "CC", "LR", "GRA", "FC", "P"]
CapabilityStatus = Literal["ready", "unavailable", "experimental"]
PracticeMode = Literal["daily", "advanced", "mock"]
JobState = Literal["queued", "processing", "succeeded", "deferred", "failed", "cancelled"]
AssessmentQuality = Literal["provisional", "calibrated", "incomplete", "needs_human_review"]
DisputeReferenceKind = Literal["self_report", "human_same_submission", "observable_error"]


class CsrfResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csrf_token: str = Field(min_length=16, max_length=256)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: EmailAddress
    password: StrictStr = Field(min_length=8, max_length=256)
    invitation_code: StrictStr | None = Field(default=None, min_length=4, max_length=128)


class UserSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    email: str
    display_name: str = Field(min_length=1, max_length=120)
    locale: LocaleCode


class AuthSessionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: UserSummary
    csrf_token: str = Field(min_length=16, max_length=256)
    expires_at: datetime


class LogoutResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["logged_out"] = "logged_out"


class FeatureCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    skill: Literal["writing", "speaking", "platform"]
    task: Literal["task1", "task2", "speaking_full"] | None
    status: CapabilityStatus
    reason: str = Field(min_length=1)
    modes: list[PracticeMode]


class ProviderCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str = Field(min_length=1, max_length=64)
    modality: Literal["text", "audio_asr", "pronunciation"]
    status: CapabilityStatus
    reason: str = Field(min_length=1)
    requires_cloud_consent: bool
    supports_byok: bool


class CapabilitiesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: Literal["sw-api-v1"] = "sw-api-v1"
    features: list[FeatureCapability]
    providers: list[ProviderCapability]


class SubmissionConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cloud_text: StrictBool


class CreateSubmissionRequest(BaseModel):
    """Raw unmodified learner submission request (`str_strip_whitespace=False`, strict scalar types)."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)
    skill: Literal["writing"]
    task: Literal["task2", "task1"]
    mode: PracticeMode
    prompt: StrictStr = Field(min_length=1, max_length=4000)
    answer: StrictStr = Field(min_length=1, max_length=30000)
    consent: SubmissionConsent
    provider_id: StrictStr | None = Field(default=None, min_length=1, max_length=64)
    locale: LocaleCode | None = None


class CreateSubmissionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: UUID


class CreateAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: StrictUuid


class CreateAssessmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment_id: UUID
    job_id: UUID


class JobStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: UUID
    assessment_id: UUID
    state: JobState
    reason_code: str | None = Field(default=None, max_length=128)
    retry_after_seconds: int | None = Field(default=None, ge=1)


class CriterionEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: CriterionCode
    band: BandScoreField
    rationale: str = Field(min_length=1)
    rationale_vi: str | None = None


class TextEvidenceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["text"] = "text"
    criterion: CriterionCode
    quote: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    comment: str | None = None


class AudioEvidenceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["audio"] = "audio"
    criterion: CriterionCode
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=1)
    transcript_quote: str | None = None


EvidenceItemDTO = Annotated[TextEvidenceDTO | AudioEvidenceDTO, Field(discriminator="kind")]


class LimitationItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1)
    message_vi: str | None = None


class AssessmentVersionsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rubric: str | None
    protocol: str | None
    model: str | None
    calibration: str | None


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment_id: UUID
    submission_id: UUID
    quality: AssessmentQuality
    overall_estimate: BandScoreField
    criteria: list[CriterionEvaluation] = Field(min_length=1)
    evidence: list[EvidenceItemDTO]
    limitations: list[LimitationItemDTO] = Field(min_length=1)
    versions: AssessmentVersionsDTO


class CreateDisputeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    criterion: CriterionCode | None = None
    reason: StrictStr = Field(min_length=1, max_length=128)
    description: StrictStr = Field(min_length=1, max_length=4000)
    evidence_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    reference_kind: DisputeReferenceKind
    reported_band: BandScoreField = None


class CreateDisputeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_id: UUID
    status: Literal["new", "unverified_dispute", "under_investigation", "resolved", "rejected"]
    classification: Literal["unverified_dispute", "same_submission_delta", "observable_defect_triage"] | None = None


class DisputeMetadataItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_id: UUID
    assessment_id: UUID
    criterion: CriterionCode | None
    reason: str
    evidence_id: str | None
    reference_kind: DisputeReferenceKind
    reported_band: BandScoreField
    model_band_snapshot: BandScoreField
    delta_vs_model: float | None
    status: str
    classification: str | None
    created_at: datetime


class DisputeListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[DisputeMetadataItem]


class ValidationIssueDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1)
    issue: str = Field(min_length=1)


class ErrorBodyDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1)
    retryable: bool
    request_id: str = Field(min_length=1, max_length=128)
    details: list[ValidationIssueDTO] | None = None


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error: ErrorBodyDTO
