"""Strict Pydantic v2 DTOs matching `packages/contracts/v2/openapi.json` (`sw-api-v2`) 1:1."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictStr,
)

from app.schemas import (
    AssessmentQuality,
    BandScoreField,
    CapabilityStatus,
    CreateDisputeRequest,
    CreateDisputeResponse,
    CriterionCode,
    CriterionEvaluation,
    CsrfResponse,
    DisputeMetadataItem,
    JobState,
    LimitationItemDTO,
    LocaleCode,
    LoginRequest,
    LogoutResponse,
    PracticeMode,
)
from services.scoring.invariants import ScoringInvariantError, normalize_band_or_none


def _strict_uuid_v2_before(v: Any) -> UUID:
    if isinstance(v, UUID):
        return v
    if isinstance(v, str):
        return UUID(v)
    raise ValueError("UUID must be a string.")


StrictUuidV2 = Annotated[UUID, BeforeValidator(_strict_uuid_v2_before)]


def _strict_non_null_band_before(v: Any) -> Decimal:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        raise ValueError("BandScore must be a non-null JSON number in [1.0..9.0] step 0.5.")
    try:
        res = normalize_band_or_none(v)
    except ScoringInvariantError as exc:
        raise ValueError(str(exc)) from exc
    if res is None:
        raise ValueError("BandScore cannot be null.")
    return res


NonNullBandScoreField = Annotated[
    float,
    BeforeValidator(_strict_non_null_band_before),
    PlainSerializer(lambda v: float(v), return_type=float),
]

UserRole = Literal["user", "admin"]
WritingModule = Literal["academic", "general_training"]
PipelineStage = Literal[
    "queued",
    "visual_grounding",
    "asr_transcribing",
    "pronunciation_assessing",
    "rubric_scoring",
    "finalizing",
    "terminal",
]
SubStageStatus = Literal[
    "not_applicable",
    "skipped_no_byok",
    "pending",
    "succeeded",
    "deferred",
    "withheld",
    "failed",
]
SpeakingPart = Literal["part1", "part2", "part3"]
SpeakingTask = Literal["part1", "part2", "part3", "speaking_full"]
StimulusKind = Literal[
    "bar_chart",
    "line_graph",
    "pie_chart",
    "table",
    "map",
    "process_diagram",
    "mixed_chart",
]
StimulusSource = Literal["none", "approved_dataset", "private_upload", "structured_inline"]
ByokOutboundGateStatus = Literal[
    "ready_when_consented",
    "blocked_unverified_f0_tier",
    "blocked_reconnect_required",
    "disconnected",
]


class UserSummaryV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    email: str
    display_name: str = Field(min_length=1, max_length=120)
    role: UserRole
    locale: LocaleCode


class UserPreferencesDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_cloud_text_consent: bool
    default_cloud_image_consent: bool
    default_cloud_audio_consent: bool
    preferred_locale: LocaleCode
    updated_at: datetime | None = None


class UpdateUserPreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    default_cloud_text_consent: StrictBool | None = None
    default_cloud_image_consent: StrictBool | None = None
    default_cloud_audio_consent: StrictBool | None = None
    preferred_locale: LocaleCode | None = None


class AuthSessionV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: UserSummaryV2
    preferences: UserPreferencesDTO
    csrf_token: str = Field(min_length=16, max_length=256)
    expires_at: datetime


class EndpointLimitsBytesDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_json_bytes: int = Field(ge=1024)
    visual_asset_upload_bytes: int = Field(ge=1024)
    audio_artifact_upload_bytes: int = Field(ge=1024)


class FeatureCapabilityV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    skill: Literal["writing", "speaking", "platform"]
    task: Literal["task1", "task2", "full_writing", "part1", "part2", "part3", "speaking_full"] | None
    module_support: list[WritingModule]
    status: CapabilityStatus
    reason: str = Field(min_length=1)
    modes: list[PracticeMode]
    prerequisites: list[str]


class ProviderCapabilityV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str = Field(min_length=1, max_length=64)
    modality: Literal["text", "vision", "audio_asr", "pronunciation", "tts"]
    status: CapabilityStatus
    reason: str = Field(min_length=1)
    requires_cloud_consent: bool
    consent_scope: Literal["none", "cloud_text", "cloud_image", "cloud_audio"]
    free_tier_only: bool
    supports_byok: bool


class CapabilitiesV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: Literal["sw-api-v2"] = "sw-api-v2"
    endpoint_limits_bytes: EndpointLimitsBytesDTO
    features: list[FeatureCapabilityV2]
    providers: list[ProviderCapabilityV2]


class VisualAssetV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visual_asset_id: UUID
    owner_user_id: UUID
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    byte_length: int = Field(ge=1, le=5_242_880)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    width_px: int = Field(ge=1, le=8192)
    height_px: int = Field(ge=1, le=8192)
    stimulus_kind: StimulusKind
    retention_expires_at: datetime | None = None
    created_at: datetime


class MediaDeleteReceiptV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: UUID
    asset_kind: Literal["visual_asset", "audio_artifact"]
    db_deleted: bool
    storage_cleanup_state: Literal["deleted", "pending_compensation_retry"]
    deleted_at: datetime


class GtLetterContextDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    purpose: StrictStr = Field(min_length=1, max_length=256)
    required_bullets: list[Annotated[StrictStr, Field(min_length=1, max_length=500)]] = Field(
        min_length=1, max_length=5
    )
    expected_register: Literal["formal", "semi_formal", "informal"]


class StructuredVisualContextDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stimulus_kind: StimulusKind
    title: StrictStr | None = Field(default=None, max_length=256)
    unit: StrictStr | None = Field(default=None, max_length=64)
    time_points: list[Annotated[StrictStr, Field(max_length=64)]] = Field(default_factory=list, max_length=24)
    facts: list[Annotated[StrictStr, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=50)
    stages: list[Annotated[StrictStr, Field(max_length=300)]] = Field(default_factory=list, max_length=24)
    source_provenance: StrictStr = Field(min_length=1, max_length=256)


class WritingConsentV2(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cloud_text: StrictBool
    cloud_image: StrictBool


class CreateWritingSubmissionV2Request(BaseModel):
    """Raw unmodified learner Writing v2 submission (`str_strip_whitespace=False`, strict scalar types)."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)
    module: WritingModule
    task: Literal["task1", "task2"]
    task_subtype: Literal["gt_letter", "academic_visual_report", "academic_essay", "gt_essay"]
    mode: PracticeMode
    prompt_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    prompt_version: StrictStr = Field(default="v1", min_length=1, max_length=64)
    prompt: StrictStr = Field(min_length=1, max_length=4000)
    answer: StrictStr = Field(min_length=1, max_length=30000)
    gt_letter_context: GtLetterContextDTO | None = None
    stimulus_source: StimulusSource = "none"
    approved_stimulus_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    visual_asset_id: StrictUuidV2 | None = None
    structured_visual_context: StructuredVisualContextDTO | None = None
    session_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    consent: WritingConsentV2
    provider_id: StrictStr | None = Field(default=None, min_length=1, max_length=64)
    locale: LocaleCode | None = None


