/**
 * Runtime contract validators, profile-negotiated route registry, typed request builders,
 * and human-friendly localized error recovery classifier for sw-api-v2 (latest-e790551).
 */

import {
  SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
  SW_API_V2_CONTRACT_ID,
  SW_API_V2_DEFAULT_JSON_LIMIT_BYTES,
  SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
  type AdminProvidersV2Response,
  type AssessmentHistoryListV2Response,
  type AssessmentQuality,
  type AssessmentV2Response,
  type AudioArtifactV2Response,
  type AuthSessionV2Response,
  type BandScore,
  type BandScoreOrNull,
  type ByokConnectionListV2Response,
  type ByokConnectionV2Response,
  type ByokDisconnectV2Response,
  type ByokVerifyV2Response,
  type CapabilitiesV2Response,
  type CreateAssessmentV2Request,
  type CreateAssessmentV2Response,
  type CreateCustomQuestionV2Request,
  type CreateDisputeRequest,
  type CreateDisputeResponse,
  type CreateSpeakingSubmissionV2Request,
  type CreateSubmissionV2Response,
  type CreateWritingCompositeV2Request,
  type CreateWritingSubmissionV2Request,
  type CriterionCode,
  type CsrfResponse,
  type CustomPracticeAssessmentHistoryListV2Response,
  type CustomPracticeAssessmentV2Response,
  type CustomPracticeAudioArtifactV2Response,
  type CustomPracticeCreateSpeakingSubmissionV2Request,
  type CustomPracticeCreateWritingSubmissionV2Request,
  type CustomPracticePrivacyExportV2Response,
  type CustomPracticeQuestionBankItemV2,
  type CustomPracticeQuestionBankListV2Response,
  type CustomPracticeSubmissionHistoryListV2Response,
  type CustomPracticeSubmissionSnapshotV2Response,
  type DeleteQuestionV2Response,
  type DisputeListV2Response,
  type GtLetterContextDTO,
  type JobState,
  type JobStatusV2Response,
  type LogoutResponse,
  type MediaDeleteReceiptV2Response,
  type PracticeMode,
  type PrivacyDeleteReceiptV2Response,
  type SpeakingAudioUploadMultipartRequest,
  type SpeakingConsentV2,
  type SpeakingPart,
  type StimulusKind,
  type StimulusSource,
  type UserPreferencesDTO,
  type VisualAssetV2Response,
  type WritingCompositeV2Response,
  type WritingConsentV2,
  type WritingModule,
} from '@/contracts/v2/sw-api-v2.types';

export {
  SW_API_V2_CONTRACT_ID,
  SW_API_V2_DEFAULT_JSON_LIMIT_BYTES,
  SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
  SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
  type SpeakingAudioUploadMultipartRequest,
};

/**
 * Exact 17 negotiated operations verified from contracts/v2/latest-e790551/openapi.json.
 */
export const SW_API_V2_NEGOTIATED_OPERATIONS: ReadonlySet<string> = new Set([
  'GET /api/v2/assessments',
  'POST /api/v2/assessments',
  'GET /api/v2/assessments/{assessment_id}',
  'GET /api/v2/assessments/{assessment_id}/disputes',
  'POST /api/v2/assessments/{assessment_id}/disputes',
  'GET /api/v2/jobs/{job_id}',
  'POST /api/v2/jobs/{job_id}/cancel',
  'POST /api/v2/jobs/{job_id}/retry',
  'POST /api/v2/privacy/export',
  'GET /api/v2/questions',
  'POST /api/v2/speaking/audio-artifacts',
  'GET /api/v2/speaking/audio-artifacts/{audio_artifact_id}',
  'POST /api/v2/speaking/submissions',
  'GET /api/v2/submissions',
  'GET /api/v2/submissions/{submission_id}',
  'GET /api/v2/vocabulary',
  'POST /api/v2/writing/submissions',
]);

export function doesV2OperationNegotiateProfile(
  method: string,
  concretePath: string,
): boolean {
  const cleanPath = concretePath.split('?')[0].replace(/\/+$/, '') || '/';
  const m = method.toUpperCase();

  if (SW_API_V2_NEGOTIATED_OPERATIONS.has(`${m} ${cleanPath}`)) {
    return true;
  }
  if (/^\/api\/v2\/assessments\/[^/]+$/.test(cleanPath) && m === 'GET') {
    return true;
  }
  if (
    /^\/api\/v2\/assessments\/[^/]+\/disputes$/.test(cleanPath) &&
    (m === 'GET' || m === 'POST')
  ) {
    return true;
  }
  if (/^\/api\/v2\/jobs\/[^/]+$/.test(cleanPath) && m === 'GET') {
    return true;
  }
  if (
    /^\/api\/v2\/jobs\/[^/]+\/(cancel|retry)$/.test(cleanPath) &&
    m === 'POST'
  ) {
    return true;
  }
  if (
    /^\/api\/v2\/speaking\/audio-artifacts\/[^/]+$/.test(cleanPath) &&
    m === 'GET'
  ) {
    return true;
  }
  if (/^\/api\/v2\/submissions\/[^/]+$/.test(cleanPath) && m === 'GET') {
    return true;
  }
  return false;
}

export type V2ValidationResult<T> =
  | { readonly ok: true; readonly data: T }
  | { readonly ok: false; readonly reason: string };

const VALID_BANDS: ReadonlySet<number> = new Set([
  1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0,
  8.5, 9.0,
]);

const VALID_CRITERIA: ReadonlySet<string> = new Set([
  'TR',
  'TA',
  'CC',
  'LR',
  'GRA',
  'FC',
  'P',
]);

const VALID_JOB_STATES: ReadonlySet<string> = new Set([
  'queued',
  'processing',
  'succeeded',
  'deferred',
  'failed',
  'cancelled',
]);

const VALID_QUALITIES: ReadonlySet<string> = new Set([
  'provisional',
  'calibrated',
  'incomplete',
  'needs_human_review',
]);

const FORBIDDEN_SECRET_KEYS = new Set([
  'api_key',
  'raw_key',
  'secret_key',
  'client_secret',
  'master_key',
  'password_hash',
]);

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function hasLeakedSecretKey(obj: unknown): string | null {
  if (!isRecord(obj)) return null;
  for (const [k, val] of Object.entries(obj)) {
    if (FORBIDDEN_SECRET_KEYS.has(k.toLowerCase())) {
      return k;
    }
    if (Array.isArray(val)) {
      for (const item of val) {
        const leak = hasLeakedSecretKey(item);
        if (leak) return leak;
      }
    } else if (isRecord(val)) {
      const leak = hasLeakedSecretKey(val);
      if (leak) return leak;
    }
  }
  return null;
}

