/* AUTO-GENERATED FROM packages/contracts/v2/openapi.json (sw-api-v2) — DO NOT EDIT MANUALLY. */
/* Generated in BE-owned packages/contracts/v2/generated/ (zero mutations to apps/web or packages/ui). */

export const SW_API_V2_CONTRACT_ID = "sw-api-v2" as const;
export const SW_API_V2_DEFAULT_JSON_LIMIT_BYTES = 65536 as const;
export const SW_API_V2_VISUAL_ASSET_LIMIT_BYTES = 5242880 as const;
export const SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES = 26214400 as const;

export type LocaleCode = "en" | "vi";

export type UserRole = "user" | "admin";

export type WritingModule = "academic" | "general_training";

export type PracticeMode = "daily" | "advanced" | "mock";

export type CapabilityStatus = "ready" | "unavailable" | "experimental";

export type JobState = "queued" | "processing" | "succeeded" | "deferred" | "failed" | "cancelled";

export type PipelineStage = "queued" | "visual_grounding" | "asr_transcribing" | "pronunciation_assessing" | "rubric_scoring" | "finalizing" | "terminal";

export type SubStageStatus = "not_applicable" | "skipped_no_byok" | "pending" | "succeeded" | "deferred" | "withheld" | "failed";

export type AssessmentQuality = "provisional" | "calibrated" | "incomplete" | "needs_human_review";

export type CriterionCode = "TR" | "TA" | "CC" | "LR" | "GRA" | "FC" | "P";

export type SpeakingPart = "part1" | "part2" | "part3";

export type SpeakingTask = "part1" | "part2" | "part3" | "speaking_full";

export type StimulusKind = "bar_chart" | "line_graph" | "pie_chart" | "table" | "map" | "process_diagram" | "mixed_chart";

export type StimulusSource = "none" | "approved_dataset" | "private_upload" | "structured_inline";

export type DisputeReferenceKind = "self_report" | "human_same_submission" | "observable_error";

export type BandScore = 1.0 | 1.5 | 2.0 | 2.5 | 3.0 | 3.5 | 4.0 | 4.5 | 5.0 | 5.5 | 6.0 | 6.5 | 7.0 | 7.5 | 8.0 | 8.5 | 9.0;

export type BandScoreOrNull = BandScore | null;

export interface CsrfResponse {
  csrf_token: string;
}

export interface LoginRequest {
  email: string;
  password: string;
  invitation_code?: string | null;
}

export interface UserSummaryV2 {
  user_id: string;
  email: string;
  display_name: string;
  role: UserRole;
  locale: LocaleCode;
}

export interface UserPreferencesDTO {
  default_cloud_text_consent: boolean;
  default_cloud_image_consent: boolean;
  default_cloud_audio_consent: boolean;
  preferred_locale: LocaleCode;
  updated_at?: string | null;
}

export interface UpdateUserPreferencesRequest {
  default_cloud_text_consent?: boolean;
  default_cloud_image_consent?: boolean;
  default_cloud_audio_consent?: boolean;
  preferred_locale?: LocaleCode;
}

export interface AuthSessionV2Response {
  user: UserSummaryV2;
  preferences: UserPreferencesDTO;
  csrf_token: string;
  expires_at: string;
}

export interface LogoutResponse {
  status: "logged_out";
}

export interface EndpointLimitsBytesDTO {
  default_json_bytes: number;
  visual_asset_upload_bytes: number;
  audio_artifact_upload_bytes: number;
}

export interface FeatureCapabilityV2 {
  id: string;
  skill: "writing" | "speaking" | "platform";
  task: "task1" | "task2" | "full_writing" | "part1" | "part2" | "part3" | "speaking_full" | null;
  module_support: Array<WritingModule>;
  status: CapabilityStatus;
  reason: string;
  modes: Array<PracticeMode>;
  prerequisites: Array<string>;
}

