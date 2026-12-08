/**
 * Runtime contract validators and HTTP error classifiers for canonical sw-api-v1.
 * Synced against BE OpenAPI 3.1.0 (consumed_be_sha: 21852273f6404962325db940439e6792bb1adfe8).
 *
 * Key invariants:
 * - BandScoreOrNull allows half-bands in [1.0, 9.0] or explicit null (0 is strictly forbidden).
 * - Experimental capabilities are never treated as Mock-ready.
 * - Deferred jobs halt automatic polling and require deliberate user retry.
 */

import {
  VALID_BAND_SCORES,
  type LocaleCode,
  type ValidBandScore,
  type BandScoreOrNull,
  type CriterionCode,
  type CapabilityStatus,
  type PracticeMode,
  type JobState,
  type AssessmentQuality,
  type DisputeReferenceKind,
  type DisputeStatus,
  type DisputeClassification,
} from '@/contracts/openapi-types.generated';

export type {
  LocaleCode,
  ValidBandScore,
  BandScoreOrNull,
  CriterionCode,
  CapabilityStatus,
  PracticeMode,
  JobState,
  AssessmentQuality,
  DisputeReferenceKind,
  DisputeStatus,
  DisputeClassification,
};

export const CONTRACT_VERSION = 'sw-api-v1' as const;

export interface CsrfResponse {
  csrf_token: string;
}

export interface LoginRequest {
  email: string;
  password: string;
  invitation_code?: string | null;
}

export interface UserSummary {
  user_id: string;
  email: string;
  display_name: string;
  locale: LocaleCode;
}

export interface AuthSessionResponse {
  user: UserSummary;
  csrf_token: string;
  expires_at: string;
}

export interface LogoutResponse {
  status: 'logged_out';
}

export interface FeatureCapability {
  id: string;
  skill: 'writing' | 'speaking' | 'platform';
  task: 'task1' | 'task2' | 'speaking_full' | null;
  status: CapabilityStatus;
  reason: string;
  modes: PracticeMode[];
}

export interface ProviderCapability {
  provider_id: string;
  modality: 'text' | 'audio_asr' | 'pronunciation';
  status: CapabilityStatus;
  reason: string;
  requires_cloud_consent: boolean;
  supports_byok: boolean;
}

export interface CapabilitiesResponse {
  contract_version: 'sw-api-v1';
  features: FeatureCapability[];
  providers: ProviderCapability[];
}

export interface SubmissionConsent {
  cloud_text: boolean;
}

export interface CreateSubmissionRequest {
  skill: 'writing';
  task: 'task2' | 'task1';
  mode: PracticeMode;
  prompt: string;
  answer: string;
  consent: SubmissionConsent;
  provider_id?: string | null;
  locale?: LocaleCode | null;
}

export interface CreateSubmissionResponse {
  submission_id: string;
}

export interface CreateAssessmentRequest {
  submission_id: string;
}

export interface CreateAssessmentResponse {
  assessment_id: string;
  job_id: string;
}

export interface JobStatusResponse {
  job_id: string;
  assessment_id: string;
  state: JobState;
  reason_code: string | null;
  retry_after_seconds?: number | null;
}

export interface CriterionEvaluation {
  code: CriterionCode;
  band: BandScoreOrNull;
  rationale: string;
  rationale_vi?: string | null;
}

export interface TextEvidence {
  id: string;
  kind: 'text';
  criterion: CriterionCode;
  quote: string;
  start: number;
  end: number;
  comment?: string | null;
}

export interface AudioEvidence {
  id: string;
  kind: 'audio';
  criterion: CriterionCode;
  start_ms: number;
  end_ms: number;
  transcript_quote?: string | null;
}

export type EvidenceItem = TextEvidence | AudioEvidence;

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

export interface AssessmentResponse {
  assessment_id: string;
  submission_id: string;
  quality: AssessmentQuality;
  overall_estimate: BandScoreOrNull;
  criteria: CriterionEvaluation[];
  evidence: EvidenceItem[];
  limitations: LimitationItem[];
  versions: AssessmentVersions;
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
  status: DisputeStatus;
  classification?: DisputeClassification;
}