export function validateBandScoreOrNullV2(
  raw: unknown,
): V2ValidationResult<BandScoreOrNull> {
  if (raw === null) {
    return { ok: true, data: null };
  }
  if (typeof raw === 'number' && Number.isFinite(raw) && VALID_BANDS.has(raw)) {
    return { ok: true, data: raw as BandScore };
  }
  return {
    ok: false,
    reason: `Invalid band score '${String(raw)}' (must be null or 0.5 step in 1.0..9.0; 0 is strictly rejected).`,
  };
}

export function validateCsrfV2(raw: unknown): V2ValidationResult<CsrfResponse> {
  if (!isRecord(raw) || typeof raw.csrf_token !== 'string' || !raw.csrf_token.trim()) {
    return { ok: false, reason: 'Missing non-empty csrf_token' };
  }
  return { ok: true, data: { csrf_token: raw.csrf_token } };
}

export function validateAuthSessionV2(
  raw: unknown,
): V2ValidationResult<AuthSessionV2Response> {
  if (!isRecord(raw) || !isRecord(raw.user) || typeof raw.csrf_token !== 'string') {
    return { ok: false, reason: 'Malformed AuthSessionV2Response' };
  }
  const u = raw.user;
  if (
    typeof u.user_id !== 'string' ||
    !u.user_id.trim() ||
    typeof u.email !== 'string' ||
    typeof u.display_name !== 'string'
  ) {
    return { ok: false, reason: 'Invalid user fields in AuthSessionV2Response' };
  }
  const prefsRaw = isRecord(raw.preferences) ? raw.preferences : {};
  const prefLocale =
    prefsRaw.preferred_locale === 'en' || prefsRaw.locale === 'en' ? 'en' : 'vi';
  const preferences: UserPreferencesDTO = {
    preferred_locale: prefLocale,
    default_cloud_text_consent: Boolean(prefsRaw.default_cloud_text_consent),
    default_cloud_image_consent: Boolean(prefsRaw.default_cloud_image_consent),
    default_cloud_audio_consent: Boolean(prefsRaw.default_cloud_audio_consent),
    updated_at:
      typeof prefsRaw.updated_at === 'string'
        ? prefsRaw.updated_at
        : new Date().toISOString(),
  };
  return {
    ok: true,
    data: {
      user: {
        user_id: u.user_id,
        email: u.email,
        display_name: u.display_name,
        role: u.role === 'admin' ? 'admin' : 'user',
        locale: u.locale === 'en' ? 'en' : 'vi',
      },
      preferences,
      csrf_token: raw.csrf_token,
      expires_at:
        typeof raw.expires_at === 'string'
          ? raw.expires_at
          : new Date(Date.now() + 3600_000).toISOString(),
    },
  };
}

export function validateUserPreferencesV2(
  raw: unknown,
): V2ValidationResult<UserPreferencesDTO> {
  if (
    !isRecord(raw) ||
    (raw.preferred_locale !== 'vi' &&
      raw.preferred_locale !== 'en' &&
      raw.locale !== 'vi' &&
      raw.locale !== 'en')
  ) {
    return { ok: false, reason: 'Malformed UserPreferencesDTO' };
  }
  const preferred_locale =
    raw.preferred_locale === 'en' || raw.locale === 'en' ? 'en' : 'vi';
  return {
    ok: true,
    data: {
      preferred_locale,
      default_cloud_text_consent: Boolean(raw.default_cloud_text_consent),
      default_cloud_image_consent: Boolean(raw.default_cloud_image_consent),
      default_cloud_audio_consent: Boolean(raw.default_cloud_audio_consent),
      updated_at:
        typeof raw.updated_at === 'string'
          ? raw.updated_at
          : new Date().toISOString(),
    },
  };
}

export function validateLogoutV2(
  raw: unknown,
): V2ValidationResult<LogoutResponse> {
  if (!isRecord(raw) || raw.status !== 'logged_out') {
    return { ok: false, reason: 'Expected status="logged_out"' };
  }
  return { ok: true, data: { status: 'logged_out' } };
}

export function validateCapabilitiesV2(
  raw: unknown,
): V2ValidationResult<CapabilitiesV2Response> {
  if (!isRecord(raw)) {
    return { ok: false, reason: 'Capabilities response must be an object' };
  }
  const leak = hasLeakedSecretKey(raw);
  if (leak) {
    return {
      ok: false,
      reason: `Capabilities response leaked forbidden key '${leak}'`,
    };
  }
  if (raw.contract_version !== 'sw-api-v2') {
    return {
      ok: false,
      reason: `Expected contract_version="sw-api-v2", received '${String(raw.contract_version)}'`,
    };
  }
  if (
    !isRecord(raw.endpoint_limits_bytes) ||
    !Array.isArray(raw.features) ||
    !Array.isArray(raw.providers)
  ) {
    return {
      ok: false,
      reason: 'Missing endpoint_limits_bytes, features, or providers in CapabilitiesV2Response',
    };
  }
  return { ok: true, data: raw as unknown as CapabilitiesV2Response };
}

export function validateVisualAssetV2(
  raw: unknown,
): V2ValidationResult<VisualAssetV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.visual_asset_id !== 'string' ||
    !raw.visual_asset_id.trim() ||
    typeof raw.byte_length !== 'number' ||
    typeof raw.width_px !== 'number' ||
    typeof raw.height_px !== 'number'
  ) {
    return { ok: false, reason: 'Malformed VisualAssetV2Response' };
  }
  return { ok: true, data: raw as unknown as VisualAssetV2Response };
}

export function validateAudioArtifactV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.audio_artifact_id !== 'string' ||
    !raw.audio_artifact_id.trim() ||
    (raw.part !== 'part1' && raw.part !== 'part2' && raw.part !== 'part3') ||
    typeof raw.byte_length !== 'number' ||
    (raw.duration_ms !== null && typeof raw.duration_ms !== 'number')
  ) {
    return { ok: false, reason: 'Malformed AudioArtifactV2Response' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeAudioArtifactV2Response,
  };
}

export function validateCreateSubmissionReceiptV2(
  raw: unknown,
): V2ValidationResult<CreateSubmissionV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.submission_id !== 'string' ||
    !raw.submission_id.trim() ||
    (raw.skill !== 'writing' && raw.skill !== 'speaking') ||
    typeof raw.task !== 'string'
  ) {
    return { ok: false, reason: 'Malformed CreateSubmissionV2Response' };
  }
  return { ok: true, data: raw as unknown as CreateSubmissionV2Response };
}

export function validateCreateAssessmentReceiptV2(
  raw: unknown,
): V2ValidationResult<CreateAssessmentV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.assessment_id !== 'string' ||
    !raw.assessment_id.trim() ||
    typeof raw.job_id !== 'string' ||
    !raw.job_id.trim() ||
    typeof raw.submission_id !== 'string' ||
    !raw.submission_id.trim() ||
    typeof raw.state !== 'string' ||
    !VALID_JOB_STATES.has(raw.state)
  ) {
    return { ok: false, reason: 'Malformed CreateAssessmentV2Response' };
  }
  return { ok: true, data: raw as unknown as CreateAssessmentV2Response };
}

