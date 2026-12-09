"""Frozen C21 organization of requests and nested responses for default V2 clients."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr

from app.schemas import (
    AssessmentQuality,
    BandScoreField,
    CriterionEvaluation,
    DisputeMetadataItem,
    JobState,
    LimitationItemDTO,
    LocaleCode,
    PracticeMode,
)
from app.schemas_v2 import (
    AssessmentVersionsV2,
    ByokConnectionV2Response,
    EvidenceItemV2,
    GtLetterContextDTO,
    ModelRunProvenanceDTO,
    SpeakingConsentV2,
    SpeakingPart,
    SpeakingTask,
    SpeakingTranscriptBundleDTO,
    StimulusKind,
    StimulusSource,
    StrictUuidV2,
    StructuredVisualContextDTO,
    SubmissionConsentSnapshotV2,
    UserPreferencesDTO,
    UserSummaryV2,
    VisualGroundingSummaryDTO,
    WritingConsentV2,
    WritingModule,
)


class LegacyCreateWritingSubmissionV2Request(BaseModel):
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

class LegacyAudioArtifactV2Response(BaseModel):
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

class LegacySpeakingSubmissionPartV2(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    part: SpeakingPart
    prompt: StrictStr = Field(min_length=1, max_length=2000)
    question_id: StrictStr | None = Field(default=None, max_length=128)
    question_version: StrictStr = Field(default="v1", min_length=1, max_length=64)
    audio_artifact_id: StrictUuidV2

class LegacyCreateSpeakingSubmissionV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    task: SpeakingTask
    mode: PracticeMode
    parts: list[LegacySpeakingSubmissionPartV2] = Field(min_length=1, max_length=3)
    consent: SpeakingConsentV2
    byok_connection_id: StrictUuidV2 | None = None
    provider_id: StrictStr | None = Field(default=None, min_length=1, max_length=64)
    locale: LocaleCode | None = None

class LegacyAssessmentV2Response(BaseModel):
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

class LegacySubmissionSnapshotV2Response(BaseModel):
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
    speaking_parts: list[LegacySpeakingSubmissionPartV2] = Field(default_factory=list)
    consent: SubmissionConsentSnapshotV2
    session_id: str | None = None
    created_at: datetime

class LegacySubmissionHistoryItemV2(BaseModel):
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

class LegacySubmissionHistoryListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[LegacySubmissionHistoryItemV2]
    next_cursor: str | None
    has_more: bool

class LegacyAssessmentHistoryItemV2(BaseModel):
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

class LegacyAssessmentHistoryListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[LegacyAssessmentHistoryItemV2]
    next_cursor: str | None
    has_more: bool

class LegacyQuestionBankItemV2(BaseModel):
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

class LegacyQuestionBankListV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[LegacyQuestionBankItemV2]

class LegacyPrivacyExportV2Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    export_receipt_id: UUID
    exported_at: datetime
    user: UserSummaryV2
    preferences: UserPreferencesDTO
    submissions_count: int = Field(ge=0)
    assessments_count: int = Field(ge=0)
    disputes_count: int = Field(ge=0)
    byok_connections_masked: list[ByokConnectionV2Response]
    submissions: list[LegacySubmissionSnapshotV2Response]
    assessments: list[LegacyAssessmentHistoryItemV2]
    disputes: list[DisputeMetadataItem]