export interface ProviderCapabilityV2 {
  provider_id: string;
  modality: "text" | "vision" | "audio_asr" | "pronunciation" | "tts";
  status: CapabilityStatus;
  reason: string;
  requires_cloud_consent: boolean;
  consent_scope: "none" | "cloud_text" | "cloud_image" | "cloud_audio";
  free_tier_only: boolean;
  supports_byok: boolean;
}

export interface CapabilitiesV2Response {
  contract_version: "sw-api-v2";
  endpoint_limits_bytes: EndpointLimitsBytesDTO;
  features: Array<FeatureCapabilityV2>;
  providers: Array<ProviderCapabilityV2>;
}

export interface VisualAssetV2Response {
  visual_asset_id: string;
  owner_user_id: string;
  media_type: "image/png" | "image/jpeg" | "image/webp";
  byte_length: number;
  sha256: string;
  width_px: number;
  height_px: number;
  stimulus_kind: StimulusKind;
  retention_expires_at?: string | null;
  created_at: string;
}

export interface MediaDeleteReceiptV2Response {
  asset_id: string;
  asset_kind: "visual_asset" | "audio_artifact";
  db_deleted: boolean;
  storage_cleanup_state: "deleted" | "pending_compensation_retry";
  deleted_at: string;
}

export interface GtLetterContextDTO {
  purpose: string;
  required_bullets: Array<string>;
  expected_register: "formal" | "semi_formal" | "informal";
}

export interface StructuredVisualContextDTO {
  stimulus_kind: StimulusKind;
  title?: string | null;
  unit?: string | null;
  time_points?: Array<string>;
  facts: Array<string>;
  stages?: Array<string>;
  source_provenance: string;
}

export interface WritingConsentV2 {
  cloud_text: boolean;
  cloud_image: boolean;
}

export interface CreateWritingSubmissionV2Request {
  module: WritingModule;
  task: "task1" | "task2";
  task_subtype: "gt_letter" | "academic_visual_report" | "academic_essay" | "gt_essay";
  mode: PracticeMode;
  prompt_id?: string | null;
  prompt_version?: string;
  prompt: string;
  answer: string;
  gt_letter_context?: GtLetterContextDTO | null;
  stimulus_source?: StimulusSource;
  approved_stimulus_id?: string | null;
  visual_asset_id?: string | null;
  structured_visual_context?: StructuredVisualContextDTO | null;
  session_id?: string | null;
  consent: WritingConsentV2;
  provider_id?: string | null;
  locale?: LocaleCode | null;
}

export interface CreateSubmissionV2Response {
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  created_at: string;
}

export interface CreateWritingCompositeV2Request {
  task1_assessment_id: string;
  task2_assessment_id: string;
  session_id?: string | null;
}

export interface WritingCompositeV2Response {
  composite_id: string;
  skill: "writing";
  module: WritingModule;
  session_id?: string | null;
  rounding_version: "sw-rounding-v1";
  weight_policy: "sw-writing-1to2-v1";
  task1_assessment_id: string;
  task2_assessment_id: string;
  task1_band: BandScore;
  task2_band: BandScore;
  writing_band_estimate: BandScore;
  quality: "provisional" | "calibrated";
  is_four_skill_ielts_overall: false;
  limitations: Array<LimitationItem>;
  created_at: string;
}

export interface AudioArtifactV2Response {
  audio_artifact_id: string;
  owner_user_id: string;
  part: SpeakingPart;
  question_id?: string | null;
  question_version: string;
  source_recording: "microphone_live" | "file_upload" | "synthetic_fixture";
  media_type: "audio/wav" | "audio/ogg" | "audio/webm" | "audio/flac" | "audio/mpeg";
  codec_hint?: string | null;
  byte_length: number;
  sha256: string;
  duration_ms: number | null;
  duration_verified: boolean;
  sample_rate_hz?: number | null;
  channels?: number | null;
  pa_short_audio_eligible: boolean;
  pa_mode_supported: "short_rest" | "chunked_unscripted_rest_gated" | "ineligible";
  pa_ineligible_reason?: string | null;
  retention_expires_at?: string | null;
  created_at: string;
}

export interface SpeakingSubmissionPartV2 {
  part: SpeakingPart;
  prompt: string;
  question_id?: string | null;
  question_version?: string;
  audio_artifact_id: string;
}