export function validateJobStatusV2(
  raw: unknown,
): V2ValidationResult<JobStatusV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.job_id !== 'string' ||
    typeof raw.assessment_id !== 'string' ||
    typeof raw.submission_id !== 'string' ||
    typeof raw.state !== 'string' ||
    !VALID_JOB_STATES.has(raw.state)
  ) {
    return { ok: false, reason: 'Malformed JobStatusV2Response' };
  }
  return { ok: true, data: raw as unknown as JobStatusV2Response };
}

export function validateAssessmentV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeAssessmentV2Response | AssessmentV2Response> {
  if (!isRecord(raw)) {
    return { ok: false, reason: 'Assessment response must be an object' };
  }
  if (
    typeof raw.assessment_id !== 'string' ||
    !raw.assessment_id.trim() ||
    typeof raw.submission_id !== 'string' ||
    !raw.submission_id.trim() ||
    (raw.skill !== 'writing' && raw.skill !== 'speaking') ||
    typeof raw.quality !== 'string' ||
    !VALID_QUALITIES.has(raw.quality) ||
    raw.is_four_skill_ielts_overall !== false ||
    !Array.isArray(raw.criteria) ||
    !Array.isArray(raw.evidence) ||
    !Array.isArray(raw.limitations)
  ) {
    return { ok: false, reason: 'Malformed AssessmentV2Response core fields' };
  }

  const overallCheck = validateBandScoreOrNullV2(raw.overall_estimate);
  if (!overallCheck.ok) {
    return { ok: false, reason: `overall_estimate: ${overallCheck.reason}` };
  }

  // Single-question Speaking invariant: overall_estimate MUST be null
  if (raw.assessment_scope === 'single_question' && raw.overall_estimate !== null) {
    return {
      ok: false,
      reason: 'Contract violation: single_question Speaking assessment cannot have non-null overall_estimate',
    };
  }

  for (const crit of raw.criteria) {
    if (
      !isRecord(crit) ||
      typeof crit.code !== 'string' ||
      !VALID_CRITERIA.has(crit.code) ||
      typeof crit.rationale !== 'string'
    ) {
      return { ok: false, reason: 'Malformed CriterionEvaluation entry' };
    }
    const bandCheck = validateBandScoreOrNullV2(crit.band);
    if (!bandCheck.ok) {
      return {
        ok: false,
        reason: `Criterion ${crit.code}: ${bandCheck.reason}`,
      };
    }
  }

  // Visual grounding missing/unverified invariant: TA and overall_estimate MUST be null
  if (isRecord(raw.visual_grounding)) {
    const gs = raw.visual_grounding.grounding_status;
    if (
      (gs === 'missing_visual_incomplete' || gs === 'unverified_incomplete') &&
      raw.overall_estimate !== null
    ) {
      return {
        ok: false,
        reason: `Contract violation: visual grounding '${gs}' must withhold overall_estimate as null`,
      };
    }
  }

  return {
    ok: true,
    data: raw as unknown as CustomPracticeAssessmentV2Response,
  };
}

export function validateWritingCompositeV2(
  raw: unknown,
): V2ValidationResult<WritingCompositeV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.composite_id !== 'string' ||
    raw.skill !== 'writing' ||
    raw.weight_policy !== 'sw-writing-1to2-v1' ||
    raw.rounding_version !== 'sw-rounding-v1' ||
    raw.is_four_skill_ielts_overall !== false
  ) {
    return { ok: false, reason: 'Malformed WritingCompositeV2Response' };
  }
  const t1 = validateBandScoreOrNullV2(raw.task1_band);
  const t2 = validateBandScoreOrNullV2(raw.task2_band);
  const est = validateBandScoreOrNullV2(raw.writing_band_estimate);
  if (!t1.ok || t1.data === null || !t2.ok || t2.data === null || !est.ok || est.data === null) {
    return {
      ok: false,
      reason: 'WritingCompositeV2Response requires valid non-null half-bands for Task 1, Task 2, and composite estimate',
    };
  }
  return { ok: true, data: raw as unknown as WritingCompositeV2Response };
}

export function validateQuestionBankListV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeQuestionBankListV2Response> {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return { ok: false, reason: 'Malformed QuestionBankListV2Response' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeQuestionBankListV2Response,
  };
}

export function validateQuestionBankItemV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeQuestionBankItemV2> {
  if (
    !isRecord(raw) ||
    typeof raw.question_id !== 'string' ||
    !raw.question_id.trim() ||
    (raw.skill !== 'writing' && raw.skill !== 'speaking') ||
    typeof raw.prompt !== 'string'
  ) {
    return { ok: false, reason: 'Malformed QuestionBankItemV2' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeQuestionBankItemV2,
  };
}

export function validateDeleteQuestionV2(
  raw: unknown,
): V2ValidationResult<DeleteQuestionV2Response> {
  if (!isRecord(raw) || typeof raw.question_id !== 'string' || raw.deleted !== true) {
    return { ok: false, reason: 'Malformed DeleteQuestionV2Response' };
  }
  return { ok: true, data: raw as unknown as DeleteQuestionV2Response };
}

export function validateMediaDeleteReceiptV2(
  raw: unknown,
): V2ValidationResult<MediaDeleteReceiptV2Response> {
  if (!isRecord(raw) || typeof raw.asset_id !== 'string') {
    return { ok: false, reason: 'Malformed MediaDeleteReceiptV2Response' };
  }
  return { ok: true, data: raw as unknown as MediaDeleteReceiptV2Response };
}

export function validateSubmissionHistoryV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeSubmissionHistoryListV2Response> {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return { ok: false, reason: 'Malformed SubmissionHistoryListV2Response' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeSubmissionHistoryListV2Response,
  };
}

export function validateSubmissionSnapshotV2(
  raw: unknown,
): V2ValidationResult<CustomPracticeSubmissionSnapshotV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.submission_id !== 'string' ||
    (raw.skill !== 'writing' && raw.skill !== 'speaking')
  ) {
    return { ok: false, reason: 'Malformed SubmissionSnapshotV2Response' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeSubmissionSnapshotV2Response,
  };
}

export function validateAssessmentHistoryV2(
  raw: unknown,
): V2ValidationResult<
  CustomPracticeAssessmentHistoryListV2Response | AssessmentHistoryListV2Response
> {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return { ok: false, reason: 'Malformed AssessmentHistoryListV2Response' };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticeAssessmentHistoryListV2Response,
  };
}