class CreateSubmissionV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str = Field(min_length=1)
    created_at: datetime


class CreateWritingCompositeV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task1_assessment_id: StrictUuidV2
    task2_assessment_id: StrictUuidV2
    session_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)


class WritingCompositeV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    composite_id: UUID
    skill: Literal["writing"] = "writing"
    module: WritingModule
    session_id: str | None = None
    rounding_version: Literal["sw-rounding-v1"] = "sw-rounding-v1"
    weight_policy: Literal["sw-writing-1to2-v1"] = "sw-writing-1to2-v1"
    task1_assessment_id: UUID
    task2_assessment_id: UUID
    task1_band: NonNullBandScoreField
    task2_band: NonNullBandScoreField
    writing_band_estimate: NonNullBandScoreField
    quality: Literal["provisional", "calibrated"]
    is_four_skill_ielts_overall: Literal[False] = False
    limitations: list[LimitationItemDTO] = Field(min_length=1)
    created_at: datetime


class AudioArtifactV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audio_artifact_id: UUID
    owner_user_id: UUID
    part: SpeakingPart
    question_id: str | None = None
    question_version: str = Field(min_length=1, max_length=64)
    source_recording: Literal["microphone_live", "file_upload", "synthetic_fixture"]
    media_type: Literal["audio/wav", "audio/ogg", "audio/webm", "audio/flac", "audio/mpeg"]
    codec_hint: str | None = None
    byte_length: int = Field(ge=1, le=26_214_400)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration_ms: int | None = Field(default=None, ge=1)
    duration_verified: bool
    sample_rate_hz: int | None = Field(default=None, ge=1)
    channels: int | None = Field(default=None, ge=1)
    pa_short_audio_eligible: bool
    pa_mode_supported: Literal["short_rest", "chunked_unscripted_rest_gated", "ineligible"]
    pa_ineligible_reason: str | None = None
    retention_expires_at: datetime | None = None
    created_at: datetime