export interface ValidationIssue {
  field: string;
  issue: string;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    retryable: boolean;
    request_id: string;
    details?: ValidationIssue[] | null;
  };
}

export type ApiErrorCategory =
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'result_not_ready'
  | 'conflict'
  | 'validation_error'
  | 'rate_limited'
  | 'provider_unavailable'
  | 'capability_blocked'
  | 'invalid_json'
  | 'contract_violation'
  | 'network_unreachable'
  | 'server_error';

export interface ClassifiedApiError {
  category: ApiErrorCategory;
  httpStatus: number | null;
  code: string;
  message: string;
  retryable: boolean;
  requestId: string | null;
  retryAfterSeconds: number | null;
  details: ValidationIssue[];
}

export type ValidationResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: string };

const CAPABILITY_STATUSES = new Set<CapabilityStatus>([
  'ready',
  'unavailable',
  'experimental',
]);
const PRACTICE_MODES = new Set<PracticeMode>(['daily', 'advanced', 'mock']);
const JOB_STATES = new Set<JobState>([
  'queued',
  'processing',
  'succeeded',
  'deferred',
  'failed',
  'cancelled',
]);
const QUALITIES = new Set<AssessmentQuality>([
  'provisional',
  'calibrated',
  'incomplete',
  'needs_human_review',
]);
const CRITERION_CODES = new Set<CriterionCode>([
  'TR',
  'TA',
  'CC',
  'LR',
  'GRA',
  'FC',
  'P',
]);
const REFERENCE_KINDS = new Set<DisputeReferenceKind>([
  'self_report',
  'human_same_submission',
  'observable_error',
]);
const DISPUTE_STATUSES = new Set<DisputeStatus>([
  'new',
  'unverified_dispute',
  'under_investigation',
  'resolved',
  'rejected',
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function parseNullableString(value: unknown): ValidationResult<string | null> {
  if (value === undefined || value === null) {
    return { ok: true, data: null };
  }
  if (typeof value === 'string') {
    return { ok: true, data: value };
  }
  return { ok: false, error: 'Expected string or null' };
}

/**
 * Validates BandScoreOrNull strictly per OpenAPI:
 * - null is preserved as null (unassessed/withheld).
 * - 0 is FORBIDDEN (nullable band != 0).
 * - Valid bands are half-bands in [1.0, 9.0].
 */
export function parseBandScoreOrNull(
  value: unknown,
  fieldName: string,
): ValidationResult<BandScoreOrNull> {
  if (value === null) {
    return { ok: true, data: null };
  }
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return {
      ok: false,
      error: `${fieldName} must be valid BandScore or null`,
    };
  }
  if (!VALID_BAND_SCORES.has(value)) {
    return {
      ok: false,
      error: `${fieldName} value ${String(value)} is not a valid half-band in [1.0, 9.0] (0 is forbidden)`,
    };
  }
  return { ok: true, data: value as ValidBandScore };
}

export function findFeatureCapability(
  caps: CapabilitiesResponse | null | undefined,
  featureId: string,
  fallbackSkill?: FeatureCapability['skill'],
  fallbackTask?: FeatureCapability['task'],
): FeatureCapability | undefined {
  if (!caps) return undefined;
  const byId = caps.features.find((f) => f.id === featureId);
  if (byId) return byId;
  if (fallbackSkill) {
    return caps.features.find(
      (f) =>
        f.skill === fallbackSkill &&
        (fallbackTask === undefined || f.task === fallbackTask),
    );
  }
  return undefined;
}

export function isFeatureMockReady(feature: FeatureCapability | undefined): boolean {
  // sw-api-v1 rule: never treat 'experimental' or missing capability as Mock-ready
  if (!feature || feature.status !== 'ready') return false;
  return feature.modes.includes('mock');
}

export function isFeatureModeLiveReady(
  feature: FeatureCapability | undefined,
  mode: PracticeMode,
): boolean {
  if (!feature) return false;
  if (mode === 'mock') {
    return isFeatureMockReady(feature);
  }
  if (feature.status === 'unavailable') return false;
  return feature.modes.length === 0 || feature.modes.includes(mode);
}

export function resolveSubmissionProviderId(params: {
  adapterMode: 'live' | 'fixture';
  cloudConsent: boolean;
  capabilities: CapabilitiesResponse | null | undefined;
}): string | undefined {
  const { adapterMode, cloudConsent, capabilities } = params;
  if (adapterMode === 'fixture') {
    return cloudConsent ? 'gemini' : 'deterministic-synthetic-stub';
  }

  const providers = capabilities?.providers ?? [];
  if (cloudConsent) {
    for (const candidateId of ['groq', 'openrouter', 'gemini']) {
      const readyCloud = providers.find(
        (p) =>
          p.provider_id === candidateId &&
          p.modality === 'text' &&
          p.status === 'ready',
      );
      if (readyCloud) {
        return readyCloud.provider_id;
      }
    }
    // Omit provider_id so live BE's build_examiner_resolver selects any active server provider
    return undefined;
  }

  const localStub = providers.find(
    (p) =>
      p.provider_id === 'deterministic-synthetic-stub' &&
      (p.status === 'ready' || p.status === 'experimental'),
  );
  return localStub ? localStub.provider_id : undefined;
}

export const PARKED_CONFIG_HOLD_REASON_CODES = new Set<string>([
  'mock_calibration_unavailable',
  'missing_credentials',
  'dual_examiner_family_unavailable',
  'provider_missing_credentials',
]);

export type JobPollDirective =
  | { kind: 'poll_active'; delayMs: number }
  | { kind: 'backoff_rate_limited'; delayMs: number }
  | { kind: 'parked_config_hold'; delayMs: null }
  | { kind: 'fetch_result'; delayMs: null }
  | { kind: 'terminal_stop'; delayMs: null };

export function shouldAutoPollJob(state: JobState): boolean {
  // sw-api-v1 rule: 'deferred' must NOT auto-poll infinitely
  return state === 'queued' || state === 'processing';
}

export function classifyJobPollDirective(
  job: JobStatusResponse,
  minPollMs = 1500,
): JobPollDirective {
  if (job.state === 'queued' || job.state === 'processing') {
    const hintMs =
      typeof job.retry_after_seconds === 'number' && job.retry_after_seconds > 0
        ? job.retry_after_seconds * 1000
        : 0;
    return {
      kind: 'poll_active',
      delayMs: Math.max(minPollMs, hintMs),
    };
  }
  if (job.state === 'succeeded') {
    return { kind: 'fetch_result', delayMs: null };
  }
  if (job.state === 'deferred') {
    if (
      job.reason_code === 'provider_rate_limited' &&
      typeof job.retry_after_seconds === 'number' &&
      job.retry_after_seconds > 0
    ) {
      return {
        kind: 'backoff_rate_limited',
        delayMs: job.retry_after_seconds * 1000,
      };
    }
    return { kind: 'parked_config_hold', delayMs: null };
  }
  return { kind: 'terminal_stop', delayMs: null };
}

export function validateCsrfResponse(raw: unknown): ValidationResult<CsrfResponse> {
  if (!isRecord(raw) || !isNonEmptyString(raw.csrf_token)) {
    return { ok: false, error: 'Invalid CsrfResponse: missing csrf_token' };
  }
  return { ok: true, data: { csrf_token: raw.csrf_token } };
}

export function validateAuthSessionResponse(
  raw: unknown,
): ValidationResult<AuthSessionResponse> {
  if (
    !isRecord(raw) ||
    !isRecord(raw.user) ||
    !isNonEmptyString(raw.csrf_token) ||
    !isNonEmptyString(raw.expires_at)
  ) {
    return { ok: false, error: 'Invalid AuthSessionResponse envelope' };
  }
  const u = raw.user;
  if (
    !isNonEmptyString(u.user_id) ||
    !isNonEmptyString(u.email) ||
    !isNonEmptyString(u.display_name) ||
    (u.locale !== 'en' && u.locale !== 'vi')
  ) {
    return { ok: false, error: 'Invalid UserSummary inside AuthSessionResponse' };
  }
  return {
    ok: true,
    data: {
      user: {
        user_id: u.user_id,
        email: u.email,
        display_name: u.display_name,
        locale: u.locale,
      },
      csrf_token: raw.csrf_token,
      expires_at: raw.expires_at,
    },
  };
}

export function validateLogoutResponse(raw: unknown): ValidationResult<LogoutResponse> {
  if (!isRecord(raw) || raw.status !== 'logged_out') {
    return { ok: false, error: 'Invalid LogoutResponse' };
  }
  return { ok: true, data: { status: 'logged_out' } };
}

export function validateCapabilitiesResponse(
  raw: unknown,
): ValidationResult<CapabilitiesResponse> {
  if (!isRecord(raw) || raw.contract_version !== 'sw-api-v1') {
    return { ok: false, error: 'Invalid CapabilitiesResponse: expected sw-api-v1' };
  }
  if (!Array.isArray(raw.features) || !Array.isArray(raw.providers)) {
    return {
      ok: false,
      error: 'CapabilitiesResponse features and providers must be arrays',
    };
  }

  const features: FeatureCapability[] = [];
  for (const item of raw.features) {
    if (
      !isRecord(item) ||
      !isNonEmptyString(item.id) ||
      (item.skill !== 'writing' &&
        item.skill !== 'speaking' &&
        item.skill !== 'platform') ||
      (item.task !== null &&
        item.task !== 'task1' &&
        item.task !== 'task2' &&
        item.task !== 'speaking_full') ||
      typeof item.status !== 'string' ||
      !CAPABILITY_STATUSES.has(item.status as CapabilityStatus) ||
      !isNonEmptyString(item.reason) ||
      !Array.isArray(item.modes)
    ) {
      return { ok: false, error: 'Invalid FeatureCapability entry' };
    }
    const modes: PracticeMode[] = [];
    for (const m of item.modes) {
      if (typeof m !== 'string' || !PRACTICE_MODES.has(m as PracticeMode)) {
        return { ok: false, error: `Invalid mode in feature '${item.id}'` };
      }
      modes.push(m as PracticeMode);
    }
    features.push({
      id: item.id,
      skill: item.skill,
      task: item.task,
      status: item.status as CapabilityStatus,
      reason: item.reason,
      modes,
    });
  }

  const providers: ProviderCapability[] = [];
  for (const item of raw.providers) {
    if (!isRecord(item) || !isNonEmptyString(item.provider_id)) {
      return { ok: false, error: 'Invalid ProviderCapability entry' };
    }
    if ('api_key' in item || 'raw_key' in item || 'secret' in item) {
      return {
        ok: false,
        error: 'Security violation: ProviderCapability leaked raw key field',
      };
    }
    if (
      (item.modality !== 'text' &&
        item.modality !== 'audio_asr' &&
        item.modality !== 'pronunciation') ||
      typeof item.status !== 'string' ||
      !CAPABILITY_STATUSES.has(item.status as CapabilityStatus) ||
      !isNonEmptyString(item.reason) ||
      typeof item.requires_cloud_consent !== 'boolean' ||
      typeof item.supports_byok !== 'boolean'
    ) {
      return {
        ok: false,
        error: `Invalid ProviderCapability fields on '${item.provider_id}'`,
      };
    }
    providers.push({
      provider_id: item.provider_id,
      modality: item.modality,
      status: item.status as CapabilityStatus,
      reason: item.reason,
      requires_cloud_consent: item.requires_cloud_consent,
      supports_byok: item.supports_byok,
    });
  }

  return {
    ok: true,
    data: {
      contract_version: 'sw-api-v1',
      features,
      providers,
    },
  };
}

export function sanitizeSubmissionWirePayload(
  req: CreateSubmissionRequest,
): CreateSubmissionRequest {
  // Enforce strict OpenAPI additionalProperties: false on wire payload
  const clean: CreateSubmissionRequest = {
    skill: req.skill,
    task: req.task,
    mode: req.mode,
    prompt: req.prompt,
    answer: req.answer,
    consent: { cloud_text: Boolean(req.consent.cloud_text) },
  };
  if (req.provider_id !== undefined) {
    clean.provider_id = req.provider_id;
  }
  if (req.locale !== undefined) {
    clean.locale = req.locale;
  }
  return clean;
}

export function validateCreateSubmissionResponse(
  raw: unknown,
): ValidationResult<CreateSubmissionResponse> {
  if (!isRecord(raw) || !isNonEmptyString(raw.submission_id)) {
    return { ok: false, error: 'Invalid CreateSubmissionResponse' };
  }
  return { ok: true, data: { submission_id: raw.submission_id } };
}

export function validateCreateAssessmentResponse(
  raw: unknown,
): ValidationResult<CreateAssessmentResponse> {
  if (
    !isRecord(raw) ||
    !isNonEmptyString(raw.assessment_id) ||
    !isNonEmptyString(raw.job_id)
  ) {
    return { ok: false, error: 'Invalid CreateAssessmentResponse' };
  }
  return {
    ok: true,
    data: {
      assessment_id: raw.assessment_id,
      job_id: raw.job_id,
    },
  };
}

export function validateJobStatusResponse(
  raw: unknown,
): ValidationResult<JobStatusResponse> {
  if (
    !isRecord(raw) ||
    !isNonEmptyString(raw.job_id) ||
    !isNonEmptyString(raw.assessment_id) ||
    typeof raw.state !== 'string' ||
    !JOB_STATES.has(raw.state as JobState)
  ) {
    return { ok: false, error: 'Invalid JobStatusResponse' };
  }
  const reasonRes = parseNullableString(raw.reason_code);
  if (!reasonRes.ok) {
    return { ok: false, error: reasonRes.error };
  }
  let retrySec: number | null | undefined;
  if (raw.retry_after_seconds !== undefined) {
    if (
      raw.retry_after_seconds !== null &&
      (typeof raw.retry_after_seconds !== 'number' ||
        !Number.isInteger(raw.retry_after_seconds) ||
        raw.retry_after_seconds < 1)
    ) {
      return { ok: false, error: 'Invalid retry_after_seconds in JobStatusResponse' };
    }
    retrySec = raw.retry_after_seconds;
  }
  return {
    ok: true,
    data: {
      job_id: raw.job_id,
      assessment_id: raw.assessment_id,
      state: raw.state as JobState,
      reason_code: reasonRes.data,
      ...(retrySec !== undefined ? { retry_after_seconds: retrySec } : {}),
    },
  };
}

export function validateAssessmentResponse(
  raw: unknown,
  options?: { hasAudio?: boolean },
): ValidationResult<AssessmentResponse> {
  if (!isRecord(raw)) {
    return { ok: false, error: 'AssessmentResponse must be an object' };
  }
  if (!isNonEmptyString(raw.assessment_id) || !isNonEmptyString(raw.submission_id)) {
    return { ok: false, error: 'AssessmentResponse missing IDs' };
  }
  if (
    typeof raw.quality !== 'string' ||
    !QUALITIES.has(raw.quality as AssessmentQuality)
  ) {
    return { ok: false, error: `Invalid AssessmentQuality: ${String(raw.quality)}` };
  }
  if (raw.overall_estimate === undefined) {
    return { ok: false, error: 'overall_estimate is required (BandScore or null)' };
  }
  const overallRes = parseBandScoreOrNull(raw.overall_estimate, 'overall_estimate');
  if (!overallRes.ok) {
    return overallRes;
  }

  if (!Array.isArray(raw.criteria) || raw.criteria.length === 0) {
    return { ok: false, error: 'criteria must be a non-empty array' };
  }
  const criteria: CriterionEvaluation[] = [];
  for (let i = 0; i < raw.criteria.length; i++) {
    const item = raw.criteria[i];
    if (
      !isRecord(item) ||
      typeof item.code !== 'string' ||
      !CRITERION_CODES.has(item.code as CriterionCode) ||
      !isNonEmptyString(item.rationale)
    ) {
      return { ok: false, error: `Invalid CriterionEvaluation at index ${i}` };
    }
    if (item.band === undefined) {
      return { ok: false, error: `Criterion ${item.code} missing band` };
    }
    const bandRes = parseBandScoreOrNull(item.band, `criteria[${item.code}].band`);
    if (!bandRes.ok) {
      return bandRes;
    }
    if (options?.hasAudio === false && item.code === 'P' && bandRes.data !== null) {
      return {
        ok: false,
        error: 'Pronunciation (P) cannot have a numeric band when no audio was provided',
      };
    }
    const rationaleViRes = parseNullableString(item.rationale_vi);
    if (!rationaleViRes.ok) {
      return { ok: false, error: `Invalid rationale_vi on ${item.code}` };
    }
    criteria.push({
      code: item.code as CriterionCode,
      band: bandRes.data,
      rationale: item.rationale,
      rationale_vi: rationaleViRes.data,
    });
  }

  if (!Array.isArray(raw.evidence)) {
    return { ok: false, error: 'evidence must be an array' };
  }
  const evidence: EvidenceItem[] = [];
  for (let i = 0; i < raw.evidence.length; i++) {
    const ev = raw.evidence[i];
    if (
      !isRecord(ev) ||
      !isNonEmptyString(ev.id) ||
      typeof ev.criterion !== 'string' ||
      !CRITERION_CODES.has(ev.criterion as CriterionCode)
    ) {
      return { ok: false, error: `Invalid EvidenceItem at index ${i}` };
    }
    if (ev.kind === 'text') {
      if (
        typeof ev.quote !== 'string' ||
        typeof ev.start !== 'number' ||
        !Number.isInteger(ev.start) ||
        typeof ev.end !== 'number' ||
        !Number.isInteger(ev.end)
      ) {
        return { ok: false, error: `Invalid TextEvidence '${ev.id}'` };
      }
      const commentRes = parseNullableString(ev.comment);
      if (!commentRes.ok) return { ok: false, error: commentRes.error };
      evidence.push({
        id: ev.id,
        kind: 'text',
        criterion: ev.criterion as CriterionCode,
        quote: ev.quote,
        start: ev.start,
        end: ev.end,
        comment: commentRes.data,
      });
    } else if (ev.kind === 'audio') {
      if (
        typeof ev.start_ms !== 'number' ||
        !Number.isInteger(ev.start_ms) ||
        ev.start_ms < 0 ||
        typeof ev.end_ms !== 'number' ||
        !Number.isInteger(ev.end_ms) ||
        ev.end_ms <= ev.start_ms
      ) {
        return { ok: false, error: `Invalid AudioEvidence '${ev.id}' timestamps` };
      }
      const tqRes = parseNullableString(ev.transcript_quote);
      if (!tqRes.ok) return { ok: false, error: tqRes.error };
      evidence.push({
        id: ev.id,
        kind: 'audio',
        criterion: ev.criterion as CriterionCode,
        start_ms: ev.start_ms,
        end_ms: ev.end_ms,
        transcript_quote: tqRes.data,
      });
    } else {
      return { ok: false, error: `Unsupported evidence kind '${String(ev.kind)}'` };
    }
  }

  if (!Array.isArray(raw.limitations) || raw.limitations.length === 0) {
    return { ok: false, error: 'limitations must be a non-empty array' };
  }
  const limitations: LimitationItem[] = [];
  for (let i = 0; i < raw.limitations.length; i++) {
    const lim = raw.limitations[i];
    if (!isRecord(lim) || !isNonEmptyString(lim.code) || !isNonEmptyString(lim.message)) {
      return { ok: false, error: `Invalid LimitationItem at index ${i}` };
    }
    const msgViRes = parseNullableString(lim.message_vi);
    if (!msgViRes.ok) return { ok: false, error: msgViRes.error };
    limitations.push({
      code: lim.code,
      message: lim.message,
      message_vi: msgViRes.data,
    });
  }

  if (!isRecord(raw.versions)) {
    return { ok: false, error: 'versions must be an object' };
  }
  const rubricRes = parseNullableString(raw.versions.rubric);
  const protocolRes = parseNullableString(raw.versions.protocol);
  const modelRes = parseNullableString(raw.versions.model);
  const calibrationRes = parseNullableString(raw.versions.calibration);
  if (!rubricRes.ok || !protocolRes.ok || !modelRes.ok || !calibrationRes.ok) {
    return { ok: false, error: 'Invalid AssessmentVersions fields' };
  }

  return {
    ok: true,
    data: {
      assessment_id: raw.assessment_id,
      submission_id: raw.submission_id,
      quality: raw.quality as AssessmentQuality,
      overall_estimate: overallRes.data,
      criteria,
      evidence,
      limitations,
      versions: {
        rubric: rubricRes.data,
        protocol: protocolRes.data,
        model: modelRes.data,
        calibration: calibrationRes.data,
      },
    },
  };
}

export function validateCreateDisputeRequest(
  req: unknown,
): ValidationResult<CreateDisputeRequest> {
  if (!isRecord(req)) {
    return { ok: false, error: 'CreateDisputeRequest must be an object' };
  }
  if (!isNonEmptyString(req.reason) || !isNonEmptyString(req.description)) {
    return { ok: false, error: 'Dispute reason and description are required' };
  }
  if (
    typeof req.reference_kind !== 'string' ||
    !REFERENCE_KINDS.has(req.reference_kind as DisputeReferenceKind)
  ) {
    return { ok: false, error: `Invalid reference_kind: ${String(req.reference_kind)}` };
  }

  let criterion: CriterionCode | null | undefined;
  if (req.criterion !== undefined && req.criterion !== null) {
    if (
      typeof req.criterion !== 'string' ||
      !CRITERION_CODES.has(req.criterion as CriterionCode)
    ) {
      return { ok: false, error: `Invalid dispute criterion: ${String(req.criterion)}` };
    }
    criterion = req.criterion as CriterionCode;
  } else if (req.criterion === null) {
    criterion = null;
  }

  let reportedBand: BandScoreOrNull | undefined;
  if (req.reported_band !== undefined) {
    const rbRes = parseBandScoreOrNull(req.reported_band, 'reported_band');
    if (!rbRes.ok) return rbRes;
    reportedBand = rbRes.data;
  }

  const clean: CreateDisputeRequest = {
    reason: req.reason.trim(),
    description: req.description.trim(),
    reference_kind: req.reference_kind as DisputeReferenceKind,
  };
  if (criterion !== undefined) clean.criterion = criterion;
  if (req.evidence_id !== undefined) {
    clean.evidence_id = isNonEmptyString(req.evidence_id) ? req.evidence_id : null;
  }
  if (reportedBand !== undefined) clean.reported_band = reportedBand;

  return { ok: true, data: clean };
}

export function validateCreateDisputeResponse(
  raw: unknown,
): ValidationResult<CreateDisputeResponse> {
  if (
    !isRecord(raw) ||
    !isNonEmptyString(raw.dispute_id) ||
    typeof raw.status !== 'string' ||
    !DISPUTE_STATUSES.has(raw.status as DisputeStatus)
  ) {
    return { ok: false, error: 'Invalid CreateDisputeResponse' };
  }
  const classification =
    raw.classification === undefined || raw.classification === null
      ? null
      : (raw.classification as DisputeClassification);
  return {
    ok: true,
    data: {
      dispute_id: raw.dispute_id,
      status: raw.status as DisputeStatus,
      classification,
    },
  };
}

export function parseRetryAfterHeader(
  headerValue: string | null | undefined,
  nowMs: number = Date.now(),
): number | null {
  if (!headerValue) return null;
  const trimmed = headerValue.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number.parseInt(trimmed, 10);
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
  }
  const parsedDate = Date.parse(trimmed);
  if (!Number.isNaN(parsedDate)) {
    const deltaSec = Math.ceil((parsedDate - nowMs) / 1000);
    return Math.max(0, deltaSec);
  }
  return null;
}