export function validateByokConnectionListV2(
  raw: unknown,
): V2ValidationResult<ByokConnectionListV2Response> {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return { ok: false, reason: 'Malformed ByokConnectionListV2Response' };
  }
  const leak = hasLeakedSecretKey(raw);
  if (leak) {
    return { ok: false, reason: `BYOK list leaked forbidden secret key '${leak}'` };
  }
  return { ok: true, data: raw as unknown as ByokConnectionListV2Response };
}

export function validateByokConnectionV2(
  raw: unknown,
): V2ValidationResult<ByokConnectionV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.connection_id !== 'string' ||
    raw.masked_key !== '****'
  ) {
    return {
      ok: false,
      reason: 'Malformed ByokConnectionV2Response or unmasked key',
    };
  }
  const leak = hasLeakedSecretKey(raw);
  if (leak) {
    return { ok: false, reason: `BYOK response leaked secret key '${leak}'` };
  }
  return { ok: true, data: raw as unknown as ByokConnectionV2Response };
}

export function validateByokVerifyV2(
  raw: unknown,
): V2ValidationResult<ByokVerifyV2Response> {
  if (!isRecord(raw) || typeof raw.connection_id !== 'string') {
    return { ok: false, reason: 'Malformed ByokVerifyV2Response' };
  }
  return { ok: true, data: raw as unknown as ByokVerifyV2Response };
}

export function validateByokDisconnectV2(
  raw: unknown,
): V2ValidationResult<ByokDisconnectV2Response> {
  if (!isRecord(raw) || raw.status !== 'disconnected') {
    return { ok: false, reason: 'Malformed ByokDisconnectV2Response' };
  }
  return { ok: true, data: raw as unknown as ByokDisconnectV2Response };
}

export function validatePrivacyExportV2(
  raw: unknown,
): V2ValidationResult<CustomPracticePrivacyExportV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.export_receipt_id !== 'string' ||
    !isRecord(raw.user)
  ) {
    return { ok: false, reason: 'Malformed PrivacyExportV2Response' };
  }
  const leak = hasLeakedSecretKey(raw);
  if (leak) {
    return { ok: false, reason: `Privacy export leaked secret '${leak}'` };
  }
  return {
    ok: true,
    data: raw as unknown as CustomPracticePrivacyExportV2Response,
  };
}

export function validatePrivacyDeleteV2(
  raw: unknown,
): V2ValidationResult<PrivacyDeleteReceiptV2Response> {
  if (
    !isRecord(raw) ||
    typeof raw.erasure_receipt_id !== 'string' ||
    (raw.status !== 'erased' && raw.status !== 'pending_cleanup')
  ) {
    return { ok: false, reason: 'Malformed PrivacyDeleteReceiptV2Response' };
  }
  return { ok: true, data: raw as unknown as PrivacyDeleteReceiptV2Response };
}

export function validateDisputeListV2(
  raw: unknown,
): V2ValidationResult<DisputeListV2Response> {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return { ok: false, reason: 'Malformed DisputeListV2Response' };
  }
  return { ok: true, data: raw as unknown as DisputeListV2Response };
}

export function validateCreateDisputeV2(
  raw: unknown,
): V2ValidationResult<CreateDisputeResponse> {
  if (!isRecord(raw) || typeof raw.dispute_id !== 'string') {
    return { ok: false, reason: 'Malformed CreateDisputeResponse' };
  }
  return { ok: true, data: raw as unknown as CreateDisputeResponse };
}

export function validateAdminProvidersV2(
  raw: unknown,
): V2ValidationResult<AdminProvidersV2Response> {
  if (!isRecord(raw) || !Array.isArray(raw.providers)) {
    return { ok: false, reason: 'Malformed AdminProvidersV2Response' };
  }
  return { ok: true, data: raw as unknown as AdminProvidersV2Response };
}

/* ==========================================================================
   Conditional Typed Request Builders (Zero question_source / assessment_mode)
   ========================================================================== */

export type WritingSubmissionBuilderInput =
  | {
      readonly kind: 'academic_task1';
      readonly mode: PracticeMode;
      readonly answer: string;
      readonly prompt?: string | null;
      readonly promptId?: string | null;
      readonly promptVersion?: string | null;
      readonly customQuestionId?: string | null;
      readonly promptTitle?: string | null;
      readonly stimulusSource: StimulusSource;
      readonly approvedStimulusId?: string | null;
      readonly visualAssetId?: string | null;
      readonly visualPromptTranscriptionConfirmed?: boolean | null;
      readonly sessionId?: string | null;
      readonly consent: WritingConsentV2;
      readonly providerId?: string | null;
      readonly locale?: 'vi' | 'en' | null;
      readonly useExtendedProfile: boolean;
    }
  | {
      readonly kind: 'gt_task1';
      readonly mode: PracticeMode;
      readonly answer: string;
      readonly prompt?: string | null;
      readonly promptId?: string | null;
      readonly promptVersion?: string | null;
      readonly customQuestionId?: string | null;
      readonly promptTitle?: string | null;
      readonly gtLetterContext?: GtLetterContextDTO | null;
      readonly sessionId?: string | null;
      readonly consent: WritingConsentV2;
      readonly providerId?: string | null;
      readonly locale?: 'vi' | 'en' | null;
      readonly useExtendedProfile: boolean;
    }
  | {
      readonly kind: 'task2';
      readonly module: WritingModule;
      readonly mode: PracticeMode;
      readonly answer: string;
      readonly prompt?: string | null;
      readonly promptId?: string | null;
      readonly promptVersion?: string | null;
      readonly customQuestionId?: string | null;
      readonly promptTitle?: string | null;
      readonly sessionId?: string | null;
      readonly consent: WritingConsentV2;
      readonly providerId?: string | null;
      readonly locale?: 'vi' | 'en' | null;
      readonly useExtendedProfile: boolean;
    };

export function buildWritingSubmissionV2Payload(
  input: WritingSubmissionBuilderInput,
): V2ValidationResult<
  CreateWritingSubmissionV2Request | CustomPracticeCreateWritingSubmissionV2Request