class SpeakingSubmissionPartV2(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    part: SpeakingPart
    prompt: StrictStr = Field(min_length=1, max_length=2000)
    question_id: StrictStr | None = Field(default=None, max_length=128)
    question_version: StrictStr = Field(default="v1", min_length=1, max_length=64)
    audio_artifact_id: StrictUuidV2


class SpeakingConsentV2(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cloud_text: StrictBool
    cloud_audio: StrictBool


class CreateSpeakingSubmissionV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    task: SpeakingTask
    mode: PracticeMode
    parts: list[SpeakingSubmissionPartV2] = Field(min_length=1, max_length=3)
    consent: SpeakingConsentV2
    byok_connection_id: StrictUuidV2 | None = None
    provider_id: StrictStr | None = Field(default=None, min_length=1, max_length=64)
    locale: LocaleCode | None = None


class CreateAssessmentV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: StrictUuidV2


class CreateAssessmentV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment_id: UUID
    job_id: UUID
    submission_id: UUID
    state: JobState


class JobStatusV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: UUID
    assessment_id: UUID
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str = Field(min_length=1)
    state: JobState
    pipeline_stage: PipelineStage
    asr_status: SubStageStatus
    pa_status: SubStageStatus
    reason_code: str | None = Field(default=None, max_length=128)
    retry_after_seconds: int | None = Field(default=None, ge=1)
    attempt_count: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime


class TextEvidenceV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["text"] = "text"
    criterion: CriterionCode
    quote: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    comment: str | None = None


class AudioEvidenceV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["audio"] = "audio"
    criterion: CriterionCode
    audio_artifact_id: UUID
    part: SpeakingPart
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=1)
    transcript_quote: str | None = None
    evidence_source: Literal["asr_transcript", "azure_pa_unscripted"]
    source_model_version: str = Field(min_length=1, max_length=128)
    comment: str | None = None


EvidenceItemV2 = Annotated[TextEvidenceV2 | AudioEvidenceV2, Field(discriminator="kind")]


class SpeakingTranscriptSegmentDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    part: SpeakingPart
    audio_artifact_id: UUID
    verbatim_text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=1)


class SpeakingTranscriptWordDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    word: str = Field(min_length=1)
    part: SpeakingPart
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=1)


class PronunciationEvidenceSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executed: bool
    mode: Literal["unscripted_short_rest", "not_executed"]
    region: str | None = None
    assessed_words_count: int = Field(ge=0)
    accuracy_score_0_100: float | None = Field(default=None, ge=0.0, le=100.0)
    fluency_score_0_100: float | None = Field(default=None, ge=0.0, le=100.0)
    note: str = Field(min_length=1)


class SpeakingTranscriptBundleDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_text: str
    normalized_text: str
    segments: list[SpeakingTranscriptSegmentDTO]
    words: list[SpeakingTranscriptWordDTO]
    asr_model_version: str = Field(min_length=1)
    decoded_duration_ms: int = Field(ge=1)
    admission_estimated_seconds: int = Field(ge=1)
    provider_reported_seconds: int | None = Field(default=None, ge=1)
    billed_seconds: int = Field(ge=1)
    pa_summary: PronunciationEvidenceSummaryDTO | None = None


class VisualGroundingSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stimulus_source: StimulusSource
    visual_asset_id: UUID | None = None
    approved_stimulus_id: str | None = None
    grounding_status: Literal["grounded", "missing_visual_incomplete", "unverified_incomplete"]
    extraction_provenance: str | None = None
    verified_facts_count: int = Field(ge=0)


class AssessmentVersionsV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rubric: str | None
    protocol: str | None
    model: str | None
    calibration: str | None


class ModelRunProvenanceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal[
        "primary",
        "secondary",
        "adjudicator",
        "repair",
        "asr",
        "pronunciation_assessment",
        "visual_extractor",
    ]
    provider_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)


class AssessmentV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment_id: UUID
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str = Field(min_length=1)
    module: WritingModule | None = None
    mode: PracticeMode
    quality: AssessmentQuality
    overall_estimate: BandScoreField
    is_four_skill_ielts_overall: Literal[False] = False
    criteria: list[CriterionEvaluation] = Field(min_length=1)
    evidence: list[EvidenceItemV2]
    speaking_transcript: SpeakingTranscriptBundleDTO | None = None
    visual_grounding: VisualGroundingSummaryDTO | None = None
    limitations: list[LimitationItemDTO] = Field(min_length=1)
    versions: AssessmentVersionsV2
    model_runs: list[ModelRunProvenanceDTO]
    created_at: datetime
    materialized_at: datetime


class DisputeListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[DisputeMetadataItem]


class ByokQuotaSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    modality_meter: Literal["speech_pa_audio"] = "speech_pa_audio"
    observed_seconds: int = Field(ge=0)
    reserved_seconds: int = Field(ge=0)
    unknown_reconcile_seconds: int = Field(ge=0)
    provider_reported_seconds: int | None = Field(default=None, ge=0)
    reference_monthly_cap_seconds: int = Field(ge=0)
    max_concurrent: Literal[1] = 1


class UpsertByokConnectionV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    region: StrictStr = Field(min_length=2, max_length=64)
    resource_slug: StrictStr = Field(min_length=2, max_length=63)
    endpoint_url: StrictStr = Field(min_length=8, max_length=256)
    api_key: StrictStr = Field(min_length=16, max_length=256)
    tier: Literal["F0"] = "F0"
    enable_paid_prosody: StrictBool = False
    shared_f0_opt_in: StrictBool = False
    f0_portal_verified_ack: StrictBool = False
    consent_cloud_audio: StrictBool


class RotateByokConnectionV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    api_key: StrictStr = Field(min_length=16, max_length=256)
    endpoint_url: StrictStr | None = Field(default=None, min_length=8, max_length=256)
    shared_f0_opt_in: StrictBool | None = None
    f0_portal_verified_ack: StrictBool | None = None


class VerifyByokConnectionV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    consent_cloud_audio: StrictBool
    f0_portal_verified_ack: StrictBool = False
    dry_run: StrictBool = True


class ByokConnectionV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    owner_user_id: UUID
    provider: Literal["azure_speech"] = "azure_speech"
    region: str = Field(min_length=2, max_length=64)
    endpoint_host: str = Field(min_length=3, max_length=255)
    stable_resource_key: str = Field(min_length=3, max_length=128)
    tier: Literal["F0"] = "F0"
    f0_tier_verified: bool
    outbound_gate_status: ByokOutboundGateStatus
    shared_f0_opt_in: bool
    guaranteed_pa: Literal[False] = False
    masked_key: Literal["****"] = "****"
    key_version: int = Field(ge=1)
    aad_envelope_version: Literal["sw-byok-v1", "sw-byok-v2"]
    status: Literal["active", "disconnected"]
    quota: ByokQuotaSummaryDTO
    created_at: datetime
    rotated_at: datetime | None = None
    disconnected_at: datetime | None = None


class ByokConnectionListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ByokConnectionV2Response]


class ByokVerifyV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    dry_run: bool
    outbound_performed: bool
    f0_tier_verified: bool
    outbound_gate_status: ByokOutboundGateStatus
    portal_verification_hint: str = Field(min_length=1)


class ByokDisconnectV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    status: Literal["disconnected"] = "disconnected"
    cancelled_pending_jobs: int = Field(ge=0)
    disconnected_at: datetime


class SubmissionConsentSnapshotV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cloud_text: bool
    cloud_image: bool
    cloud_audio: bool


class SubmissionSnapshotV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str = Field(min_length=1)
    module: WritingModule | None = None
    task_subtype: str | None = None
    mode: PracticeMode
    prompt_id: str | None = None
    prompt_version: str | None = None
    prompt: str
    answer: str
    answer_code_points: int = Field(ge=0)
    visual_asset_id: UUID | None = None
    speaking_parts: list[SpeakingSubmissionPartV2] = Field(default_factory=list)
    consent: SubmissionConsentSnapshotV2
    session_id: str | None = None
    created_at: datetime


class SubmissionHistoryItemV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str
    module: WritingModule | None = None
    mode: PracticeMode
    prompt_preview: str = Field(max_length=200)
    answer_code_points: int = Field(ge=0)
    latest_assessment_id: UUID | None = None
    latest_job_state: JobState | None = None
    latest_quality: AssessmentQuality | None = None
    latest_overall_estimate: BandScoreField = None
    created_at: datetime


class SubmissionHistoryListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[SubmissionHistoryItemV2]
    next_cursor: str | None
    has_more: bool


class AssessmentHistoryItemV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment_id: UUID
    submission_id: UUID
    skill: Literal["writing", "speaking"]
    task: str
    module: WritingModule | None = None
    mode: PracticeMode
    protocol_version: str | None = None
    job_state: JobState
    quality: AssessmentQuality | None
    overall_estimate: BandScoreField = None
    created_at: datetime
    materialized_at: datetime | None = None


class AssessmentHistoryListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[AssessmentHistoryItemV2]
    next_cursor: str | None
    has_more: bool


class QuestionBankItemV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    skill: Literal["writing", "speaking"]
    task: str
    module: WritingModule | None = None
    stimulus_kind: StimulusKind | None = None
    prompt: str = Field(min_length=1)
    structured_visual_context: StructuredVisualContextDTO | None = None
    provenance: str = Field(min_length=1)


class QuestionBankListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[QuestionBankItemV2]


class AdminProviderHealthItemV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str
    modality: str
    status: CapabilityStatus
    reason: str
    circuit_breaker_state: Literal["closed", "open", "half_open"]
    free_tier_only: bool
    supports_byok: bool


class AdminQueueSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    queued: int = Field(ge=0)
    processing: int = Field(ge=0)
    deferred: int = Field(ge=0)
    failed: int = Field(ge=0)


class AdminProvidersV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    providers: list[AdminProviderHealthItemV2]
    queue_summary: AdminQueueSummaryDTO
    calibration_registry_count: int = Field(ge=0)
    accuracy_status: Literal["not_measured", "measured"]


class PrivacyExportV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    export_receipt_id: UUID
    exported_at: datetime
    user: UserSummaryV2
    preferences: UserPreferencesDTO
    submissions_count: int = Field(ge=0)
    assessments_count: int = Field(ge=0)
    disputes_count: int = Field(ge=0)
    byok_connections_masked: list[ByokConnectionV2Response]
    submissions: list[SubmissionSnapshotV2Response]
    assessments: list[AssessmentHistoryItemV2]
    disputes: list[DisputeMetadataItem]


class PrivacyDeleteV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    current_password: StrictStr = Field(min_length=8, max_length=256)
    confirm_phrase: Literal["DELETE MY ACCOUNT"]


class PrivacyDeleteReceiptV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    erasure_receipt_id: UUID
    status: Literal["erased", "pending_cleanup"] = "erased"
    purged_private_artifacts: int = Field(ge=0)
    pending_storage_compensations: int = Field(ge=0)
    cancelled_jobs: int = Field(ge=0)
    session_revoked: bool
    completed_at: datetime


__all__ = [
    "AdminProviderHealthItemV2",
    "AdminProvidersV2Response",
    "AdminQueueSummaryDTO",
    "AssessmentHistoryItemV2",
    "AssessmentHistoryListV2Response",
    "AssessmentV2Response",
    "AssessmentVersionsV2",
    "AudioArtifactV2Response",
    "AudioEvidenceV2",
    "AuthSessionV2Response",
    "ByokConnectionListV2Response",
    "ByokConnectionV2Response",
    "ByokDisconnectV2Response",
    "ByokOutboundGateStatus",
    "ByokQuotaSummaryDTO",
    "ByokVerifyV2Response",
    "CapabilitiesV2Response",
    "CreateAssessmentV2Request",
    "CreateAssessmentV2Response",
    "CreateDisputeRequest",
    "CreateDisputeResponse",
    "CreateSpeakingSubmissionV2Request",
    "CreateSubmissionV2Response",
    "CreateWritingCompositeV2Request",
    "CreateWritingSubmissionV2Request",
    "CsrfResponse",
    "DisputeListV2Response",
    "EndpointLimitsBytesDTO",
    "EvidenceItemV2",
    "FeatureCapabilityV2",
    "GtLetterContextDTO",
    "JobStatusV2Response",
    "LoginRequest",
    "LogoutResponse",
    "MediaDeleteReceiptV2Response",
    "ModelRunProvenanceDTO",
    "PrivacyDeleteReceiptV2Response",
    "PrivacyDeleteV2Request",
    "PrivacyExportV2Response",
    "PronunciationEvidenceSummaryDTO",
    "ProviderCapabilityV2",
    "QuestionBankItemV2",
    "QuestionBankListV2Response",
    "RotateByokConnectionV2Request",
    "SpeakingConsentV2",
    "SpeakingPart",
    "SpeakingSubmissionPartV2",
    "SpeakingTask",
    "SpeakingTranscriptBundleDTO",
    "SpeakingTranscriptSegmentDTO",
    "SpeakingTranscriptWordDTO",
    "StimulusKind",
    "StimulusSource",
    "StructuredVisualContextDTO",
    "SubStageStatus",
    "SubmissionConsentSnapshotV2",
    "SubmissionHistoryItemV2",
    "SubmissionHistoryListV2Response",
    "SubmissionSnapshotV2Response",
    "TextEvidenceV2",
    "UpdateUserPreferencesRequest",
    "UpsertByokConnectionV2Request",
    "UserPreferencesDTO",
    "UserRole",
    "UserSummaryV2",
    "VerifyByokConnectionV2Request",
    "VisualAssetV2Response",
    "VisualGroundingSummaryDTO",
    "WritingCompositeV2Response",
    "WritingConsentV2",
    "WritingModule",
]