export interface SpeakingConsentV2 {
  cloud_text: boolean;
  cloud_audio: boolean;
}

export interface CreateSpeakingSubmissionV2Request {
  task: SpeakingTask;
  mode: PracticeMode;
  parts: Array<SpeakingSubmissionPartV2>;
  consent: SpeakingConsentV2;
  byok_connection_id?: string | null;
  provider_id?: string | null;
  locale?: LocaleCode | null;
}

export interface CreateAssessmentV2Request {
  submission_id: string;
}

export interface CreateAssessmentV2Response {
  assessment_id: string;
  job_id: string;
  submission_id: string;
  state: JobState;
}

export interface JobStatusV2Response {
  job_id: string;
  assessment_id: string;
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  state: JobState;
  pipeline_stage: PipelineStage;
  asr_status: SubStageStatus;
  pa_status: SubStageStatus;
  reason_code: string | null;
  retry_after_seconds?: number | null;
  attempt_count: number;
  max_attempts: number;
  created_at: string;
  updated_at: string;
}

export interface CriterionEvaluation {
  code: CriterionCode;
  band: BandScoreOrNull;
  rationale: string;
  rationale_vi?: string | null;
}

export interface TextEvidenceV2 {
  id: string;
  kind: "text";
  criterion: CriterionCode;
  quote: string;
  start: number;
  end: number;
  comment?: string | null;
}

export interface AudioEvidenceV2 {
  id: string;
  kind: "audio";
  criterion: CriterionCode;
  audio_artifact_id: string;
  part: SpeakingPart;
  start_ms: number;
  end_ms: number;
  transcript_quote?: string | null;
  evidence_source: "asr_transcript" | "azure_pa_unscripted";
  source_model_version: string;
  comment?: string | null;
}

export type EvidenceItemV2 = TextEvidenceV2 | AudioEvidenceV2;

export interface SpeakingTranscriptSegmentDTO {
  id: string;
  part: SpeakingPart;
  audio_artifact_id: string;
  verbatim_text: string;
  start_ms: number;
  end_ms: number;
}

export interface SpeakingTranscriptWordDTO {
  word: string;
  part: SpeakingPart;
  start_ms: number;
  end_ms: number;
}

export interface PronunciationEvidenceSummaryDTO {
  executed: boolean;
  mode: "unscripted_short_rest" | "not_executed";
  region?: string | null;
  assessed_words_count: number;
  accuracy_score_0_100?: number | null;
  fluency_score_0_100?: number | null;
  note: string;
}

export interface SpeakingTranscriptBundleDTO {
  raw_text: string;
  normalized_text: string;
  segments: Array<SpeakingTranscriptSegmentDTO>;
  words: Array<SpeakingTranscriptWordDTO>;
  asr_model_version: string;
  decoded_duration_ms: number;
  admission_estimated_seconds: number;
  provider_reported_seconds?: number | null;
  billed_seconds: number;
  pa_summary?: PronunciationEvidenceSummaryDTO | null;
}

export interface VisualGroundingSummaryDTO {
  stimulus_source: StimulusSource;
  visual_asset_id?: string | null;
  approved_stimulus_id?: string | null;
  grounding_status: "grounded" | "missing_visual_incomplete" | "unverified_incomplete";
  extraction_provenance?: string | null;
  verified_facts_count: number;
}

export interface LimitationItem {
  code: string;
  message: string;
  message_vi?: string | null;
}

export interface AssessmentVersions {
  rubric: string | null;
  protocol: string | null;
  model: string | null;
  calibration: string | null;
}

export interface ModelRunProvenanceDTO {
  role: "primary" | "secondary" | "adjudicator" | "repair" | "asr" | "pronunciation_assessment" | "visual_extractor";
  provider_id: string;
  model_version: string;
}