> {
  // Never trim or normalize input.answer! Validate non-whitespace separately.
  if (typeof input.answer !== 'string' || input.answer.trim().length === 0) {
    return {
      ok: false,
      reason: 'Bài viết đang để trống hoặc chỉ chứa khoảng trắng.',
    };
  }

  const hasCustomQuestion =
    typeof input.customQuestionId === 'string' &&
    input.customQuestionId.trim().length > 0;
  const hasInlinePrompt =
    typeof input.prompt === 'string' && input.prompt.trim().length > 0;

  if (!hasCustomQuestion && !hasInlinePrompt) {
    return {
      ok: false,
      reason: 'Cần có nội dung đề bài tiếng Anh hoặc liên kết đề đã lưu hợp lệ.',
    };
  }

  if (hasCustomQuestion && !input.useExtendedProfile) {
    return {
      ok: false,
      reason: 'Đề tự tạo đã lưu yêu cầu hồ sơ giao thức custom-practice-v1.',
    };
  }

  const baseCommon: Record<string, unknown> = {
    mode: input.mode,
    answer: input.answer,
    consent: {
      cloud_text: Boolean(input.consent.cloud_text),
      cloud_image: Boolean(input.consent.cloud_image),
    },
  };

  if (hasCustomQuestion) {
    baseCommon.custom_question_id = input.customQuestionId!.trim();
  } else {
    baseCommon.prompt = input.prompt!;
  }
  if (input.promptId) baseCommon.prompt_id = input.promptId;
  if (input.promptVersion) baseCommon.prompt_version = input.promptVersion;
  if (input.sessionId) baseCommon.session_id = input.sessionId;
  if (input.providerId) baseCommon.provider_id = input.providerId;
  if (input.locale) baseCommon.locale = input.locale;
  if (input.useExtendedProfile && input.promptTitle && input.promptTitle.trim()) {
    baseCommon.prompt_title = input.promptTitle.trim();
  }

  if (input.kind === 'academic_task1') {
    if (
      input.stimulusSource === 'private_upload' &&
      (!input.visualAssetId || !input.visualAssetId.trim())
    ) {
      return {
        ok: false,
        reason: 'Chế độ tải ảnh biểu đồ riêng cần tệp ảnh đã tải lên thành công (hoặc chuyển sang nộp không ảnh).',
      };
    }
    if (
      input.stimulusSource === 'approved_dataset' &&
      (!input.approvedStimulusId || !input.approvedStimulusId.trim())
    ) {
      return {
        ok: false,
        reason: 'Thiếu mã biểu đồ chuẩn trong đề (approved_stimulus_id).',
      };
    }
    const payload: Record<string, unknown> = {
      ...baseCommon,
      module: 'academic',
      task: 'task1',
      task_subtype: 'academic_visual_report',
      stimulus_source: input.stimulusSource,
    };
    if (input.stimulusSource === 'private_upload') {
      payload.visual_asset_id = input.visualAssetId!.trim();
      if (
        input.useExtendedProfile &&
        typeof input.visualPromptTranscriptionConfirmed === 'boolean'
      ) {
        payload.visual_prompt_transcription_confirmed =
          input.visualPromptTranscriptionConfirmed;
      }
    } else if (input.stimulusSource === 'approved_dataset') {
      payload.approved_stimulus_id = input.approvedStimulusId!.trim();
    }
    return checkJsonByteLimit(
      payload as unknown as CustomPracticeCreateWritingSubmissionV2Request,
    );
  }

  if (input.kind === 'gt_task1') {
    if (!hasCustomQuestion) {
      const ctx = input.gtLetterContext;
      if (
        !ctx ||
        !ctx.purpose.trim() ||
        !Array.isArray(ctx.required_bullets) ||
        ctx.required_bullets.filter((b) => b.trim().length > 0).length === 0 ||
        (ctx.expected_register !== 'formal' &&
          ctx.expected_register !== 'semi_formal' &&
          ctx.expected_register !== 'informal')
      ) {
        return {
          ok: false,
          reason:
            'Bài thư General Training Task 1 yêu cầu đủ mục đích thư, sắc thái văn phong và ít nhất 1 ý bắt buộc.',
        };
      }
    }
    const payload: Record<string, unknown> = {
      ...baseCommon,
      module: 'general_training',
      task: 'task1',
      task_subtype: 'gt_letter',
      ...(input.gtLetterContext
        ? {
            gt_letter_context: {
              purpose: input.gtLetterContext.purpose.trim(),
              expected_register: input.gtLetterContext.expected_register,
              required_bullets: input.gtLetterContext.required_bullets
                .map((b) => b.trim())
                .filter((b) => b.length > 0),
            },
          }
        : {}),
    };
    return checkJsonByteLimit(
      payload as unknown as CustomPracticeCreateWritingSubmissionV2Request,
    );
  }

  const payload: Record<string, unknown> = {
    ...baseCommon,
    module: input.module,
    task: 'task2',
    task_subtype: input.module === 'academic' ? 'academic_essay' : 'gt_essay',
  };
  return checkJsonByteLimit(
    payload as unknown as CustomPracticeCreateWritingSubmissionV2Request,
  );
}

export interface SpeakingPartBuilderInput {
  readonly part: SpeakingPart;
  readonly prompt: string;
  readonly audioArtifactId: string;
  readonly questionId?: string | null;
  readonly questionVersion?: string | null;
  readonly questionItemId?: string | null;
  readonly orderedQuestions?: ReadonlyArray<{
    readonly question_item_id: string;
    readonly position: number;
    readonly text: string;
  }> | null;
  readonly topicContext?: string | null;
  readonly cueCardTopic?: string | null;
  readonly cueCardBullets?: ReadonlyArray<string> | null;
  readonly preparationSeconds?: number | null;
}

export interface SpeakingSubmissionBuilderInput {
  readonly task: 'part1' | 'part2' | 'part3' | 'speaking_full';
  readonly assessmentScope: 'single_question' | 'single_part' | 'full_speaking';
  readonly mode: PracticeMode;
  readonly parts: ReadonlyArray<SpeakingPartBuilderInput>;
  readonly consent: SpeakingConsentV2;
  readonly customQuestionId?: string | null;
  readonly promptTitle?: string | null;
  readonly byokConnectionId?: string | null;
  readonly providerId?: string | null;
  readonly locale?: 'vi' | 'en' | null;
  readonly useExtendedProfile: boolean;
}

export function buildSpeakingSubmissionV2Payload(
  input: SpeakingSubmissionBuilderInput,
): V2ValidationResult<
  CreateSpeakingSubmissionV2Request | CustomPracticeCreateSpeakingSubmissionV2Request