export function parseErrorEnvelope(raw: unknown): ErrorEnvelope | null {
  if (!isRecord(raw) || !isRecord(raw.error)) return null;
  const err = raw.error;
  if (
    typeof err.code !== 'string' ||
    typeof err.message !== 'string' ||
    typeof err.retryable !== 'boolean' ||
    typeof err.request_id !== 'string'
  ) {
    return null;
  }
  const details: ValidationIssue[] = [];
  if (Array.isArray(err.details)) {
    for (const d of err.details) {
      if (isRecord(d) && typeof d.field === 'string' && typeof d.issue === 'string') {
        details.push({ field: d.field, issue: d.issue });
      }
    }
  }
  return {
    error: {
      code: err.code,
      message: err.message,
      retryable: err.retryable,
      request_id: err.request_id,
      details,
    },
  };
}

export function classifyHttpError(params: {
  httpStatus: number;
  rawText: string;
  retryAfterHeader?: string | null;
  nowMs?: number;
}): ClassifiedApiError {
  const { httpStatus, rawText, retryAfterHeader, nowMs } = params;
  const retryAfterSeconds = parseRetryAfterHeader(retryAfterHeader, nowMs);

  let parsedJson: unknown;
  try {
    parsedJson = rawText.length > 0 ? JSON.parse(rawText) : null;
  } catch {
    return {
      category: 'invalid_json',
      httpStatus,
      code: 'invalid_json',
      message: 'Server returned non-JSON error payload',
      retryable: httpStatus >= 500 || httpStatus === 429,
      requestId: null,
      retryAfterSeconds,
      details: [],
    };
  }

  const env = parseErrorEnvelope(parsedJson);
  const code = env?.error.code ?? `http_${httpStatus}`;
  const message = env?.error.message ?? `HTTP ${httpStatus}`;
  const requestId = env?.error.request_id ?? null;
  const details = env?.error.details ?? [];
  const jsonRetryAfter =
    isRecord(parsedJson) &&
    isRecord(parsedJson.error) &&
    typeof parsedJson.error.retry_after_seconds === 'number'
      ? parsedJson.error.retry_after_seconds
      : null;
  const effectiveRetryAfter = retryAfterSeconds ?? jsonRetryAfter;

  if (httpStatus === 401) {
    return {
      category: 'unauthorized',
      httpStatus,
      code,
      message,
      retryable: env?.error.retryable ?? false,
      requestId,
      retryAfterSeconds,
      details,
    };
  }
  if (httpStatus === 403) {
    return {
      category: 'forbidden',
      httpStatus,
      code,
      message,
      retryable: false,
      requestId,
      retryAfterSeconds,
      details,
    };
  }
  if (httpStatus === 404) {
    return {
      category: 'not_found',
      httpStatus,
      code,
      message,
      retryable: false,
      requestId,
      retryAfterSeconds,
      details,
    };
  }
  if (httpStatus === 409) {
    if (code === 'result_not_ready') {
      return {
        category: 'result_not_ready',
        httpStatus,
        code,
        message,
        retryable: env?.error.retryable ?? true,
        requestId,
        retryAfterSeconds: effectiveRetryAfter,
        details,
      };
    }
    return {
      category: 'conflict',
      httpStatus,
      code,
      message,
      retryable: env?.error.retryable ?? false,
      requestId,
      retryAfterSeconds: effectiveRetryAfter,
      details,
    };
  }
  if (httpStatus === 429) {
    return {
      category: 'rate_limited',
      httpStatus,
      code,
      message,
      retryable: env?.error.retryable ?? true,
      requestId,
      retryAfterSeconds: effectiveRetryAfter,
      details,
    };
  }
  if (
    httpStatus === 501 ||
    code === 'capability_unavailable' ||
    code === 'feature_unavailable'
  ) {
    return {
      category: 'capability_blocked',
      httpStatus,
      code,
      message,
      retryable: false,
      requestId,
      retryAfterSeconds,
      details,
    };
  }
  if (httpStatus === 503) {
    return {
      category: 'provider_unavailable',
      httpStatus,
      code,
      message,
      retryable: env?.error.retryable ?? true,
      requestId,
      retryAfterSeconds: effectiveRetryAfter,
      details,
    };
  }
  if (httpStatus === 400 || httpStatus === 422) {
    return {
      category: 'validation_error',
      httpStatus,
      code,
      message,
      retryable: false,
      requestId,
      retryAfterSeconds: effectiveRetryAfter,
      details,
    };
  }
  return {
    category: 'server_error',
    httpStatus,
    code,
    message,
    retryable: env?.error.retryable ?? httpStatus >= 500,
    requestId,
    retryAfterSeconds: effectiveRetryAfter,
    details,
  };
}