export interface AssessmentV2Response {
  assessment_id: string;
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  module?: WritingModule | null;
  mode: PracticeMode;
  quality: AssessmentQuality;
  overall_estimate: BandScoreOrNull;
  is_four_skill_ielts_overall: false;
  criteria: Array<CriterionEvaluation>;
  evidence: Array<EvidenceItemV2>;
  speaking_transcript?: SpeakingTranscriptBundleDTO | null;
  visual_grounding?: VisualGroundingSummaryDTO | null;
  limitations: Array<LimitationItem>;
  versions: AssessmentVersions;
  model_runs: Array<ModelRunProvenanceDTO>;
  created_at: string;
  materialized_at: string;
}

export interface CreateDisputeRequest {
  criterion?: CriterionCode | null;
  reason: string;
  description: string;
  evidence_id?: string | null;
  reference_kind: DisputeReferenceKind;
  reported_band?: BandScoreOrNull;
}

export interface CreateDisputeResponse {
  dispute_id: string;
  status: "new" | "unverified_dispute" | "under_investigation" | "resolved" | "rejected";
  classification: "unverified_dispute" | "same_submission_delta" | "observable_defect_triage" | null;
}

export interface DisputeMetadataItem {
  dispute_id: string;
  assessment_id: string;
  criterion: CriterionCode | null;
  reason: string;
  evidence_id: string | null;
  reference_kind: DisputeReferenceKind;
  reported_band: BandScoreOrNull;
  model_band_snapshot: BandScoreOrNull;
  delta_vs_model: number | null;
  status: string;
  classification: string | null;
  created_at: string;
}

export interface DisputeListV2Response {
  items: Array<DisputeMetadataItem>;
}

export interface ByokQuotaSummaryDTO {
  modality_meter: "speech_pa_audio";
  observed_seconds: number;
  reserved_seconds: number;
  unknown_reconcile_seconds: number;
  provider_reported_seconds?: number | null;
  reference_monthly_cap_seconds: number;
  max_concurrent: 1;
}

export interface UpsertByokConnectionV2Request {
  region: string;
  resource_slug: string;
  endpoint_url: string;
  api_key: string;
  tier?: "F0";
  enable_paid_prosody?: boolean;
  shared_f0_opt_in?: boolean;
  f0_portal_verified_ack?: boolean;
  consent_cloud_audio: boolean;
}

export interface RotateByokConnectionV2Request {
  api_key: string;
  endpoint_url?: string | null;
  shared_f0_opt_in?: boolean | null;
  f0_portal_verified_ack?: boolean | null;
}

export interface VerifyByokConnectionV2Request {
  consent_cloud_audio: boolean;
  f0_portal_verified_ack?: boolean;
  dry_run?: boolean;
}

export interface ByokConnectionV2Response {
  connection_id: string;
  owner_user_id: string;
  provider: "azure_speech";
  region: string;
  endpoint_host: string;
  stable_resource_key: string;
  tier: "F0";
  f0_tier_verified: boolean;
  outbound_gate_status: "ready_when_consented" | "blocked_unverified_f0_tier" | "blocked_reconnect_required" | "disconnected";
  shared_f0_opt_in: boolean;
  guaranteed_pa: false;
  masked_key: "****";
  key_version: number;
  aad_envelope_version: "sw-byok-v1" | "sw-byok-v2";
  status: "active" | "disconnected";
  quota: ByokQuotaSummaryDTO;
  created_at: string;
  rotated_at?: string | null;
  disconnected_at?: string | null;
}

export interface ByokConnectionListV2Response {
  items: Array<ByokConnectionV2Response>;
}

export interface ByokVerifyV2Response {
  connection_id: string;
  dry_run: boolean;
  outbound_performed: boolean;
  f0_tier_verified: boolean;
  outbound_gate_status: "ready_when_consented" | "blocked_unverified_f0_tier" | "blocked_reconnect_required" | "disconnected";
  portal_verification_hint: string;
}

export interface ByokDisconnectV2Response {
  connection_id: string;
  status: "disconnected";
  cancelled_pending_jobs: number;
  disconnected_at: string;
}