> {
  if (input.assessmentScope === 'single_question') {
    if (!input.useExtendedProfile) {
      return {
        ok: false,
        reason: 'Chế độ luyện lẻ 1 câu Speaking yêu cầu hồ sơ custom-practice-v1.',
      };
    }
    if (input.task === 'part2' || input.task === 'speaking_full') {
      return {
        ok: false,
        reason: 'Luyện lẻ 1 câu chỉ áp dụng cho Part 1 hoặc Part 3 (Part 2 Cue Card chấm theo trọn phần).',
      };
    }
    if (input.parts.length !== 1 || input.parts[0].part !== input.task) {
      return {
        ok: false,
        reason: 'Luyện lẻ 1 câu yêu cầu đúng 1 bản thu âm khớp phần thi đang chọn.',
      };
    }
    if (!input.parts[0].questionItemId || !input.parts[0].audioArtifactId) {
      return {
        ok: false,
        reason: 'Thiếu mã câu hỏi hoặc mã bản thu âm gắn kết (audio_artifact_id).',
      };
    }
  }

  if (input.task === 'speaking_full') {
    if (input.parts.length !== 3) {
      return {
        ok: false,
        reason: 'Bài thi thử Full Speaking yêu cầu đủ 3 bản thu âm riêng biệt cho Part 1, Part 2 và Part 3.',
      };
    }
    const seenParts = new Set<string>();
    const seenArtifacts = new Set<string>();
    for (const p of input.parts) {
      if (!p.audioArtifactId || !p.audioArtifactId.trim()) {
        return {
          ok: false,
          reason: `Thiếu bản thu âm hợp lệ cho ${p.part.toUpperCase()}.`,
        };
      }
      if (seenParts.has(p.part)) {
        return { ok: false, reason: `Trùng lặp phần thi ${p.part} trong bài nộp.` };
      }
      if (seenArtifacts.has(p.audioArtifactId)) {
        return {
          ok: false,
          reason: 'Mỗi Part trong Full Speaking phải có một bản thu âm độc lập (không dùng chung tệp âm thanh).',
        };
      }
      seenParts.add(p.part);
      seenArtifacts.add(p.audioArtifactId);
    }
    if (!seenParts.has('part1') || !seenParts.has('part2') || !seenParts.has('part3')) {
      return {
        ok: false,
        reason: 'Full Speaking bắt buộc bao gồm đủ Part 1, Part 2 và Part 3.',
      };
    }
  } else if (input.parts.length !== 1 || input.parts[0].part !== input.task) {
    return {
      ok: false,
      reason: 'Phiên luyện Speaking theo Part yêu cầu đúng 1 bản thu khớp Part đã chọn.',
    };
  }

  const wireParts = input.parts.map((p) => {
    const item: Record<string, unknown> = {
      part: p.part,
      prompt: p.prompt,
      audio_artifact_id: p.audioArtifactId,
    };
    if (p.questionId) item.question_id = p.questionId;
    if (p.questionVersion) item.question_version = p.questionVersion;

    if (input.useExtendedProfile) {
      if (p.questionItemId) {
        item.question_item_id = p.questionItemId;
      }
      if (
        input.task !== 'speaking_full' &&
        p.part === 'part2' &&
        p.cueCardTopic &&
        p.cueCardBullets &&
        p.cueCardBullets.length > 0
      ) {
        item.cue_card_topic = p.cueCardTopic;
        item.cue_card_bullets = [...p.cueCardBullets];
        item.preparation_seconds = p.preparationSeconds ?? 60;
      } else if (
        input.assessmentScope !== 'single_question' &&
        p.part !== 'part2' &&
        p.orderedQuestions &&
        p.orderedQuestions.length > 0
      ) {
        item.questions = p.orderedQuestions.map((oq) => ({
          question_item_id: oq.question_item_id,
          position: oq.position,
          text: oq.text,
        }));
      }
      if (p.part === 'part3' && p.topicContext && p.topicContext.trim()) {
        item.topic_context = p.topicContext.trim();
      }
    }
    return item;
  });

  const payload: Record<string, unknown> = {
    task: input.task,
    mode: input.mode,
    parts: wireParts,
    consent: {
      cloud_text: Boolean(input.consent.cloud_text),
      cloud_audio: Boolean(input.consent.cloud_audio),
    },
  };
  if (input.byokConnectionId) payload.byok_connection_id = input.byokConnectionId;
  if (input.providerId) payload.provider_id = input.providerId;
  if (input.locale) payload.locale = input.locale;
  if (input.useExtendedProfile) {
    payload.assessment_scope =
      input.task === 'speaking_full' ? 'full_speaking' : input.assessmentScope;
    if (input.customQuestionId) payload.custom_question_id = input.customQuestionId;
    if (input.promptTitle && input.promptTitle.trim()) {
      payload.prompt_title = input.promptTitle.trim();
    }
  }

  return checkJsonByteLimit(
    payload as unknown as CustomPracticeCreateSpeakingSubmissionV2Request,
  );
}

export function buildCreateAssessmentV2Payload(
  submissionId: string,
): V2ValidationResult<CreateAssessmentV2Request> {
  if (!submissionId || !submissionId.trim()) {
    return { ok: false, reason: 'Thiếu mã bài nộp (submission_id) hợp lệ.' };
  }
  // Exact literal body {"submission_id": "<uuid>"} - NEVER include assessment_mode!
  return { ok: true, data: { submission_id: submissionId.trim() } };
}

export function buildWritingCompositeV2Payload(input: {
  task1AssessmentId: string;
  task2AssessmentId: string;
  sessionId?: string | null;
}): V2ValidationResult<CreateWritingCompositeV2Request> {
  if (!input.task1AssessmentId.trim() || !input.task2AssessmentId.trim()) {
    return {
      ok: false,
      reason: 'Cần đủ cả 2 mã bài chấm Task 1 và Task 2 hợp lệ để tính điểm gộp 1:2.',
    };
  }
  if (input.task1AssessmentId.trim() === input.task2AssessmentId.trim()) {
    return {
      ok: false,
      reason: 'Mã bài chấm Task 1 và Task 2 phải thuộc hai bài nộp riêng biệt.',
    };
  }
  return {
    ok: true,
    data: {
      task1_assessment_id: input.task1AssessmentId.trim(),
      task2_assessment_id: input.task2AssessmentId.trim(),
      ...(input.sessionId ? { session_id: input.sessionId } : {}),
    },
  };
}

function checkJsonByteLimit<T>(payload: T): V2ValidationResult<T> {
  const bytes = new TextEncoder().encode(JSON.stringify(payload)).byteLength;
  if (bytes > SW_API_V2_DEFAULT_JSON_LIMIT_BYTES) {
    return {
      ok: false,
      reason: `Dữ liệu bài nộp vượt giới hạn 64 KiB (${bytes} / ${SW_API_V2_DEFAULT_JSON_LIMIT_BYTES} bytes). Vui lòng rút gọn bớt nội dung văn bản.`,
    };
  }
  return { ok: true, data: payload };
}

/* ==========================================================================
   Localized Human-Friendly V2 Error Classification & Recovery Guidance
   ========================================================================== */

export type V2ErrorCategory =
  | 'unauthorized'
  | 'invitation_required'
  | 'csrf_invalid'
  | 'consent_required'
  | 'forbidden'
  | 'not_found'
  | 'profile_mismatch'
  | 'idempotency_conflict'
  | 'idempotency_in_progress'
  | 'result_not_ready'
  | 'visual_in_use'
  | 'audio_binding_mismatch'
  | 'byok_blocked'
  | 'validation_error'
  | 'payload_too_large'
  | 'rate_limited'
  | 'capability_disabled'
  | 'contract_violation'
  | 'network_timeout'
  | 'server_error';

export interface ClassifiedV2Error {
  readonly category: V2ErrorCategory;
  readonly httpStatus: number | null;
  readonly code: string;
  readonly rawMessage: string;
  readonly userTitleVi: string;
  readonly userMessageVi: string;
  readonly recoveryHintVi: string;
  readonly retryable: boolean;
  readonly retryAfterSeconds: number | null;
  readonly requestId: string | null;
  readonly details: ReadonlyArray<{ readonly field: string; readonly issue: string }>;
}

export function classifyV2HttpError(params: {
  httpStatus: number | null;
  body: unknown;
  retryAfterHeader?: string | null;
  networkFailureKind?: 'timeout' | 'offline' | 'network';
}): ClassifiedV2Error {
  let retryAfterSeconds: number | null = null;
  if (params.retryAfterHeader) {
    const n = Number(params.retryAfterHeader);
    if (Number.isFinite(n) && n >= 0) {
      retryAfterSeconds = Math.ceil(n);
    } else {
      const parsedDate = Date.parse(params.retryAfterHeader);
      if (!Number.isNaN(parsedDate)) {
        retryAfterSeconds = Math.max(0, Math.ceil((parsedDate - Date.now()) / 1000));
      }
    }
  }

  if (params.httpStatus === null) {
    const isTimeout = params.networkFailureKind === 'timeout';
    return {
      category: 'network_timeout',
      httpStatus: null,
      code: isTimeout ? 'request_timeout' : 'network_unreachable',
      rawMessage: isTimeout ? 'Request timed out' : 'Network unreachable',
      userTitleVi: isTimeout
        ? 'Chưa nhận được phản hồi kịp thời từ máy chủ'
        : 'Không thể kết nối tới máy chủ chấm điểm',
      userMessageVi:
        'Bài làm của bạn vẫn được giữ an toàn trên thiết bị này. Chưa rõ máy chủ đã ghi nhận yêu cầu trước khi đứt kết nối hay chưa.',
      recoveryHintVi:
        'Bấm thử đồng bộ lại bằng đúng mã giao dịch cũ để tránh tạo bài nộp trùng lặp.',
      retryable: true,
      retryAfterSeconds,
      requestId: null,
      details: [],
    };
  }

  const errObj =
    isRecord(params.body) && isRecord(params.body.error) ? params.body.error : null;
  const code =
    errObj && typeof errObj.code === 'string'
      ? errObj.code
      : `http_${params.httpStatus}`;
  const rawMessage =
    errObj && typeof errObj.message === 'string'
      ? errObj.message
      : `HTTP ${params.httpStatus}`;
  const retryable =
    errObj && typeof errObj.retryable === 'boolean'
      ? errObj.retryable
      : params.httpStatus === 429 || params.httpStatus >= 500;
  const requestId =
    errObj && typeof errObj.request_id === 'string' ? errObj.request_id : null;
  const details =
    errObj && Array.isArray(errObj.details)
      ? errObj.details
          .filter(isRecord)
          .map((d) => ({
            field: typeof d.field === 'string' ? d.field : 'payload',
            issue: typeof d.issue === 'string' ? d.issue : 'invalid',
          }))
      : [];

  if (params.httpStatus === 401 || code === 'unauthenticated' || code === 'invalid_credentials') {
    return {
      category: 'unauthorized',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi:
        code === 'invalid_credentials'
          ? 'Thông tin đăng nhập chưa chính xác'
          : 'Phiên đăng nhập đã hết hạn',
      userMessageVi:
        code === 'invalid_credentials'
          ? 'Email hoặc mật khẩu chưa khớp với tài khoản học viên đã cấp phát.'
          : 'Phiên làm việc đã hết hiệu lực. Bản nháp trên trình duyệt của bạn vẫn được bảo toàn.',
      recoveryHintVi: 'Vui lòng đăng nhập lại để tiếp tục gửi bài chấm.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code === 'invitation_required') {
    return {
      category: 'invitation_required',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Tài khoản cần mã mời kích hoạt',
      userMessageVi:
        'Tài khoản này yêu cầu nhập đúng mã mời học viên trong lần đăng nhập này.',
      recoveryHintVi: 'Nhập mã mời được cấp hoặc dùng Không gian Demo tách biệt.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code.includes('csrf')) {
    return {
      category: 'csrf_invalid',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Mã bảo vệ phiên làm việc vừa thay đổi',
      userMessageVi: 'Phiên bảo mật vừa được làm mới nên thao tác vừa rồi chưa được thực thi.',
      recoveryHintVi: 'Bài làm vẫn nguyên vẹn. Hãy bấm thực hiện lại một lần nữa.',
      retryable: true,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (
    code === 'consent_required' ||
    code === 'image_consent_required' ||
    code === 'audio_consent_required'
  ) {
    return {
      category: 'consent_required',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Cần xác nhận quyền xử lý dữ liệu cho lượt nộp này',
      userMessageVi:
        'Trợ lý chấm điểm đang chọn cần sự đồng ý gửi dữ liệu bài viết, ảnh biểu đồ hoặc âm thanh của bạn.',
      recoveryHintVi:
        'Kiểm tra lại hộp xác nhận quyền xử lý dữ liệu ngay phía trên nút Nộp bài.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code === 'api_profile_required' || code === 'unsupported_api_profile') {
    return {
      category: 'profile_mismatch',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Không khớp cấu hình hồ sơ giao thức API',
      userMessageVi:
        'Tính năng luyện đề tự tạo hoặc câu hỏi lẻ cần bật hồ sơ mở rộng custom-practice-v1 đồng nhất.',
      recoveryHintVi:
        'Kiểm tra cấu hình hồ sơ API hoặc chuyển về chế độ luyện đề chuẩn trong danh mục.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (
    code === 'audio_question_mismatch' ||
    code === 'stale_question_audio_mismatch' ||
    code === 'artifact_part_mismatch' ||
    code === 'audio_duration_unverifiable'
  ) {
    return {
      category: 'audio_binding_mismatch',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Bản thu âm không khớp với câu hỏi hiện tại',
      userMessageVi:
        code === 'audio_duration_unverifiable'
          ? 'Máy chủ không xác minh được thời lượng của tệp âm thanh này.'
          : 'Nội dung câu hỏi hoặc phần thi đã thay đổi sau khi bạn thu âm.',
      recoveryHintVi:
        'Vui lòng thu âm lượt mới hoặc tải tệp âm thanh hợp lệ khớp đúng câu hỏi đang mở.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code === 'visual_asset_in_use') {
    return {
      category: 'visual_in_use',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Ảnh biểu đồ đang được dùng bởi một bài đang chấm',
      userMessageVi:
        'Hiện có một bài nộp đang xếp hàng hoặc đang chấm sử dụng ảnh biểu đồ này nên chưa thể xóa ngay.',
      recoveryHintVi: 'Đợi tiến trình chấm hoàn tất rồi thử xóa hoặc thay ảnh lại.',
      retryable: true,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code === 'idempotency_conflict') {
    return {
      category: 'idempotency_conflict',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Phát hiện xung đột mã giao dịch bài nộp',
      userMessageVi:
        'Nội dung bài làm đã thay đổi so với yêu cầu trước đó trên cùng một mã giao dịch.',
      recoveryHintVi: 'Hệ thống đã giữ nguyên bài làm; bấm Nộp lại để tạo lượt nộp mới an toàn.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (code === 'idempotency_in_progress') {
    return {
      category: 'idempotency_in_progress',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Yêu cầu trước đó đang được máy chủ xử lý',
      userMessageVi: 'Máy chủ đang hoàn tất đúng thao tác bạn vừa gửi.',
      recoveryHintVi: 'Vui lòng chờ vài giây rồi kiểm tra lại trạng thái.',
      retryable: true,
      retryAfterSeconds: retryAfterSeconds ?? 2,
      requestId,
      details,
    };
  }

  if (code === 'result_not_ready' || (params.httpStatus === 409 && code.includes('not_ready'))) {
    return {
      category: 'result_not_ready',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Báo cáo kết quả đang được hoàn tất',
      userMessageVi: 'Tiến trình chấm đang ghi kết quả cuối cùng, vui lòng chờ giây lát.',
      recoveryHintVi: 'Hệ thống sẽ tự động kiểm tra lại ngay sau ít giây.',
      retryable: true,
      retryAfterSeconds: retryAfterSeconds ?? 2,
      requestId,
      details,
    };
  }

  if (code === 'byok_disconnected' || code === 'paid_s0_prosody_blocked') {
    return {
      category: 'byok_blocked',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi:
        code === 'paid_s0_prosody_blocked'
          ? 'Đã chặn gói trả phí Azure S0 để bảo vệ chi phí của bạn'
          : 'Kết nối Azure Speech F0 hiện đã ngắt',
      userMessageVi:
        code === 'paid_s0_prosody_blocked'
          ? 'LumiBand chỉ cho phép gói miễn phí Azure Speech F0, không gọi sang gói S0 trả phí.'
          : 'Khóa kết nối chấm phát âm đã ngắt hoặc cần xác minh lại trên trang Cài đặt chấm.',
      recoveryHintVi:
        'Kiểm tra kết nối Azure Speech F0 hoặc tiếp tục chấm các tiêu chí ngôn ngữ không kèm điểm Phát âm.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 413 || code === 'payload_too_large') {
    return {
      category: 'payload_too_large',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Dung lượng dữ liệu vượt giới hạn cho phép',
      userMessageVi:
        'Giới hạn máy chủ là 64 KiB cho văn bản JSON, 5 MiB cho ảnh biểu đồ và 25 MiB cho tệp âm thanh.',
      recoveryHintVi: 'Vui lòng chọn tệp nhỏ hơn hoặc rút gọn nội dung.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 404 || code === 'not_found') {
    return {
      category: 'not_found',
      httpStatus: 404,
      code,
      rawMessage,
      userTitleVi: 'Không tìm thấy dữ liệu hoặc bạn không có quyền truy cập',
      userMessageVi:
        'Bản ghi này không tồn tại trong tài khoản hiện tại hoặc đã bị xóa.',
      recoveryHintVi: 'Làm mới lại danh sách Kho đề hoặc Nhật ký bài nộp của bạn.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 403) {
    return {
      category: 'forbidden',
      httpStatus: 403,
      code,
      rawMessage,
      userTitleVi: 'Thao tác không được cấp quyền',
      userMessageVi:
        code === 'catalog_question_read_only'
          ? 'Đề biên soạn sẵn của hệ thống ở chế độ chỉ đọc; bạn có thể tạo bản sao sang Kho đề cá nhân.'
          : 'Tài khoản hiện tại không có quyền thực hiện thao tác này.',
      recoveryHintVi: 'Kiểm tra quyền tài khoản hoặc chọn trợ lý chấm khả dụng.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 429 || code === 'rate_limited') {
    return {
      category: 'rate_limited',
      httpStatus: 429,
      code,
      rawMessage,
      userTitleVi: 'Tần suất gửi yêu cầu đang quá nhanh',
      userMessageVi:
        'Máy chủ tạm giới hạn tốc độ yêu cầu ngắn hạn (khác với hạn mức chấm bài). Bài làm của bạn vẫn an toàn.',
      recoveryHintVi: retryAfterSeconds
        ? `Vui lòng đợi khoảng ${retryAfterSeconds} giây rồi thử lại.`
        : 'Vui lòng đợi ít giây rồi thử lại.',
      retryable: true,
      retryAfterSeconds: retryAfterSeconds ?? 5,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 503 || code === 'capability_disabled' || code === 'provider_not_allowed') {
    return {
      category: 'capability_disabled',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: 'Tính năng hoặc trợ lý chấm này hiện đang tạm đóng',
      userMessageVi:
        'Máy chủ chưa bật tính năng này trong môi trường hiện tại. Bài nháp của bạn vẫn được giữ nguyên.',
      recoveryHintVi: 'Làm mới trạng thái trợ lý chấm trong mục Cài đặt chấm.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  if (params.httpStatus === 400 || params.httpStatus === 415 || params.httpStatus === 422) {
    const mediaUnsupported = code === 'media_archive_export_unsupported';
    return {
      category: 'validation_error',
      httpStatus: params.httpStatus,
      code,
      rawMessage,
      userTitleVi: mediaUnsupported
        ? 'Chỉ hỗ trợ xuất hồ sơ siêu dữ liệu (JSON)'
        : 'Dữ liệu gửi lên chưa hợp lệ theo quy tắc chấm',
      userMessageVi: mediaUnsupported
        ? 'Máy chủ hiện hỗ trợ xuất toàn bộ văn bản bài nộp, kết quả và cấu hình dưới dạng JSON siêu dữ liệu, chưa hỗ trợ nén kho tệp âm thanh/hình ảnh gốc.'
        : 'Một số trường thông tin chưa khớp yêu cầu của dạng bài đang chọn.',
      recoveryHintVi:
        details.length > 0
          ? `Kiểm tra lại mục: ${details.map((d) => d.field).join(', ')}.`
          : 'Kiểm tra lại thông tin đề bài và tệp đính kèm trước khi gửi lại.',
      retryable: false,
      retryAfterSeconds,
      requestId,
      details,
    };
  }

  return {
    category: 'server_error',
    httpStatus: params.httpStatus,
    code,
    rawMessage,
    userTitleVi: 'Máy chủ gặp sự cố tạm thời khi xử lý yêu cầu',
    userMessageVi: 'Bài viết và bản thu trên thiết bị của bạn vẫn được lưu an toàn.',
    recoveryHintVi: 'Vui lòng thử lại sau ít giây.',
    retryable,
    retryAfterSeconds,
    requestId,
    details,
  };
}