export interface SubmissionSnapshotV2Response {
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  module?: WritingModule | null;
  task_subtype?: string | null;
  mode: PracticeMode;
  prompt_id?: string | null;
  prompt_version?: string | null;
  prompt: string;
  answer: string;
  answer_code_points: number;
  visual_asset_id?: string | null;
  speaking_parts?: Array<SpeakingSubmissionPartV2>;
  consent: {
  cloud_text: boolean;
  cloud_image: boolean;
  cloud_audio: boolean;
};
  session_id?: string | null;
  created_at: string;
}

export interface SubmissionHistoryItemV2 {
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  module?: WritingModule | null;
  mode: PracticeMode;
  prompt_preview: string;
  answer_code_points: number;
  latest_assessment_id?: string | null;
  latest_job_state?: JobState | null;
  latest_quality?: AssessmentQuality | null;
  latest_overall_estimate?: BandScoreOrNull;
  created_at: string;
}

export interface SubmissionHistoryListV2Response {
  items: Array<SubmissionHistoryItemV2>;
  next_cursor: string | null;
  has_more: boolean;
}

export interface AssessmentHistoryItemV2 {
  assessment_id: string;
  submission_id: string;
  skill: "writing" | "speaking";
  task: string;
  module?: WritingModule | null;
  mode: PracticeMode;
  protocol_version?: string | null;
  job_state: JobState;
  quality: AssessmentQuality | null;
  overall_estimate: BandScoreOrNull;
  created_at: string;
  materialized_at?: string | null;
}

export interface AssessmentHistoryListV2Response {
  items: Array<AssessmentHistoryItemV2>;
  next_cursor: string | null;
  has_more: boolean;
}

export interface QuestionBankItemV2 {
  question_id: string;
  version: string;
  skill: "writing" | "speaking";
  task: string;
  module?: WritingModule | null;
  stimulus_kind?: StimulusKind | null;
  prompt: string;
  structured_visual_context?: StructuredVisualContextDTO | null;
  provenance: string;
}

export interface QuestionBankListV2Response {
  items: Array<QuestionBankItemV2>;
}

export interface AdminProviderHealthItemV2 {
  provider_id: string;
  modality: string;
  status: CapabilityStatus;
  reason: string;
  circuit_breaker_state: "closed" | "open" | "half_open";
  free_tier_only: boolean;
  supports_byok: boolean;
}

export interface AdminProvidersV2Response {
  providers: Array<AdminProviderHealthItemV2>;
  queue_summary: {
  queued: number;
  processing: number;
  deferred: number;
  failed: number;
};
  calibration_registry_count: number;
  accuracy_status: "not_measured" | "measured";
}

export interface PrivacyExportV2Response {
  export_receipt_id: string;
  exported_at: string;
  user: UserSummaryV2;
  preferences: UserPreferencesDTO;
  submissions_count: number;
  assessments_count: number;
  disputes_count: number;
  byok_connections_masked: Array<ByokConnectionV2Response>;
  submissions: Array<SubmissionSnapshotV2Response>;
  assessments: Array<AssessmentHistoryItemV2>;
  disputes: Array<DisputeMetadataItem>;
}

export interface PrivacyDeleteV2Request {
  current_password: string;
  confirm_phrase: "DELETE MY ACCOUNT";
}

export interface PrivacyDeleteReceiptV2Response {
  erasure_receipt_id: string;
  status: "erased" | "pending_cleanup";
  purged_private_artifacts: number;
  pending_storage_compensations: number;
  cancelled_jobs: number;
  session_revoked: boolean;
  completed_at: string;
}

export interface ValidationIssueDTO {
  field: string;
  issue: string;
}

export interface ErrorBodyDTO {
  code: string;
  message: string;
  retryable: boolean;
  request_id: string;
  details?: Array<ValidationIssueDTO>;
}

export interface ErrorEnvelope {
  error: ErrorBodyDTO;
}

export interface SpeakingAudioUploadMultipartRequest {
  file: Blob | File;
  part: SpeakingPart;
  question_id?: string;
  question_version?: string;
  source_recording?: "microphone_live" | "file_upload" | "synthetic_fixture";
  metadata_json?: string;
}
