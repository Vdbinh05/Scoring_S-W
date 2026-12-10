/**
 * Deterministic in-memory sw-api-v2 fixture adapter for explicit Demo Sandbox / fixture E2E mode.
 *
 * Strictly enforces:
 * - Zero auto-login on protected routes (V2-06); explicit Demo Sandbox (`demo_sandbox_actor`) is
 *   completely isolated from provisioned demo accounts (`minh.anh@lumiband.local`, `khoa.le@lumiband.local`) (V21-04).
 * - Owner-scoped isolation (`404 not_found` across owners).
 * - Profile negotiation (`legacy-c21` vs `custom-practice-v1`): headerless history excludes
 *   `single_question` attempts and direct reads return 404 until queried with extended profile.
 * - Idempotency-Key ledger: exact fingerprint replays receipt; changed payload returns 409 `idempotency_conflict`.
 * - Speaking bound audio `question_text_sha256` verification + single-question `overall_estimate: null`.
 * - F05 Academic Task 1 private visual verification (`grounded` vs `unverified_incomplete` vs `missing_visual_incomplete`).
 * - F07 Shared visual asset deletion (`409 visual_asset_in_use` while active job; resets dependent saved questions to `none`).
 * - Full Writing 1:2 composite (`sw-writing-1to2-v1`, `sw-rounding-v1`).
 * - Azure Speech F0 BYOK vault (`masked_key: '****'`, never echoes raw key, blocks paid S0; `P` null without active BYOK -> V2-15).
 */

import type {
  AdminProvidersV2Response,
  AssessmentScope,
  AssessmentV2Response,
  AudioArtifactV2Response,
  AuthSessionV2Response,
  BandScore,
  BandScoreOrNull,
  ByokConnectionListV2Response,
  ByokConnectionV2Response,
  ByokDisconnectV2Response,
  ByokVerifyV2Response,
  CapabilitiesV2Response,
  CreateAssessmentV2Response,
  CreateCustomQuestionV2Request,
  CreateDisputeRequest,
  CreateDisputeResponse,
  CreateSpeakingSubmissionV2Request,
  CreateSubmissionV2Response,
  CreateWritingCompositeV2Request,
  CreateWritingSubmissionV2Request,
  CriterionEvaluation,
  CustomPracticeAssessmentHistoryItemV2,
  CustomPracticeAssessmentHistoryListV2Response,
  CustomPracticeAssessmentV2Response,
  CustomPracticeAudioArtifactV2Response,
  CustomPracticeCreateSpeakingSubmissionV2Request,
  CustomPracticeCreateWritingSubmissionV2Request,
  CustomPracticePrivacyExportV2Response,
  CustomPracticeQuestionBankItemV2,
  CustomPracticeQuestionBankListV2Response,
  CustomPracticeSubmissionHistoryItemV2,
  CustomPracticeSubmissionHistoryListV2Response,
  CustomPracticeSubmissionSnapshotV2Response,
  DeleteQuestionV2Response,
  DisputeListV2Response,
  DisputeMetadataItem,
  EvidenceItemV2,
  JobState,
  JobStatusV2Response,
  LimitationItem,
  LoginRequest,
  LogoutResponse,
  MediaDeleteReceiptV2Response,
  PromptSnapshotV2DTO,
  PrivacyDeleteReceiptV2Response,
  PrivacyDeleteV2Request,
  QuestionSource,
  RotateByokConnectionV2Request,
  SpeakingPart,
  StimulusKind,
  UpdateCustomQuestionV2Request,
  UpdateUserPreferencesRequest,
  UpsertByokConnectionV2Request,
  UserPreferencesDTO,
  UserSummaryV2,
  VerifyByokConnectionV2Request,
  VisualAssetV2Response,
  VisualGroundingSummaryDTO,
  WritingCompositeV2Response,
} from '@/contracts/v2/sw-api-v2.types';
import {
  classifyV2HttpError,
  SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
  SW_API_V2_DEFAULT_JSON_LIMIT_BYTES,
  SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
} from '@/contracts/v2/validators';
import {
  LUMIBAND_SPEAKING_CATALOG,
  LUMIBAND_WRITING_CATALOG,
} from '@/domain/catalog-data';
import {
  type ResolvedV2Profile,
  SW_API_EXTENDED_PROFILE_VALUE,
} from '@/domain/env-config';
import { countWritingWords } from '@/lib/draft-idempotency';
import {
  probeAndValidateAudioBlob,
  probeAndValidateVisualImage,
} from '@/services/media-and-timers';
import { createStrongUuid, sha256Utf8Sync } from '@/services/security-utils';
import type {
  ListHistoryParamsV2,
  ListQuestionsParamsV2,
  SwApiResult,
  SwApiV2Adapter,
  UploadSpeakingAudioParamsV2,
  UploadVisualAssetParamsV2,
} from '@/services/sw-api-v2-client';
import { DEMO_SANDBOX_ACTOR_ID } from '@/services/workspace-store';

interface ProvisionedAccountRecord {
  readonly user: UserSummaryV2;
  readonly password: string;
  readonly requiresInviteCode: string | null;
  inviteRedeemed: boolean;
  preferences: UserPreferencesDTO;
}

interface StoredVisualRecord {
  readonly dto: VisualAssetV2Response;
  readonly meetsF05Bounds: boolean;
  readonly isF05SupportedKind: boolean;
}

interface StoredAudioRecord {
  readonly dto: CustomPracticeAudioArtifactV2Response;
  readonly questionTextRaw: string | null;
}

interface StoredJobInternal {
  job: JobStatusV2Response;
  readonly ownerUserId: string;
  pollsRemainingBeforeTerminal: number;
  targetTerminalState: JobState;
}

export type FixtureInjectedFault =
  | 'none'
  | 'rate_limit_429'
  | 'quota_exhausted_job'
  | 'service_unavailable_503'
  | 'post_dispatch_failed_job';

function roundToHalfBand(val: number): BandScore {
  const clamped = Math.min(9.0, Math.max(1.0, val));
  const half = Math.floor(clamped * 2 + 0.5) / 2;
  return half as BandScore;
}

function buildErrorResult<T>(
  status: number,
  code: string,
  message: string,
  retryable = false,
  details?: Array<{ field: string; issue: string }>,
): SwApiResult<T> {
  return {
    ok: false,
    error: classifyV2HttpError({
      httpStatus: status,
      body: {
        error: {
          code,
          message,
          retryable,
          request_id: `req_fix_${createStrongUuid().slice(0, 8)}`,
          ...(details ? { details } : {}),
        },
      },
      retryAfterHeader: status === 429 ? '3' : null,
    }),
  };
}

function extractFirstSentenceTextEvidence(
  answer: string,
  criterion: 'TR' | 'TA' | 'CC' | 'LR' | 'GRA',
  comment: string,
): EvidenceItemV2 | null {
  const cps = Array.from(answer);
  let start = 0;
  while (start < cps.length && /\s/.test(cps[start])) {
    start += 1;
  }
  if (start >= cps.length) return null;
  let end = start;
  while (
    end < cps.length &&
    end - start < 180 &&
    cps[end] !== '.' &&
    cps[end] !== '\n' &&
    cps[end] !== '\r'
  ) {
    end += 1;
  }
  if (end < cps.length && cps[end] !== '.' && cps[end] !== '\n' && cps[end] !== '\r') {
    while (end > start + 24 && !/\s/.test(cps[end - 1])) {
      end -= 1;
    }
  }
  if (end < cps.length && cps[end] === '.') {
    end += 1;
  }
  if (end <= start) return null;
  const quote = cps.slice(start, end).join('');
  return {
    id: `ev_${createStrongUuid().slice(0, 8)}`,
    kind: 'text',
    criterion,
    quote,
    start,
    end,
    comment,
  };
}

export class FixtureSwApiV2Adapter implements SwApiV2Adapter {
  readonly adapterKind = 'fixture' as const;

  private activeProfile: ResolvedV2Profile;
  private authEpoch = 1;
  private csrfToken = `csrf_fix_${createStrongUuid()}`;
  private activeUserId: string | null = null;
  private injectedFault: FixtureInjectedFault = 'none';
  private simulatedPollSteps = 1;

  private accounts = new Map<string, ProvisionedAccountRecord>();
  private idempotencyLedger = new Map<
    string,
    { fingerprint: string; status: number; data: unknown }
  >();

  private visualAssets = new Map<string, StoredVisualRecord>();
  private audioArtifacts = new Map<string, StoredAudioRecord>();
  private customQuestions = new Map<
    string,
    { ownerUserId: string; item: CustomPracticeQuestionBankItemV2 }
  >();
  private submissions = new Map<
    string,
    {
      ownerUserId: string;
      snapshot: CustomPracticeSubmissionSnapshotV2Response;
      rawWritingReq?: CustomPracticeCreateWritingSubmissionV2Request;
      rawSpeakingReq?: CustomPracticeCreateSpeakingSubmissionV2Request;
    }
  >();
  private jobs = new Map<string, StoredJobInternal>();
  private assessments = new Map<
    string,
    { ownerUserId: string; dto: CustomPracticeAssessmentV2Response }
  >();
  private composites = new Map<
    string,
    { ownerUserId: string; dto: WritingCompositeV2Response }
  >();
  private disputes = new Map<
    string,
    { ownerUserId: string; items: DisputeMetadataItem[] }
  >();
  private byokConnections = new Map<
    string,
    { ownerUserId: string; dto: ByokConnectionV2Response }
  >();

  private readonly persistBrowserState: boolean;
  private static readonly SIMULATED_SERVER_KEY =
    'lumiband:v3:__fixture_simulated_server_v1__';

  constructor(
    initialProfile: ResolvedV2Profile = 'custom-practice-v1',
    opts?: { readonly persistBrowserState?: boolean },
  ) {
    this.activeProfile = initialProfile;
    this.persistBrowserState =
      opts?.persistBrowserState ?? typeof window !== 'undefined';
    this.seedProvisionedAccounts();
    this.hydrateSimulatedServerState();
  }

  private hydrateSimulatedServerState(): void {
    if (!this.persistBrowserState || typeof window === 'undefined') return;
    try {
      const raw = window.localStorage.getItem(
        FixtureSwApiV2Adapter.SIMULATED_SERVER_KEY,
      );
      if (!raw) return;
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      if (
        typeof parsed.activeUserId === 'string' &&
        this.accounts.has(parsed.activeUserId)
      ) {
        this.activeUserId = parsed.activeUserId;
      } else if (parsed.activeUserId === null) {
        this.activeUserId = null;
      }
      if (Array.isArray(parsed.accountPrefs)) {
        for (const entry of parsed.accountPrefs as Array<{
          userId: string;
          inviteRedeemed: boolean;
          preferences: UserPreferencesDTO;
        }>) {
          const acc = this.accounts.get(entry.userId);
          if (acc) {
            acc.inviteRedeemed = Boolean(entry.inviteRedeemed);
            acc.preferences = { ...entry.preferences };
          }
        }
      }
      const restoreMap = <V>(target: Map<string, V>, rows: unknown) => {
        if (!Array.isArray(rows)) return;
        target.clear();
        for (const pair of rows) {
          if (Array.isArray(pair) && typeof pair[0] === 'string') {
            target.set(pair[0], pair[1] as V);
          }
        }
      };
      restoreMap(this.idempotencyLedger, parsed.idempotencyLedger);
      restoreMap(this.visualAssets, parsed.visualAssets);
      restoreMap(this.audioArtifacts, parsed.audioArtifacts);
      restoreMap(this.customQuestions, parsed.customQuestions);
      restoreMap(this.submissions, parsed.submissions);
      restoreMap(this.jobs, parsed.jobs);
      restoreMap(this.assessments, parsed.assessments);
      restoreMap(this.composites, parsed.composites);
      restoreMap(this.disputes, parsed.disputes);
      restoreMap(this.byokConnections, parsed.byokConnections);
    } catch {
      // Ignore malformed dev state
    }
  }

  private flushSimulatedServerState(): void {
    if (!this.persistBrowserState || typeof window === 'undefined') return;
    try {
      if (
        (window as unknown as { __LUMIBAND_INJECT_STORAGE_FAIL?: boolean })
          .__LUMIBAND_INJECT_STORAGE_FAIL === true
      ) {
        return;
      }
      const payload = {
        activeUserId: this.activeUserId,
        accountPrefs: Array.from(this.accounts.values()).map((a) => ({
          userId: a.user.user_id,
          inviteRedeemed: a.inviteRedeemed,
          preferences: a.preferences,
        })),
        idempotencyLedger: Array.from(this.idempotencyLedger.entries()),
        visualAssets: Array.from(this.visualAssets.entries()),
        audioArtifacts: Array.from(this.audioArtifacts.entries()),
        customQuestions: Array.from(this.customQuestions.entries()),
        submissions: Array.from(this.submissions.entries()),
        jobs: Array.from(this.jobs.entries()),
        assessments: Array.from(this.assessments.entries()),
        composites: Array.from(this.composites.entries()),
        disputes: Array.from(this.disputes.entries()),
        byokConnections: Array.from(this.byokConnections.entries()),
      };
      window.localStorage.setItem(
        FixtureSwApiV2Adapter.SIMULATED_SERVER_KEY,
        JSON.stringify(payload),
      );
    } catch {
      // Storage quota full during injected fault test - keep in-memory state intact
    }
  }

  private seedProvisionedAccounts(): void {
    const nowIso = new Date().toISOString();
    const demoSandbox: ProvisionedAccountRecord = {
      user: {
        user_id: DEMO_SANDBOX_ACTOR_ID,
        email: 'demo.sandbox@lumiband.local',
        display_name: 'Học viên Trải nghiệm Demo',
        role: 'user',
        locale: 'vi',
      },
      password: 'Demo-Sandbox-No-Password',
      requiresInviteCode: null,
      inviteRedeemed: true,
      preferences: {
        preferred_locale: 'vi',
        default_cloud_text_consent: true,
        default_cloud_image_consent: false,
        default_cloud_audio_consent: true,
        updated_at: nowIso,
      },
    };

    const minhAnh: ProvisionedAccountRecord = {
      user: {
        user_id: '0195f8d0-1000-7000-8000-000000000001',
        email: 'minh.anh@lumiband.local',
        display_name: 'Nguyễn Minh Anh',
        role: 'user',
        locale: 'vi',
      },
      password: 'LumiBand-Demo-2026!',
      requiresInviteCode: null,
      inviteRedeemed: true,
      preferences: {
        preferred_locale: 'vi',
        default_cloud_text_consent: true,
        default_cloud_image_consent: false,
        default_cloud_audio_consent: true,
        updated_at: nowIso,
      },
    };

    const khoaLe: ProvisionedAccountRecord = {
      user: {
        user_id: '0195f8d0-1000-7000-8000-000000000002',
        email: 'khoa.le@lumiband.local',
        display_name: 'Lê Đăng Khoa',
        role: 'user',
        locale: 'vi',
      },
      password: 'LumiBand-Demo-2026!',
      requiresInviteCode: 'INV-LUMI-2026',
      inviteRedeemed: false,
      preferences: {
        preferred_locale: 'vi',
        default_cloud_text_consent: false,
        default_cloud_image_consent: false,
        default_cloud_audio_consent: false,
        updated_at: nowIso,
      },
    };

    const adminUser: ProvisionedAccountRecord = {
      user: {
        user_id: '0195f8d0-1000-7000-8000-000000000099',
        email: 'admin@lumiband.local',
        display_name: 'Điều phối Kỹ thuật LumiBand',
        role: 'admin',
        locale: 'vi',
      },
      password: 'LumiBand-Admin-2026!',
      requiresInviteCode: null,
      inviteRedeemed: true,
      preferences: {
        preferred_locale: 'vi',
        default_cloud_text_consent: true,
        default_cloud_image_consent: false,
        default_cloud_audio_consent: true,
        updated_at: nowIso,
      },
    };

    for (const acc of [demoSandbox, minhAnh, khoaLe, adminUser]) {
      this.accounts.set(acc.user.user_id, acc);
    }
  }

  setInjectedFault(fault: FixtureInjectedFault): void {
    this.injectedFault = fault;
  }

  getInjectedFault(): FixtureInjectedFault {
    return this.injectedFault;
  }

  setSimulatedPollSteps(steps: number): void {
    this.simulatedPollSteps = Math.max(0, Math.min(5, Math.floor(steps)));
  }

  /**
   * Explicit Demo Sandbox entry (only available in fixture mode, never auto-triggered).
   * Uses `demo_sandbox_actor`, strictly disjoint from `minh.anh@lumiband.local` (`V21-04`).
   */
  enterDemoSandbox(): AuthSessionV2Response {
    this.authEpoch += 1;
    this.activeUserId = DEMO_SANDBOX_ACTOR_ID;
    this.flushSimulatedServerState();
    this.csrfToken = `csrf_demo_${createStrongUuid()}`;
    const acc = this.accounts.get(DEMO_SANDBOX_ACTOR_ID)!;
    return {
      user: { ...acc.user },
      preferences: { ...acc.preferences },
      csrf_token: this.csrfToken,
      expires_at: new Date(Date.now() + 8 * 3600_000).toISOString(),
    };
  }

  isDemoSandboxActive(): boolean {
    return this.activeUserId === DEMO_SANDBOX_ACTOR_ID;
  }

  getContractVersion(): 'v2' {
    return 'v2';
  }

  getAuthEpoch(): number {
    return this.authEpoch;
  }

  getActiveProfile(): ResolvedV2Profile {
    return this.activeProfile;
  }

  setActiveProfile(profile: ResolvedV2Profile): void {
    this.activeProfile = profile;
  }

  bumpAuthEpochAndAbortAll(): number {
    this.authEpoch += 1;
    this.csrfToken = `csrf_fix_${createStrongUuid()}`;
    return this.authEpoch;
  }

  private requireAuth<T>():
    | { ok: true; account: ProvisionedAccountRecord }
    | { ok: false; result: SwApiResult<T> } {
    if (!this.activeUserId) {
      return {
        ok: false,
        result: buildErrorResult(
          401,
          'unauthenticated',
          'No active learner session.',
        ),
      };
    }
    const account = this.accounts.get(this.activeUserId);
    if (!account) {
      return {
        ok: false,
        result: buildErrorResult(401, 'unauthenticated', 'Account session revoked.'),
      };
    }
    return { ok: true, account };
  }

  private checkGlobalInjectedFault<T>(): SwApiResult<T> | null {
    if (this.injectedFault === 'rate_limit_429') {
      return buildErrorResult(
        429,
        'rate_limited',
        'Short-term request rate limit exceeded in simulated fault mode.',
        true,
      );
    }
    if (this.injectedFault === 'service_unavailable_503') {
      return buildErrorResult(
        503,
        'capability_disabled',
        'Simulated 503 service unavailable fault.',
        true,
      );
    }
    return null;
  }

  private checkIdempotency<T>(params: {
    ownerUserId: string;
    operationKey: string;
    idempotencyKey: string;
    fingerprint: string;
  }):
    | { hit: true; result: SwApiResult<T> }
    | { hit: false; conflictResult?: SwApiResult<T> } {
    const compositeKey = `${params.ownerUserId}::${params.operationKey}::${params.idempotencyKey}`;
    const prev = this.idempotencyLedger.get(compositeKey);
    if (!prev) {
      return { hit: false };
    }
    if (prev.fingerprint !== params.fingerprint) {
      return {
        hit: false,
        conflictResult: buildErrorResult(
          409,
          'idempotency_conflict',
          'A different request payload was already submitted with this Idempotency-Key.',
          false,
        ),
      };
    }
    return {
      hit: true,
      result: {
        ok: true,
        status: prev.status,
        data: structuredClone(prev.data) as T,
      },
    };
  }

  private saveIdempotency(params: {
    ownerUserId: string;
    operationKey: string;
    idempotencyKey: string;
    fingerprint: string;
    status: number;
    data: unknown;
  }): void {
    const compositeKey = `${params.ownerUserId}::${params.operationKey}::${params.idempotencyKey}`;
    this.idempotencyLedger.set(compositeKey, {
      fingerprint: params.fingerprint,
      status: params.status,
      data: structuredClone(params.data),
    });
  }

  /* ------------------------------------------------------------------------
     Auth & Preferences
     ------------------------------------------------------------------------ */

  async fetchCsrf(): Promise<SwApiResult<{ readonly csrf_token: string }>> {
    return { ok: true, status: 200, data: { csrf_token: this.csrfToken } };
  }

  async getCurrentSession(): Promise<SwApiResult<AuthSessionV2Response>> {
    this.hydrateSimulatedServerState();
    const auth = this.requireAuth<AuthSessionV2Response>();
    if (!auth.ok) return auth.result;
    return {
      ok: true,
      status: 200,
      data: {
        user: { ...auth.account.user },
        preferences: { ...auth.account.preferences },
        csrf_token: this.csrfToken,
        expires_at: new Date(Date.now() + 8 * 3600_000).toISOString(),
      },
    };
  }

  async login(payload: LoginRequest): Promise<SwApiResult<AuthSessionV2Response>> {
    const emailNorm = payload.email.trim().toLowerCase();
    let matched: ProvisionedAccountRecord | undefined;
    for (const acc of this.accounts.values()) {
      if (
        acc.user.user_id !== DEMO_SANDBOX_ACTOR_ID &&
        acc.user.email.toLowerCase() === emailNorm
      ) {
        matched = acc;
        break;
      }
    }

    if (!matched || payload.password !== matched.password) {
      return buildErrorResult(
        401,
        'invalid_credentials',
        'Invalid email or password for provisioned account.',
      );
    }

    if (matched.requiresInviteCode && !matched.inviteRedeemed) {
      const providedInvite = (payload.invitation_code ?? '').trim();
      if (providedInvite !== matched.requiresInviteCode) {
        return buildErrorResult(
          403,
          'invitation_required',
          'Active invitation code required to activate this provisioned learner session.',
        );
      }
      matched.inviteRedeemed = true;
    }

    this.authEpoch += 1;
    this.activeUserId = matched.user.user_id;
    this.csrfToken = `csrf_fix_${createStrongUuid()}`;
    this.flushSimulatedServerState();
    return {
      ok: true,
      status: 200,
      data: {
        user: { ...matched.user },
        preferences: { ...matched.preferences },
        csrf_token: this.csrfToken,
        expires_at: new Date(Date.now() + 8 * 3600_000).toISOString(),
      },
    };
  }

  async logout(): Promise<SwApiResult<LogoutResponse>> {
    this.activeUserId = null;
    this.bumpAuthEpochAndAbortAll();
    this.flushSimulatedServerState();
    return { ok: true, status: 200, data: { status: 'logged_out' } };
  }

  async getPreferences(): Promise<SwApiResult<UserPreferencesDTO>> {
    const auth = this.requireAuth<UserPreferencesDTO>();
    if (!auth.ok) return auth.result;
    return { ok: true, status: 200, data: { ...auth.account.preferences } };
  }

  async updatePreferences(
    payload: UpdateUserPreferencesRequest,
  ): Promise<SwApiResult<UserPreferencesDTO>> {
    const auth = this.requireAuth<UserPreferencesDTO>();
    if (!auth.ok) return auth.result;
    const cur = auth.account.preferences;
    const next: UserPreferencesDTO = {
      preferred_locale: payload.preferred_locale ?? cur.preferred_locale,
      default_cloud_text_consent:
        payload.default_cloud_text_consent ?? cur.default_cloud_text_consent,
      default_cloud_image_consent:
        payload.default_cloud_image_consent ?? cur.default_cloud_image_consent,
      default_cloud_audio_consent:
        payload.default_cloud_audio_consent ?? cur.default_cloud_audio_consent,
      updated_at: new Date().toISOString(),
    };
    auth.account.preferences = next;
    if (payload.preferred_locale) {
      auth.account.user.locale = payload.preferred_locale;
    }
    return { ok: true, status: 200, data: { ...next } };
  }

  /* ------------------------------------------------------------------------
     Capabilities & Admin Health Probe
     ------------------------------------------------------------------------ */

  async getCapabilities(): Promise<SwApiResult<CapabilitiesV2Response>> {
    const hasActiveByok =
      this.activeUserId !== null &&
      Array.from(this.byokConnections.values()).some(
        (c) =>
          c.ownerUserId === this.activeUserId &&
          c.dto.status === 'active' &&
          c.dto.outbound_gate_status === 'ready_when_consented',
      );

    return {
      ok: true,
      status: 200,
      data: {
        contract_version: 'sw-api-v2',
        endpoint_limits_bytes: {
          default_json_bytes: SW_API_V2_DEFAULT_JSON_LIMIT_BYTES,
          visual_asset_upload_bytes: SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
          audio_artifact_upload_bytes: SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
        },
        features: [
          {
            id: 'writing.task2.scoring',
            skill: 'writing',
            task: 'task2',
            module_support: ['academic', 'general_training'],
            status: 'ready',
            reason: 'Academic and General Training Task 2 rubric scoring active; Mock mode closed pending calibration.',
            modes: ['daily', 'advanced'],
            prerequisites: ['consent.cloud_text'],
          },
          {
            id: 'writing.task1.scoring',
            skill: 'writing',
            task: 'task1',
            module_support: ['academic', 'general_training'],
            status: 'ready',
            reason: 'Academic Task 1 (supported F05 chart verifier or incomplete language feedback) and GT Letter active.',
            modes: ['daily', 'advanced'],
            prerequisites: ['consent.cloud_text'],
          },
          {
            id: 'writing.task1.private_visual_verification',
            skill: 'writing',
            task: 'task1',
            module_support: ['academic'],
            status: 'ready',
            reason: 'Local verifier supports single-series vertical bar_chart, single-series line_graph, and numeric table (150-3072px, <=4.19M px) with manual prompt transcription.',
            modes: ['daily', 'advanced'],
            prerequisites: [],
          },
          {
            id: 'writing.full_composite',
            skill: 'writing',
            task: 'full_writing',
            module_support: ['academic', 'general_training'],
            status: 'ready',
            reason: 'Synchronous 1:2 composite calculation available when both Task 1 and Task 2 bands are materialized.',
            modes: ['daily', 'advanced'],
            prerequisites: ['task1_materialized', 'task2_materialized'],
          },
          {
            id: 'speaking.practice.scoring',
            skill: 'speaking',
            task: 'speaking_full',
            module_support: [],
            status: 'ready',
            reason: hasActiveByok
              ? 'ASR + Rubric + Azure Speech F0 Pronunciation Assessment ready when consented.'
              : 'ASR + FC/LR/GRA active; connect Azure Speech F0 BYOK to enable Pronunciation criterion (P).',
            modes: ['daily', 'advanced'],
            prerequisites: ['consent.cloud_text', 'consent.cloud_audio'],
          },
          {
            id: 'platform.mock_calibrated',
            skill: 'platform',
            task: null,
            module_support: ['academic', 'general_training'],
            status: 'unavailable',
            reason: 'Mock closed until verified calibration artifact is registered; timed practice uses daily/advanced.',
            modes: [],
            prerequisites: ['human_calibration_registry'],
          },
        ],
        providers: [
          {
            provider_id: 'deterministic_fixture_examiner',
            modality: 'text',
            status: 'experimental',
            reason: 'Offline deterministic contract fixture examiner (zero external network calls).',
            requires_cloud_consent: true,
            consent_scope: 'cloud_text',
            free_tier_only: true,
            supports_byok: false,
          },
          {
            provider_id: 'local_f05_chart_verifier',
            modality: 'vision',
            status: 'ready',
            reason: 'Local static chart/table verifier; cloud_image false permitted.',
            requires_cloud_consent: false,
            consent_scope: 'none',
            free_tier_only: true,
            supports_byok: false,
          },
          {
            provider_id: 'fixture_asr_transcriber',
            modality: 'audio_asr',
            status: 'experimental',
            reason: 'Deterministic offline audio metadata & synthetic transcript adapter.',
            requires_cloud_consent: true,
            consent_scope: 'cloud_audio',
            free_tier_only: true,
            supports_byok: false,
          },
          {
            provider_id: 'azure_speech_f0_byok',
            modality: 'pronunciation',
            status: hasActiveByok ? 'ready' : 'unavailable',
            reason: hasActiveByok
              ? 'Personal Azure Speech F0 verified in dry-run mode.'
              : 'Connect personal Azure Speech F0 key to score Pronunciation (P); otherwise P stays null.',
            requires_cloud_consent: true,
            consent_scope: 'cloud_audio',
            free_tier_only: true,
            supports_byok: true,
          },
          {
            provider_id: 'ollama_local',
            modality: 'text',
            status: 'unavailable',
            reason: 'Local Ollama dispatch disabled in baseline configuration.',
            requires_cloud_consent: false,
            consent_scope: 'none',
            free_tier_only: true,
            supports_byok: false,
          },
        ],
      },
    };
  }

  async getAdminProviders(): Promise<SwApiResult<AdminProvidersV2Response>> {
    const auth = this.requireAuth<AdminProvidersV2Response>();
    if (!auth.ok) return auth.result;
    if (auth.account.user.role !== 'admin') {
      return buildErrorResult(
        403,
        'forbidden',
        'Administrator role required to inspect provider circuit breakers.',
      );
    }
    const jobValues = Array.from(this.jobs.values());
    return {
      ok: true,
      status: 200,
      data: {
        providers: [
          {
            provider_id: 'deterministic_fixture_examiner',
            modality: 'text',
            status: 'experimental',
            reason: 'Deterministic local fixture adapter active',
            circuit_breaker_state: 'closed',
            free_tier_only: true,
            supports_byok: false,
          },
          {
            provider_id: 'azure_speech_f0_byok',
            modality: 'pronunciation',
            status: 'ready',
            reason: 'F0 dry-run vault operational; S0 paid tier hard-blocked',
            circuit_breaker_state: 'closed',
            free_tier_only: true,
            supports_byok: true,
          },
        ],
        queue_summary: {
          queued: jobValues.filter((j) => j.job.state === 'queued').length,
          processing: jobValues.filter((j) => j.job.state === 'processing').length,
          deferred: jobValues.filter((j) => j.job.state === 'deferred').length,
          failed: jobValues.filter((j) => j.job.state === 'failed').length,
        },
        calibration_registry_count: 0,
        accuracy_status: 'not_measured',
      },
    };
  }

  /* ------------------------------------------------------------------------
     Visual Assets & Speaking Audio Artifacts
     ------------------------------------------------------------------------ */

  async uploadVisualAsset(
    params: UploadVisualAssetParamsV2,
  ): Promise<SwApiResult<VisualAssetV2Response>> {
    const auth = this.requireAuth<VisualAssetV2Response>();
    if (!auth.ok) return auth.result;
    const fault = this.checkGlobalInjectedFault<VisualAssetV2Response>();
    if (fault) return fault;

    const probed = await probeAndValidateVisualImage({
      blob: params.file,
      stimulusKind: params.stimulusKind,
    });
    if (!probed.ok) {
      if (probed.reasonCode === 'oversize_image') {
        return buildErrorResult(413, 'payload_too_large', probed.messageVi);
      }
      return buildErrorResult(415, 'unsupported_media_type', probed.messageVi);
    }

    const fingerprint = `${probed.sha256}:${params.stimulusKind}`;
    const idem = this.checkIdempotency<VisualAssetV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/visual-assets',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const nowIso = new Date().toISOString();
    const dto: VisualAssetV2Response = {
      visual_asset_id: createStrongUuid(),
      owner_user_id: auth.account.user.user_id,
      media_type: probed.mediaType,
      byte_length: probed.byteLength,
      sha256: probed.sha256,
      width_px: probed.widthPx,
      height_px: probed.heightPx,
      stimulus_kind: params.stimulusKind,
      retention_expires_at: new Date(Date.now() + 30 * 86400_000).toISOString(),
      created_at: nowIso,
    };

    this.visualAssets.set(dto.visual_asset_id, {
      dto,
      meetsF05Bounds: probed.meetsF05DimensionBounds,
      isF05SupportedKind: probed.isF05VerifierSupportedKind,
    });
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/visual-assets',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: dto,
    });
    return { ok: true, status: 201, data: dto };
  }

  async getVisualAsset(
    visualAssetId: string,
  ): Promise<SwApiResult<VisualAssetV2Response>> {
    const auth = this.requireAuth<VisualAssetV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.visualAssets.get(visualAssetId);
    if (!found || found.dto.owner_user_id !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Visual asset not found.');
    }
    return { ok: true, status: 200, data: { ...found.dto } };
  }

  async deleteVisualAsset(
    visualAssetId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>> {
    const auth = this.requireAuth<MediaDeleteReceiptV2Response>();
    if (!auth.ok) return auth.result;

    const idem = this.checkIdempotency<MediaDeleteReceiptV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: `DELETE /api/v2/writing/visual-assets/${visualAssetId}`,
      idempotencyKey,
      fingerprint: visualAssetId,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const found = this.visualAssets.get(visualAssetId);
    if (!found || found.dto.owner_user_id !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Visual asset not found.');
    }

    // F07: Block delete with 409 visual_asset_in_use if referenced by queued/processing job!
    for (const j of this.jobs.values()) {
      if (
        j.ownerUserId === auth.account.user.user_id &&
        (j.job.state === 'queued' || j.job.state === 'processing')
      ) {
        const sub = this.submissions.get(j.job.submission_id);
        if (sub && sub.snapshot.visual_asset_id === visualAssetId) {
          return buildErrorResult(
            409,
            'visual_asset_in_use',
            'Visual asset is referenced by an active queued or processing assessment job.',
            true,
          );
        }
      }
    }

    this.visualAssets.delete(visualAssetId);

    // F07: Reset dependent saved custom questions to stimulus_source: 'none' and increment version!
    const nowIso = new Date().toISOString();
    for (const entry of this.customQuestions.values()) {
      if (
        entry.ownerUserId === auth.account.user.user_id &&
        entry.item.visual_asset_id === visualAssetId
      ) {
        const nextNum = (entry.item.version_num ?? 1) + 1;
        entry.item = {
          ...entry.item,
          stimulus_source: 'none',
          visual_asset_id: null,
          version_num: nextNum,
          version: `v${nextNum}`,
          updated_at: nowIso,
        };
      }
    }

    const receipt: MediaDeleteReceiptV2Response = {
      asset_id: visualAssetId,
      asset_kind: 'visual_asset',
      db_deleted: true,
      storage_cleanup_state: 'deleted',
      deleted_at: nowIso,
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `DELETE /api/v2/writing/visual-assets/${visualAssetId}`,
      idempotencyKey,
      fingerprint: visualAssetId,
      status: 200,
      data: receipt,
    });
    return { ok: true, status: 200, data: receipt };
  }

  async uploadSpeakingAudioArtifact(
    params: UploadSpeakingAudioParamsV2,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  > {
    const auth = this.requireAuth<CustomPracticeAudioArtifactV2Response>();
    if (!auth.ok) return auth.result;
    const fault =
      this.checkGlobalInjectedFault<CustomPracticeAudioArtifactV2Response>();
    if (fault) return fault;

    const effectiveProfile = params.profileOverride ?? this.activeProfile;
    if (
      effectiveProfile !== SW_API_EXTENDED_PROFILE_VALUE &&
      (params.customQuestionId || params.questionItemId || params.questionText)
    ) {
      return buildErrorResult(
        422,
        'api_profile_required',
        'Custom practice audio binding fields require X-SW-API-Profile: custom-practice-v1.',
      );
    }

    const probed = await probeAndValidateAudioBlob({ blob: params.file });
    if (!probed.ok) {
      if (probed.reasonCode === 'oversize_file') {
        return buildErrorResult(413, 'payload_too_large', probed.messageVi);
      }
      return buildErrorResult(415, 'unsupported_media_type', probed.messageVi);
    }

    if (probed.durationMs === null || probed.durationMs <= 0) {
      return buildErrorResult(
        422,
        'audio_duration_unverifiable',
        'Server could not verify positive audio duration from container.',
      );
    }

    const computedQuestionSha = params.questionText
      ? sha256Utf8Sync(params.questionText)
      : null;
    if (
      params.questionTextSha256 &&
      computedQuestionSha &&
      params.questionTextSha256 !== computedQuestionSha
    ) {
      return buildErrorResult(
        422,
        'audio_question_mismatch',
        'Provided question_text_sha256 does not match uploaded question_text UTF-8 digest.',
      );
    }

    // Verify saved custom question item match if customQuestionId + questionItemId supplied
    if (params.customQuestionId) {
      const saved = this.customQuestions.get(params.customQuestionId);
      if (!saved || saved.ownerUserId !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          'Referenced custom question does not exist.',
        );
      }
      if (params.questionItemId && saved.item.speaking_context?.questions) {
        const qItem = saved.item.speaking_context.questions.find(
          (q) => q.question_item_id === params.questionItemId,
        );
        if (!qItem) {
          return buildErrorResult(
            422,
            'audio_question_mismatch',
            'question_item_id does not belong to saved custom question.',
          );
        }
        if (params.questionText && qItem.text !== params.questionText) {
          return buildErrorResult(
            422,
            'stale_question_audio_mismatch',
            'Saved question text changed since audio recording was captured.',
          );
        }
      }
    }

    const fingerprint = `${effectiveProfile}:${params.part}:${probed.sha256}:${params.questionItemId ?? ''}:${computedQuestionSha ?? ''}`;
    const idem = this.checkIdempotency<CustomPracticeAudioArtifactV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/speaking/audio-artifacts',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const nowIso = new Date().toISOString();
    const shortEligible = probed.durationMs <= 30_000;
    const dto: CustomPracticeAudioArtifactV2Response = {
      audio_artifact_id: createStrongUuid(),
      owner_user_id: auth.account.user.user_id,
      part: params.part,
      question_id: params.questionId ?? null,
      question_version: params.questionVersion ?? 'v1',
      source_recording: params.sourceRecording ?? 'file_upload',
      media_type: probed.mediaType,
      codec_hint: probed.mediaType === 'audio/wav' ? 'pcm_s16le' : null,
      byte_length: probed.byteLength,
      sha256: probed.sha256,
      duration_ms: probed.durationMs,
      duration_verified: true,
      sample_rate_hz: 8000,
      channels: 1,
      pa_short_audio_eligible: shortEligible,
      pa_mode_supported: shortEligible
        ? 'short_rest'
        : 'chunked_unscripted_rest_gated',
      pa_ineligible_reason: shortEligible
        ? null
        : 'Clip exceeds 30s single-request PA window; chunked unscripted PA remains gated.',
      retention_expires_at: new Date(Date.now() + 30 * 86400_000).toISOString(),
      created_at: nowIso,
      ...(effectiveProfile === SW_API_EXTENDED_PROFILE_VALUE
        ? {
            custom_question_id: params.customQuestionId ?? null,
            question_item_id: params.questionItemId ?? null,
            question_text_sha256: computedQuestionSha,
          }
        : {}),
    };

    this.audioArtifacts.set(dto.audio_artifact_id, {
      dto,
      questionTextRaw: params.questionText ?? null,
    });
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/speaking/audio-artifacts',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: dto,
    });
    return { ok: true, status: 201, data: dto };
  }

  async getSpeakingAudioArtifact(
    audioArtifactId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  > {
    const auth = this.requireAuth<CustomPracticeAudioArtifactV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.audioArtifacts.get(audioArtifactId);
    if (!found || found.dto.owner_user_id !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Audio artifact not found.');
    }
    const profile = profileOverride ?? this.activeProfile;
    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      (found.dto.question_item_id || found.dto.custom_question_id)
    ) {
      return buildErrorResult(
        404,
        'not_found',
        'Extended bound audio artifact requires custom-practice-v1 profile.',
      );
    }
    return { ok: true, status: 200, data: { ...found.dto } };
  }

  async deleteSpeakingAudioArtifact(
    audioArtifactId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>> {
    const auth = this.requireAuth<MediaDeleteReceiptV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.audioArtifacts.get(audioArtifactId);
    if (!found || found.dto.owner_user_id !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Audio artifact not found.');
    }
    this.audioArtifacts.delete(audioArtifactId);
    const receipt: MediaDeleteReceiptV2Response = {
      asset_id: audioArtifactId,
      asset_kind: 'audio_artifact',
      db_deleted: true,
      storage_cleanup_state: 'deleted',
      deleted_at: new Date().toISOString(),
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `DELETE /api/v2/speaking/audio-artifacts/${audioArtifactId}`,
      idempotencyKey,
      fingerprint: audioArtifactId,
      status: 200,
      data: receipt,
    });
    return { ok: true, status: 200, data: receipt };
  }

  /* ------------------------------------------------------------------------
     Writing & Speaking Submissions
     ------------------------------------------------------------------------ */

  async createWritingSubmission(params: {
    payload:
      | CreateWritingSubmissionV2Request
      | CustomPracticeCreateWritingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>> {
    const auth = this.requireAuth<CreateSubmissionV2Response>();
    if (!auth.ok) return auth.result;
    const fault = this.checkGlobalInjectedFault<CreateSubmissionV2Response>();
    if (fault) return fault;

    const profile = params.profileOverride ?? this.activeProfile;
    const req = params.payload as CustomPracticeCreateWritingSubmissionV2Request;
    const fingerprint = `${profile}:${JSON.stringify(req)}`;

    // Exact replay MUST precede mutable saved-question lookup so replay survives question edit/delete! (§9.4, §12.1)
    const idem = this.checkIdempotency<CreateSubmissionV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/submissions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      (req.custom_question_id ||
        req.prompt_title ||
        typeof req.visual_prompt_transcription_confirmed === 'boolean')
    ) {
      return buildErrorResult(
        422,
        'api_profile_required',
        'Custom practice writing fields require X-SW-API-Profile: custom-practice-v1.',
      );
    }

    if (req.mode === 'mock') {
      return buildErrorResult(
        503,
        'capability_disabled',
        'Calibrated live mock mode is closed until human calibration registry is verified.',
      );
    }

    if (!req.consent?.cloud_text) {
      return buildErrorResult(
        403,
        'consent_required',
        'Explicit per-attempt cloud_text consent is required before submitting writing for AI scoring.',
      );
    }

    if (typeof req.answer !== 'string' || req.answer.trim().length === 0) {
      return buildErrorResult(
        422,
        'validation_error',
        'Answer cannot be empty or whitespace only.',
        false,
        [{ field: 'answer', issue: 'empty_or_whitespace' }],
      );
    }

    let resolvedPrompt = req.prompt ?? '';
    let resolvedTitle = req.prompt_title ?? null;
    let resolvedQuestionSource: QuestionSource = req.prompt_id
      ? 'catalog'
      : 'custom_inline';
    let customQuestionVersion: number | null = null;
    let resolvedVisualAssetId = req.visual_asset_id ?? null;
    let resolvedStimulusSource = req.stimulus_source ?? null;
    let resolvedGtContext = req.gt_letter_context ?? null;

    if (req.custom_question_id) {
      const savedQ = this.customQuestions.get(req.custom_question_id);
      if (!savedQ || savedQ.ownerUserId !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          'Referenced custom_question_id was not found in your Question Bank.',
        );
      }
      resolvedPrompt = req.prompt && req.prompt.trim() ? req.prompt : savedQ.item.prompt;
      resolvedTitle = resolvedTitle ?? savedQ.item.title ?? null;
      resolvedQuestionSource = 'custom_saved';
      customQuestionVersion = savedQ.item.version_num ?? 1;
      if (!resolvedVisualAssetId && savedQ.item.visual_asset_id) {
        resolvedVisualAssetId = savedQ.item.visual_asset_id;
      }
      if (!resolvedStimulusSource && savedQ.item.stimulus_source) {
        resolvedStimulusSource = savedQ.item.stimulus_source;
      }
      if (!resolvedGtContext && savedQ.item.gt_letter_context) {
        resolvedGtContext = savedQ.item.gt_letter_context;
      }
    }

    if (!resolvedPrompt.trim()) {
      return buildErrorResult(
        422,
        'validation_error',
        'Prompt text is required.',
        false,
        [{ field: 'prompt', issue: 'required' }],
      );
    }

    if (resolvedStimulusSource === 'private_upload') {
      if (!resolvedVisualAssetId) {
        return buildErrorResult(
          422,
          'validation_error',
          'visual_asset_id is required when stimulus_source is private_upload.',
        );
      }
      const ownedVis = this.visualAssets.get(resolvedVisualAssetId);
      if (!ownedVis || ownedVis.dto.owner_user_id !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          'Referenced visual_asset_id is not owned by the current learner.',
        );
      }
    }

    const nowIso = new Date().toISOString();
    const submissionId = createStrongUuid();
    const ownedVis = resolvedVisualAssetId
      ? this.visualAssets.get(resolvedVisualAssetId)
      : undefined;

    const promptSnapshot: PromptSnapshotV2DTO = {
      question_source: resolvedQuestionSource,
      custom_question_id: req.custom_question_id ?? null,
      custom_question_version: customQuestionVersion,
      title: resolvedTitle,
      skill: 'writing',
      task: req.task,
      module: req.module,
      task_subtype: req.task_subtype,
      assessment_scope: 'full_task',
      prompt: resolvedPrompt,
      prompt_id: req.prompt_id ?? null,
      prompt_version: req.prompt_version ?? 'v1',
      stimulus_source: resolvedStimulusSource,
      approved_stimulus_id: req.approved_stimulus_id ?? null,
      visual_asset_id: resolvedVisualAssetId,
      visual_asset_sha256: ownedVis?.dto.sha256 ?? null,
      visual_asset_mime: ownedVis?.dto.media_type ?? null,
      visual_asset_stimulus_kind: ownedVis?.dto.stimulus_kind ?? null,
      gt_letter_context: resolvedGtContext,
      visual_prompt_transcription_confirmed:
        req.visual_prompt_transcription_confirmed ?? null,
    };

    const snapshot: CustomPracticeSubmissionSnapshotV2Response = {
      submission_id: submissionId,
      skill: 'writing',
      task: req.task,
      module: req.module,
      task_subtype: req.task_subtype,
      mode: req.mode,
      prompt_id: req.prompt_id ?? null,
      prompt_version: req.prompt_version ?? 'v1',
      prompt: resolvedPrompt,
      answer: req.answer,
      answer_code_points: Array.from(req.answer).length,
      visual_asset_id: resolvedVisualAssetId,
      consent: {
        cloud_text: Boolean(req.consent.cloud_text),
        cloud_image: Boolean(req.consent.cloud_image),
        cloud_audio: false,
      },
      session_id: req.session_id ?? null,
      created_at: nowIso,
      assessment_scope: 'full_task',
      question_source: resolvedQuestionSource,
      custom_question_id: req.custom_question_id ?? null,
      prompt_snapshot: promptSnapshot,
    };

    this.submissions.set(submissionId, {
      ownerUserId: auth.account.user.user_id,
      snapshot,
      rawWritingReq: structuredClone(req),
    });

    const receipt: CreateSubmissionV2Response = {
      submission_id: submissionId,
      skill: 'writing',
      task: req.task,
      created_at: nowIso,
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/submissions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: receipt,
    });
    return { ok: true, status: 201, data: receipt };
  }

  async createSpeakingSubmission(params: {
    payload:
      | CreateSpeakingSubmissionV2Request
      | CustomPracticeCreateSpeakingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>> {
    const auth = this.requireAuth<CreateSubmissionV2Response>();
    if (!auth.ok) return auth.result;
    const fault = this.checkGlobalInjectedFault<CreateSubmissionV2Response>();
    if (fault) return fault;

    const profile = params.profileOverride ?? this.activeProfile;
    const req = params.payload as CustomPracticeCreateSpeakingSubmissionV2Request;
    const fingerprint = `${profile}:${JSON.stringify(req)}`;

    const idem = this.checkIdempotency<CreateSubmissionV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/speaking/submissions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      (req.assessment_scope || req.custom_question_id || req.prompt_title)
    ) {
      return buildErrorResult(
        422,
        'api_profile_required',
        'Extended speaking submission fields require X-SW-API-Profile: custom-practice-v1.',
      );
    }

    if (req.mode === 'mock') {
      return buildErrorResult(
        503,
        'capability_disabled',
        'Calibrated live Speaking mock mode is currently closed.',
      );
    }

    if (!req.consent?.cloud_text || !req.consent?.cloud_audio) {
      return buildErrorResult(
        403,
        'audio_consent_required',
        'Both cloud_text and cloud_audio consent are required for Speaking submissions.',
      );
    }

    if (!Array.isArray(req.parts) || req.parts.length === 0) {
      return buildErrorResult(
        422,
        'validation_error',
        'Speaking submission requires at least one recorded audio part.',
      );
    }

    const scope: AssessmentScope =
      req.task === 'speaking_full'
        ? 'full_speaking'
        : req.assessment_scope ?? 'single_part';

    if (req.task === 'speaking_full' && req.parts.length !== 3) {
      return buildErrorResult(
        422,
        'validation_error',
        'Full Speaking requires three distinct recorded parts (part1, part2, part3).',
      );
    }

    let savedCustom: CustomPracticeQuestionBankItemV2 | null = null;
    if (req.custom_question_id) {
      const foundQ = this.customQuestions.get(req.custom_question_id);
      if (!foundQ || foundQ.ownerUserId !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          'Referenced custom_question_id was not found.',
        );
      }
      savedCustom = foundQ.item;
    }

    const seenArtifacts = new Set<string>();
    for (const partItem of req.parts) {
      if (seenArtifacts.has(partItem.audio_artifact_id)) {
        return buildErrorResult(
          422,
          'validation_error',
          'Duplicate audio_artifact_id across parts is not permitted.',
        );
      }
      seenArtifacts.add(partItem.audio_artifact_id);

      const art = this.audioArtifacts.get(partItem.audio_artifact_id);
      if (!art || art.dto.owner_user_id !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          `Audio artifact ${partItem.audio_artifact_id} is missing or owned by another account.`,
        );
      }
      if (art.dto.part !== partItem.part) {
        return buildErrorResult(
          422,
          'artifact_part_mismatch',
          `Audio artifact was uploaded for ${art.dto.part}, not ${partItem.part}.`,
        );
      }

      if (scope === 'single_question') {
        if (!partItem.question_item_id || !art.dto.question_item_id) {
          return buildErrorResult(
            422,
            'audio_question_mismatch',
            'Single-question Speaking requires bound question_item_id on both upload and submission.',
          );
        }
        if (partItem.question_item_id !== art.dto.question_item_id) {
          return buildErrorResult(
            422,
            'audio_question_mismatch',
            'Submitted question_item_id does not match uploaded audio artifact binding.',
          );
        }
        const promptToHash = partItem.prompt ?? '';
        const expectedSha = sha256Utf8Sync(promptToHash);
        if (
          art.dto.question_text_sha256 &&
          art.dto.question_text_sha256 !== expectedSha
        ) {
          return buildErrorResult(
            422,
            'stale_question_audio_mismatch',
            'Prompt text changed after bound audio was uploaded; please re-record.',
          );
        }
        if (savedCustom?.speaking_context?.questions) {
          const matchedSavedItem = savedCustom.speaking_context.questions.find(
            (q) => q.question_item_id === partItem.question_item_id,
          );
          if (
            matchedSavedItem &&
            art.dto.question_text_sha256 &&
            sha256Utf8Sync(matchedSavedItem.text) !== art.dto.question_text_sha256
          ) {
            return buildErrorResult(
              422,
              'stale_question_audio_mismatch',
              'Saved custom question text was edited after audio capture.',
            );
          }
        }
      }
    }

    if (req.byok_connection_id) {
      const conn = this.byokConnections.get(req.byok_connection_id);
      if (!conn || conn.ownerUserId !== auth.account.user.user_id) {
        return buildErrorResult(404, 'not_found', 'BYOK connection not found.');
      }
      if (conn.dto.status === 'disconnected') {
        return buildErrorResult(
          409,
          'byok_disconnected',
          'Selected Azure Speech F0 connection is disconnected.',
        );
      }
    }

    const nowIso = new Date().toISOString();
    const submissionId = createStrongUuid();
    const combinedPrompt = req.parts
      .map((p) => p.prompt ?? savedCustom?.prompt ?? '')
      .filter(Boolean)
      .join(' | ');
    const questionSource: QuestionSource = req.custom_question_id
      ? 'custom_saved'
      : req.parts.some((p) => Boolean(p.question_id))
        ? 'catalog'
        : 'custom_inline';

    const snapshot: CustomPracticeSubmissionSnapshotV2Response = {
      submission_id: submissionId,
      skill: 'speaking',
      task: req.task,
      module: null,
      mode: req.mode,
      prompt_id: req.parts[0]?.question_id ?? null,
      prompt_version: req.parts[0]?.question_version ?? 'v1',
      prompt: combinedPrompt || 'Speaking Practice Prompt',
      answer: `[Audio Artifacts: ${req.parts.map((p) => p.audio_artifact_id).join(', ')}]`,
      answer_code_points: req.parts.length,
      speaking_parts: structuredClone(req.parts),
      consent: {
        cloud_text: Boolean(req.consent.cloud_text),
        cloud_image: false,
        cloud_audio: Boolean(req.consent.cloud_audio),
      },
      created_at: nowIso,
      assessment_scope: scope,
      question_source: questionSource,
      custom_question_id: req.custom_question_id ?? null,
      question_item_id: req.parts[0]?.question_item_id ?? null,
      prompt_snapshot: {
        question_source: questionSource,
        custom_question_id: req.custom_question_id ?? null,
        custom_question_version: savedCustom?.version_num ?? null,
        title: req.prompt_title ?? savedCustom?.title ?? null,
        skill: 'speaking',
        task: req.task,
        assessment_scope: scope,
        prompt: combinedPrompt || 'Speaking Practice Prompt',
        question_item_id: req.parts[0]?.question_item_id ?? null,
        speaking_parts: req.parts.map((p) => {
          const art = this.audioArtifacts.get(p.audio_artifact_id)!;
          return {
            part: p.part,
            prompt: p.prompt ?? '',
            question_id: p.question_id ?? null,
            question_version: p.question_version ?? 'v1',
            question_item_id: p.question_item_id ?? null,
            questions: p.questions ?? null,
            topic_context: p.topic_context ?? null,
            cue_card_topic: p.cue_card_topic ?? null,
            cue_card_bullets: p.cue_card_bullets ?? null,
            preparation_seconds: p.preparation_seconds ?? null,
            audio_artifact_id: p.audio_artifact_id,
            audio_artifact_sha256: art.dto.sha256,
            question_text_sha256:
              art.dto.question_text_sha256 ?? sha256Utf8Sync(p.prompt ?? ''),
          };
        }),
      },
    };

    this.submissions.set(submissionId, {
      ownerUserId: auth.account.user.user_id,
      snapshot,
      rawSpeakingReq: structuredClone(req),
    });

    const receipt: CreateSubmissionV2Response = {
      submission_id: submissionId,
      skill: 'speaking',
      task: req.task,
      created_at: nowIso,
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/speaking/submissions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: receipt,
    });
    return { ok: true, status: 201, data: receipt };
  }

  /* ------------------------------------------------------------------------
     Assessment Enqueue, Job Lifecycle & Materialized Results
     ------------------------------------------------------------------------ */

  async enqueueAssessment(params: {
    submissionId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateAssessmentV2Response>> {
    const auth = this.requireAuth<CreateAssessmentV2Response>();
    if (!auth.ok) return auth.result;
    const fault = this.checkGlobalInjectedFault<CreateAssessmentV2Response>();
    if (fault) return fault;

    const profile = params.profileOverride ?? this.activeProfile;
    const fingerprint = `${profile}:${params.submissionId}`;
    const idem = this.checkIdempotency<CreateAssessmentV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/assessments',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const sub = this.submissions.get(params.submissionId);
    if (!sub || sub.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Submission not found.');
    }

    const nowIso = new Date().toISOString();
    const assessmentId = createStrongUuid();
    const jobId = createStrongUuid();

    let targetTerminal: JobState = 'succeeded';
    if (this.injectedFault === 'quota_exhausted_job') {
      targetTerminal = 'deferred';
    } else if (this.injectedFault === 'post_dispatch_failed_job') {
      targetTerminal = 'failed';
    }

    const initialState: JobState =
      this.simulatedPollSteps === 0 ? targetTerminal : 'queued';

    const job: JobStatusV2Response = {
      job_id: jobId,
      assessment_id: assessmentId,
      submission_id: params.submissionId,
      skill: sub.snapshot.skill,
      task: sub.snapshot.task,
      state: initialState,
      pipeline_stage: initialState === 'queued' ? 'queued' : 'terminal',
      asr_status:
        sub.snapshot.skill === 'speaking'
          ? initialState === 'succeeded'
            ? 'succeeded'
            : 'pending'
          : 'not_applicable',
      pa_status:
        sub.snapshot.skill === 'speaking' ? 'skipped_no_byok' : 'not_applicable',
      reason_code:
        initialState === 'deferred'
          ? 'quota_exhausted'
          : initialState === 'failed'
            ? 'provider_timeout_post_dispatch'
            : null,
      retry_after_seconds: initialState === 'deferred' ? 15 : 1,
      attempt_count: 1,
      max_attempts: 3,
      created_at: nowIso,
      updated_at: nowIso,
    };

    const storedJob: StoredJobInternal = {
      job,
      ownerUserId: auth.account.user.user_id,
      pollsRemainingBeforeTerminal: this.simulatedPollSteps,
      targetTerminalState: targetTerminal,
    };
    this.jobs.set(jobId, storedJob);

    if (initialState === 'succeeded') {
      this.materializeAssessment(storedJob);
    }

    const receipt: CreateAssessmentV2Response = {
      assessment_id: assessmentId,
      job_id: jobId,
      submission_id: params.submissionId,
      state: initialState,
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/assessments',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 202,
      data: receipt,
    });
    return { ok: true, status: 202, data: receipt };
  }

  async getJobStatus(
    jobId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<JobStatusV2Response>> {
    const auth = this.requireAuth<JobStatusV2Response>();
    if (!auth.ok) return auth.result;
    const stored = this.jobs.get(jobId);
    if (!stored || stored.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Job not found.');
    }

    const sub = this.submissions.get(stored.job.submission_id);
    const profile = profileOverride ?? this.activeProfile;
    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      sub?.snapshot.assessment_scope === 'single_question'
    ) {
      return buildErrorResult(
        404,
        'not_found',
        'Single-question job requires custom-practice-v1 profile.',
      );
    }

    if (stored.job.state === 'queued' || stored.job.state === 'processing') {
      if (stored.pollsRemainingBeforeTerminal > 1) {
        stored.pollsRemainingBeforeTerminal -= 1;
        stored.job = {
          ...stored.job,
          state: 'processing',
          pipeline_stage:
            stored.job.skill === 'speaking' ? 'asr_transcribing' : 'rubric_scoring',
          updated_at: new Date().toISOString(),
        };
      } else {
        stored.pollsRemainingBeforeTerminal = 0;
        const nextState = stored.targetTerminalState;
        stored.job = {
          ...stored.job,
          state: nextState,
          pipeline_stage: 'terminal',
          asr_status:
            stored.job.skill === 'speaking'
              ? nextState === 'succeeded'
                ? 'succeeded'
                : 'failed'
              : 'not_applicable',
          reason_code:
            nextState === 'deferred'
              ? 'quota_exhausted'
              : nextState === 'failed'
                ? 'provider_timeout_post_dispatch'
                : null,
          retry_after_seconds: nextState === 'deferred' ? 15 : null,
          updated_at: new Date().toISOString(),
        };
        if (nextState === 'succeeded') {
          this.materializeAssessment(stored);
        }
      }
    }

    return { ok: true, status: 200, data: { ...stored.job } };
  }

  async retryJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>> {
    const auth = this.requireAuth<JobStatusV2Response>();
    if (!auth.ok) return auth.result;
    const stored = this.jobs.get(params.jobId);
    if (!stored || stored.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Job not found.');
    }

    const idem = this.checkIdempotency<JobStatusV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/jobs/${params.jobId}/retry`,
      idempotencyKey: params.idempotencyKey,
      fingerprint: params.jobId,
    });
    if (idem.hit) return idem.result;

    if (stored.job.reason_code === 'provider_timeout_post_dispatch') {
      return buildErrorResult(
        409,
        'post_dispatch_retry_forbidden',
        'Post-dispatch outcome was uncertain; automatic retry blocked to protect free-tier quota.',
      );
    }
    if (stored.job.state !== 'deferred' && stored.job.state !== 'failed') {
      return buildErrorResult(
        409,
        'job_not_retryable',
        'Only deferred or pre-dispatch failed jobs can be retried.',
      );
    }

    this.injectedFault = 'none';
    stored.targetTerminalState = 'succeeded';
    stored.pollsRemainingBeforeTerminal = 1;
    stored.job = {
      ...stored.job,
      state: 'queued',
      pipeline_stage: 'queued',
      reason_code: null,
      attempt_count: stored.job.attempt_count + 1,
      updated_at: new Date().toISOString(),
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/jobs/${params.jobId}/retry`,
      idempotencyKey: params.idempotencyKey,
      fingerprint: params.jobId,
      status: 200,
      data: stored.job,
    });
    return { ok: true, status: 200, data: { ...stored.job } };
  }

  async cancelJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>> {
    const auth = this.requireAuth<JobStatusV2Response>();
    if (!auth.ok) return auth.result;
    const stored = this.jobs.get(params.jobId);
    if (!stored || stored.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Job not found.');
    }

    const idem = this.checkIdempotency<JobStatusV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/jobs/${params.jobId}/cancel`,
      idempotencyKey: params.idempotencyKey,
      fingerprint: params.jobId,
    });
    if (idem.hit) return idem.result;

    if (stored.job.state !== 'queued' && stored.job.state !== 'deferred') {
      return buildErrorResult(
        409,
        'job_not_cancellable',
        'Job has already entered active processing or terminal state.',
      );
    }

    stored.pollsRemainingBeforeTerminal = 0;
    stored.job = {
      ...stored.job,
      state: 'cancelled',
      pipeline_stage: 'terminal',
      reason_code: 'learner_cancelled',
      updated_at: new Date().toISOString(),
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/jobs/${params.jobId}/cancel`,
      idempotencyKey: params.idempotencyKey,
      fingerprint: params.jobId,
      status: 200,
      data: stored.job,
    });
    return { ok: true, status: 200, data: { ...stored.job } };
  }

  private materializeAssessment(storedJob: StoredJobInternal): void {
    const subEntry = this.submissions.get(storedJob.job.submission_id);
    if (!subEntry) return;
    const snap = subEntry.snapshot;
    const nowIso = new Date().toISOString();

    if (snap.skill === 'writing') {
      const words = countWritingWords(snap.answer);
      const minRecommended = snap.task === 'task1' ? 150 : 250;
      const baseLangBand: BandScore =
        words >= minRecommended
          ? 7.0
          : words >= Math.floor(minRecommended * 0.65)
            ? 6.0
            : 5.0;

      const firstCode = snap.task === 'task1' ? 'TA' : 'TR';
      let visualGrounding: VisualGroundingSummaryDTO | null = null;
      let withholdTaskAchievement = false;
      const limitations: LimitationItem[] = [
        {
          code: 'synthetic_demo_attempt',
          message:
            'Deterministic offline fixture assessment for UI & workflow verification (not a live AI or official IELTS score).',
          message_vi:
            'Kết quả mô phỏng cục bộ (Demo Fixture) dùng để kiểm thử luồng học tập, không phải điểm IELTS chính thức và không tính vào thống kê thật.',
        },
      ];

      if (snap.task === 'task1' && snap.module === 'academic') {
        const stimSource =
          snap.prompt_snapshot?.stimulus_source ??
          subEntry.rawWritingReq?.stimulus_source ??
          'none';
        if (stimSource === 'none') {
          withholdTaskAchievement = true;
          visualGrounding = {
            stimulus_source: 'none',
            visual_asset_id: null,
            approved_stimulus_id: null,
            grounding_status: 'missing_visual_incomplete',
            extraction_provenance: null,
            verified_facts_count: 0,
          };
          limitations.push({
            code: 'missing_visual_stimulus',
            message:
              'Academic Task 1 submitted without chart stimulus; TA and overall band are withheld.',
            message_vi:
              'Bài Academic Task 1 nộp không kèm biểu đồ đối chiếu nên tiêu chí TA và điểm tổng được giữ Chưa chấm.',
          });
        } else if (stimSource === 'private_upload') {
          const vis = snap.visual_asset_id
            ? this.visualAssets.get(snap.visual_asset_id)
            : undefined;
          if (vis && vis.meetsF05Bounds && vis.isF05SupportedKind) {
            visualGrounding = {
              stimulus_source: 'private_upload',
              visual_asset_id: vis.dto.visual_asset_id,
              approved_stimulus_id: null,
              grounding_status: 'grounded',
              extraction_provenance: 'f05_local_static_chart_verifier_fixture',
              verified_facts_count: 4,
            };
          } else {
            withholdTaskAchievement = true;
            visualGrounding = {
              stimulus_source: 'private_upload',
              visual_asset_id: snap.visual_asset_id ?? null,
              approved_stimulus_id: null,
              grounding_status: 'unverified_incomplete',
              extraction_provenance: 'f05_outside_supported_chart_matrix',
              verified_facts_count: 0,
            };
            limitations.push({
              code: 'visual_unverified_outside_f05_scope',
              message:
                'Uploaded chart type or resolution is outside F05 private verifier scope; TA and overall band withheld while CC, LR, and GRA remain scored.',
              message_vi:
                'Bài này chưa đủ căn cứ chấm biểu đồ tự động (ngoài nhóm cột đơn, đường đơn hoặc bảng số rõ nét); hệ thống vẫn chấm đầy đủ CC, LR, GRA và giữ trung thực TA ở mức Chưa chấm.',
            });
          }
        } else if (stimSource === 'approved_dataset') {
          visualGrounding = {
            stimulus_source: 'approved_dataset',
            visual_asset_id: null,
            approved_stimulus_id:
              snap.prompt_snapshot?.approved_stimulus_id ?? 'approved-registry-v1',
            grounding_status: 'grounded',
            extraction_provenance: 'approved_catalog_registry',
            verified_facts_count: 6,
          };
        }
      }

      const c1Band: BandScoreOrNull = withholdTaskAchievement
        ? null
        : baseLangBand;
      const ccBand: BandScore = roundToHalfBand(baseLangBand + 0.5);
      const lrBand: BandScore = baseLangBand;
      const graBand: BandScore = roundToHalfBand(baseLangBand - 0.5);

      const overallEstimate: BandScoreOrNull = withholdTaskAchievement
        ? null
        : roundToHalfBand((baseLangBand + ccBand + lrBand + graBand) / 4);

      const criteria: CriterionEvaluation[] = [
        {
          code: firstCode,
          band: c1Band,
          rationale: withholdTaskAchievement
            ? 'Task Achievement withheld because chart facts could not be verified against grounded stimulus data.'
            : `Addresses the prompt (${words} words) with clear main points matching the ${snap.task.toUpperCase()} rubric.`,
          rationale_vi: withholdTaskAchievement
            ? 'Chưa chấm TA do thiếu dữ liệu đối chiếu số liệu biểu đồ đã xác minh.'
            : `Bài viết (${words} từ) bám sát yêu cầu trọng tâm của đề bài và triển khai luận điểm rõ ràng.`,
        },
        {
          code: 'CC',
          band: ccBand,
          rationale: 'Paragraphing and cohesive progression guide the reader cleanly.',
          rationale_vi:
            'Chia đoạn hợp lý, mạch chuyển ý giữa các câu tự nhiên và dễ theo dõi.',
        },
        {
          code: 'LR',
          band: lrBand,
          rationale: 'Appropriate topic vocabulary with natural collocation control.',
          rationale_vi:
            'Vốn từ vựng phù hợp chủ đề học thuật, kết hợp cụm từ tự nhiên.',
        },
        {
          code: 'GRA',
          band: graBand,
          rationale: 'Mix of simple and complex clause structures; review article and tense consistency.',
          rationale_vi:
            'Kết hợp được câu đơn và câu phức; cần rà soát thêm mạo từ và sự thống nhất thì.',
        },
      ];

      const evidence: EvidenceItemV2[] = [];
      const ev1 = extractFirstSentenceTextEvidence(
        snap.answer,
        'CC',
        'Câu mở đầu đặt ngữ cảnh rõ ràng, dẫn dắt mạch lập luận trực diện vào đề bài.',
      );
      if (ev1) evidence.push(ev1);

      const dto: CustomPracticeAssessmentV2Response = {
        assessment_id: storedJob.job.assessment_id,
        submission_id: snap.submission_id,
        skill: 'writing',
        task: snap.task,
        module: snap.module ?? 'academic',
        mode: snap.mode,
        quality: withholdTaskAchievement ? 'incomplete' : 'provisional',
        overall_estimate: overallEstimate,
        is_four_skill_ielts_overall: false,
        criteria,
        evidence,
        visual_grounding: visualGrounding,
        limitations,
        versions: {
          rubric: 'sw-writing-rubric-v2',
          protocol: 'sw-api-v2-e790551',
          model: 'deterministic-fixture-examiner-v2',
          calibration: null,
        },
        model_runs: [
          {
            role: 'primary',
            provider_id: 'deterministic_fixture_examiner',
            model_version: 'fixture-v2.0',
          },
        ],
        created_at: storedJob.job.created_at,
        materialized_at: nowIso,
        assessment_scope: 'full_task',
        question_source: snap.question_source ?? 'catalog',
        custom_question_id: snap.custom_question_id ?? null,
        prompt_snapshot: snap.prompt_snapshot ?? null,
      };

      this.assessments.set(dto.assessment_id, {
        ownerUserId: storedJob.ownerUserId,
        dto,
      });
      return;
    }

    // Speaking Assessment Materialization
    const scope: AssessmentScope = snap.assessment_scope ?? 'single_part';
    const isSingleQuestion = scope === 'single_question';
    const spkReq = subEntry.rawSpeakingReq;

    // V2-15: Pronunciation (P) is ONLY non-null when an active verified Azure F0 BYOK connection was actually bound!
    let activeByokRegion: string | null = null;
    if (spkReq?.byok_connection_id) {
      const conn = this.byokConnections.get(spkReq.byok_connection_id);
      if (
        conn &&
        conn.ownerUserId === storedJob.ownerUserId &&
        conn.dto.status === 'active' &&
        conn.dto.outbound_gate_status === 'ready_when_consented'
      ) {
        activeByokRegion = conn.dto.region;
      }
    }

    const parts = snap.speaking_parts ?? [];
    let totalDurationMs = 0;
    const segments = parts.map((p, idx) => {
      const art = this.audioArtifacts.get(p.audio_artifact_id);
      const dur = art?.dto.duration_ms ?? 4000;
      totalDurationMs += dur;
      const catMatch = LUMIBAND_SPEAKING_CATALOG.find(
        (c) => c.id === p.question_id || c.part === p.part,
      );
      const text =
        catMatch?.illustrativeSample.transcript ??
        `Recorded learner response for ${p.part.toUpperCase()}: "${(p.prompt ?? '').slice(0, 64)}"`;
      return {
        id: `seg_${idx + 1}`,
        part: p.part,
        audio_artifact_id: p.audio_artifact_id,
        verbatim_text: text,
        start_ms: 0,
        end_ms: dur,
      };
    });

    const pBand: BandScoreOrNull = activeByokRegion ? 6.5 : null;
    const fcBand: BandScore = 6.5;
    const lrBand: BandScore = 7.0;
    const graBand: BandScore = 6.5;

    const overallEstimate: BandScoreOrNull = isSingleQuestion
      ? null
      : pBand !== null
        ? roundToHalfBand((fcBand + lrBand + graBand + pBand) / 4)
        : null;

    const limitations: LimitationItem[] = [
      {
        code: 'synthetic_demo_attempt',
        message:
          'Deterministic offline fixture speaking evaluation (zero external cloud calls).',
        message_vi:
          'Kết quả mô phỏng cục bộ (Demo Fixture), không phải điểm thi IELTS chính thức.',
      },
    ];
    if (isSingleQuestion) {
      limitations.push({
        code: 'single_question_speaking_practice_only',
        message:
          'Single-question Speaking practice withholds overall band estimate by contract.',
        message_vi:
          'Chế độ luyện lẻ 1 câu chỉ phản hồi từng tiêu chí để bạn sửa câu trả lời, không cấp điểm Band tổng Speaking.',
      });
    }
    if (pBand === null) {
      limitations.push({
        code: 'pronunciation_unscored_without_byok',
        message:
          'Pronunciation criterion (P) is withheld because no active Azure Speech F0 BYOK connection was executed for this attempt.',
        message_vi:
          'Tiêu chí Phát âm (P) được giữ Chưa chấm do lượt nộp này không gắn kết nối Azure Speech F0 hoạt động.',
      });
    }

    storedJob.job = {
      ...storedJob.job,
      pa_status: activeByokRegion ? 'succeeded' : 'skipped_no_byok',
    };

    const audioEvidence: EvidenceItemV2[] =
      segments.length > 0
        ? [
            {
              id: `ev_aud_${createStrongUuid().slice(0, 8)}`,
              kind: 'audio',
              criterion: 'FC',
              audio_artifact_id: segments[0].audio_artifact_id,
              part: segments[0].part,
              start_ms: 0,
              end_ms: Math.min(3500, segments[0].end_ms),
              transcript_quote: segments[0].verbatim_text.slice(0, 110),
              evidence_source: 'asr_transcript',
              source_model_version: 'fixture-asr-v2',
              comment:
                'Mở đầu câu trả lời mạch lạc, giữ nhịp nói ổn định trong mốc thời gian đã xác minh.',
            },
          ]
        : [];

    const dto: CustomPracticeAssessmentV2Response = {
      assessment_id: storedJob.job.assessment_id,
      submission_id: snap.submission_id,
      skill: 'speaking',
      task: snap.task,
      module: null,
      mode: snap.mode,
      quality:
        isSingleQuestion || overallEstimate === null
          ? 'incomplete'
          : 'provisional',
      overall_estimate: overallEstimate,
      is_four_skill_ielts_overall: false,
      criteria: [
        {
          code: 'FC',
          band: fcBand,
          rationale: 'Maintains coherent flow with natural discourse connectors.',
          rationale_vi: 'Mạch nói tự nhiên, phát triển ý có lý do và ví dụ rõ ràng.',
        },
        {
          code: 'LR',
          band: lrBand,
          rationale: 'Good idiomatic phrasing relevant to the topic.',
          rationale_vi: 'Sử dụng cụm từ theo chủ đề linh hoạt và tự nhiên.',
        },
        {
          code: 'GRA',
          band: graBand,
          rationale: 'Produces complex clauses accurately with minor tense slips.',
          rationale_vi: 'Có cấu trúc câu phức tốt; lưu ý giữ nhất quán thì quá khứ khi kể lại trải nghiệm.',
        },
        {
          code: 'P',
          band: pBand,
          rationale:
            pBand !== null
              ? 'Clear word stress and intelligible connected speech.'
              : 'Pronunciation not scored because Azure Speech F0 BYOK was not executed on this attempt.',
          rationale_vi:
            pBand !== null
              ? 'Trọng âm từ và nhịp nối âm rõ ràng qua kiểm tra mô phỏng F0.'
              : 'Chưa chấm Phát âm (P) vì lượt nộp này chưa chạy qua khóa Azure Speech F0.',
        },
      ],
      evidence: audioEvidence,
      speaking_transcript: {
        raw_text: segments.map((s) => s.verbatim_text).join(' '),
        normalized_text: segments.map((s) => s.verbatim_text).join(' '),
        segments,
        words: [],
        asr_model_version: 'fixture-asr-v2',
        decoded_duration_ms: totalDurationMs,
        admission_estimated_seconds: Math.max(1, Math.ceil(totalDurationMs / 1000)),
        provider_reported_seconds: null,
        billed_seconds: activeByokRegion
          ? Math.max(1, Math.ceil(totalDurationMs / 1000))
          : 0,
        pa_summary: activeByokRegion
          ? {
              executed: true,
              mode: 'unscripted_short_rest',
              region: activeByokRegion,
              assessed_words_count: 28,
              accuracy_score_0_100: 81,
              fluency_score_0_100: 79,
              note: 'Simulated fixture PA summary (no external Azure call performed).',
            }
          : {
              executed: false,
              mode: 'not_executed',
              region: null,
              assessed_words_count: 0,
              accuracy_score_0_100: null,
              fluency_score_0_100: null,
              note: 'PA not executed without active Azure Speech F0 connection.',
            },
      },
      limitations,
      versions: {
        rubric: 'sw-speaking-rubric-v2',
        protocol: 'sw-api-v2-e790551',
        model: 'deterministic-fixture-examiner-v2',
        calibration: null,
      },
      model_runs: [
        {
          role: 'asr',
          provider_id: 'fixture_asr_transcriber',
          model_version: 'fixture-asr-v2',
        },
        {
          role: 'primary',
          provider_id: 'deterministic_fixture_examiner',
          model_version: 'fixture-v2.0',
        },
      ],
      created_at: storedJob.job.created_at,
      materialized_at: nowIso,
      assessment_scope: scope,
      question_source: snap.question_source ?? 'catalog',
      custom_question_id: snap.custom_question_id ?? null,
      question_item_id: snap.question_item_id ?? null,
      prompt_snapshot: snap.prompt_snapshot ?? null,
    };

    this.assessments.set(dto.assessment_id, {
      ownerUserId: storedJob.ownerUserId,
      dto,
    });
  }

  async getAssessment(
    assessmentId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAssessmentV2Response | AssessmentV2Response>
  > {
    const auth = this.requireAuth<CustomPracticeAssessmentV2Response>();
    if (!auth.ok) return auth.result;

    // Check if job exists for this assessmentId but is not ready yet -> 409 result_not_ready!
    for (const j of this.jobs.values()) {
      if (
        j.ownerUserId === auth.account.user.user_id &&
        j.job.assessment_id === assessmentId &&
        j.job.state !== 'succeeded'
      ) {
        return buildErrorResult(
          409,
          'result_not_ready',
          `Assessment ${assessmentId} has not materialized yet (job state: ${j.job.state}).`,
          j.job.state === 'queued' || j.job.state === 'processing',
        );
      }
    }

    const found = this.assessments.get(assessmentId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Assessment not found.');
    }

    const profile = profileOverride ?? this.activeProfile;
    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      found.dto.assessment_scope === 'single_question'
    ) {
      return buildErrorResult(
        404,
        'not_found',
        'Single-question assessment requires X-SW-API-Profile: custom-practice-v1.',
      );
    }

    return { ok: true, status: 200, data: structuredClone(found.dto) };
  }

  async listAssessments(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeAssessmentHistoryListV2Response>> {
    const auth = this.requireAuth<CustomPracticeAssessmentHistoryListV2Response>();
    if (!auth.ok) return auth.result;
    const profile = params?.profileOverride ?? this.activeProfile;

    const allOwned = Array.from(this.assessments.values())
      .filter((entry) => entry.ownerUserId === auth.account.user.user_id)
      .filter((entry) => {
        if (
          profile !== SW_API_EXTENDED_PROFILE_VALUE &&
          entry.dto.assessment_scope === 'single_question'
        ) {
          return false;
        }
        if (params?.skill && entry.dto.skill !== params.skill) return false;
        if (params?.task && entry.dto.task !== params.task) return false;
        if (params?.mode && entry.dto.mode !== params.mode) return false;
        if (
          params?.assessment_scope &&
          entry.dto.assessment_scope !== params.assessment_scope
        ) {
          return false;
        }
        if (
          params?.custom_question_id &&
          entry.dto.custom_question_id !== params.custom_question_id
        ) {
          return false;
        }
        return true;
      })
      .sort((a, b) => b.dto.created_at.localeCompare(a.dto.created_at));

    const items: CustomPracticeAssessmentHistoryItemV2[] = allOwned.map(
      ({ dto }) => ({
        assessment_id: dto.assessment_id,
        submission_id: dto.submission_id,
        skill: dto.skill,
        task: dto.task,
        module: dto.module ?? null,
        mode: dto.mode,
        protocol_version: dto.versions.protocol,
        job_state: 'succeeded',
        quality: dto.quality,
        overall_estimate: dto.overall_estimate,
        created_at: dto.created_at,
        materialized_at: dto.materialized_at,
        ...(profile === SW_API_EXTENDED_PROFILE_VALUE
          ? {
              prompt_title:
                dto.prompt_snapshot?.title ??
                dto.prompt_snapshot?.prompt.slice(0, 68) ??
                null,
              assessment_scope: dto.assessment_scope ?? null,
              question_source: dto.question_source ?? null,
              custom_question_id: dto.custom_question_id ?? null,
              question_item_id: dto.question_item_id ?? null,
            }
          : {}),
      }),
    );

    return {
      ok: true,
      status: 200,
      data: {
        items,
        next_cursor: null,
        has_more: false,
      },
    };
  }

  async listSubmissions(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeSubmissionHistoryListV2Response>> {
    const auth = this.requireAuth<CustomPracticeSubmissionHistoryListV2Response>();
    if (!auth.ok) return auth.result;
    const profile = params?.profileOverride ?? this.activeProfile;

    const owned = Array.from(this.submissions.values())
      .filter((entry) => entry.ownerUserId === auth.account.user.user_id)
      .filter((entry) => {
        if (
          profile !== SW_API_EXTENDED_PROFILE_VALUE &&
          entry.snapshot.assessment_scope === 'single_question'
        ) {
          return false;
        }
        if (params?.skill && entry.snapshot.skill !== params.skill) return false;
        if (params?.task && entry.snapshot.task !== params.task) return false;
        if (params?.mode && entry.snapshot.mode !== params.mode) return false;
        return true;
      })
      .sort((a, b) =>
        b.snapshot.created_at.localeCompare(a.snapshot.created_at),
      );

    const items: CustomPracticeSubmissionHistoryItemV2[] = owned.map(
      ({ snapshot }) => {
        const latestJob = Array.from(this.jobs.values()).find(
          (j) => j.job.submission_id === snapshot.submission_id,
        );
        const latestAss = latestJob
          ? this.assessments.get(latestJob.job.assessment_id)
          : undefined;
        return {
          submission_id: snapshot.submission_id,
          skill: snapshot.skill,
          task: snapshot.task,
          module: snapshot.module ?? null,
          mode: snapshot.mode,
          prompt_preview: snapshot.prompt.slice(0, 120),
          answer_code_points: snapshot.answer_code_points,
          latest_assessment_id: latestJob?.job.assessment_id ?? null,
          latest_job_state: latestJob?.job.state ?? null,
          latest_quality: latestAss?.dto.quality ?? null,
          latest_overall_estimate: latestAss?.dto.overall_estimate ?? null,
          created_at: snapshot.created_at,
          ...(profile === SW_API_EXTENDED_PROFILE_VALUE
            ? {
                prompt_title: snapshot.prompt_snapshot?.title ?? null,
                assessment_scope: snapshot.assessment_scope ?? null,
                question_source: snapshot.question_source ?? null,
                custom_question_id: snapshot.custom_question_id ?? null,
                question_item_id: snapshot.question_item_id ?? null,
              }
            : {}),
        };
      },
    );

    return {
      ok: true,
      status: 200,
      data: {
        items,
        next_cursor: null,
        has_more: false,
      },
    };
  }

  async getSubmissionSnapshot(
    submissionId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<CustomPracticeSubmissionSnapshotV2Response>> {
    const auth = this.requireAuth<CustomPracticeSubmissionSnapshotV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.submissions.get(submissionId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Submission not found.');
    }
    const profile = profileOverride ?? this.activeProfile;
    if (
      profile !== SW_API_EXTENDED_PROFILE_VALUE &&
      found.snapshot.assessment_scope === 'single_question'
    ) {
      return buildErrorResult(
        404,
        'not_found',
        'Single-question submission requires custom-practice-v1 profile.',
      );
    }
    return {
      ok: true,
      status: 200,
      data: structuredClone(found.snapshot),
    };
  }

  /* ------------------------------------------------------------------------
     Full Writing 1:2 Composite (sw-writing-1to2-v1 / sw-rounding-v1)
     ------------------------------------------------------------------------ */

  async createWritingComposite(params: {
    payload: CreateWritingCompositeV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<WritingCompositeV2Response>> {
    const auth = this.requireAuth<WritingCompositeV2Response>();
    if (!auth.ok) return auth.result;

    const fingerprint = JSON.stringify(params.payload);
    const idem = this.checkIdempotency<WritingCompositeV2Response>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/composites',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const a1 = this.assessments.get(params.payload.task1_assessment_id);
    const a2 = this.assessments.get(params.payload.task2_assessment_id);

    // Check pending job -> 409 result_not_ready
    const pending1 = Array.from(this.jobs.values()).find(
      (j) =>
        j.ownerUserId === auth.account.user.user_id &&
        j.job.assessment_id === params.payload.task1_assessment_id &&
        j.job.state !== 'succeeded',
    );
    const pending2 = Array.from(this.jobs.values()).find(
      (j) =>
        j.ownerUserId === auth.account.user.user_id &&
        j.job.assessment_id === params.payload.task2_assessment_id &&
        j.job.state !== 'succeeded',
    );
    if (pending1 || pending2) {
      return buildErrorResult(
        409,
        'result_not_ready',
        'Both Task 1 and Task 2 assessments must materialize before computing composite.',
        true,
      );
    }

    if (
      !a1 ||
      !a2 ||
      a1.ownerUserId !== auth.account.user.user_id ||
      a2.ownerUserId !== auth.account.user.user_id
    ) {
      return buildErrorResult(
        404,
        'not_found',
        'One or both component assessments were not found for this learner.',
      );
    }

    if (
      a1.dto.skill !== 'writing' ||
      a1.dto.task !== 'task1' ||
      a2.dto.skill !== 'writing' ||
      a2.dto.task !== 'task2' ||
      a1.dto.module !== a2.dto.module
    ) {
      return buildErrorResult(
        422,
        'incompatible_composite_components',
        'Composite requires one Task 1 and one Task 2 Writing assessment from the same module.',
      );
    }

    if (a1.dto.overall_estimate === null || a2.dto.overall_estimate === null) {
      return buildErrorResult(
        422,
        'composite_component_incomplete',
        'Cannot compute complete Writing composite when Task 1 or Task 2 band is withheld/incomplete.',
      );
    }

    // Official 1:2 weighting: (task1 + 2 * task2) / 3 rounded to nearest 0.5 half-up
    const weightedRaw =
      (a1.dto.overall_estimate + 2 * a2.dto.overall_estimate) / 3;
    const compositeBand = roundToHalfBand(weightedRaw);

    const dto: WritingCompositeV2Response = {
      composite_id: createStrongUuid(),
      skill: 'writing',
      module: a1.dto.module ?? 'academic',
      session_id: params.payload.session_id ?? null,
      rounding_version: 'sw-rounding-v1',
      weight_policy: 'sw-writing-1to2-v1',
      task1_assessment_id: a1.dto.assessment_id,
      task2_assessment_id: a2.dto.assessment_id,
      task1_band: a1.dto.overall_estimate,
      task2_band: a2.dto.overall_estimate,
      writing_band_estimate: compositeBand,
      quality: 'provisional',
      is_four_skill_ielts_overall: false,
      limitations: [
        {
          code: 'synthetic_demo_attempt',
          message:
            'Synchronous 1:2 Writing composite calculated in offline fixture mode (not a 4-skill IELTS overall band).',
          message_vi:
            'Điểm gộp Writing theo tỷ trọng chuẩn 1:2 (Task 2 gấp đôi Task 1), chỉ phản ánh kỹ năng Viết trong chế độ Demo.',
        },
      ],
      created_at: new Date().toISOString(),
    };

    this.composites.set(dto.composite_id, {
      ownerUserId: auth.account.user.user_id,
      dto,
    });
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/writing/composites',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: dto,
    });
    return { ok: true, status: 201, data: dto };
  }

  async getWritingComposite(
    compositeId: string,
  ): Promise<SwApiResult<WritingCompositeV2Response>> {
    const auth = this.requireAuth<WritingCompositeV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.composites.get(compositeId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Writing composite not found.');
    }
    return { ok: true, status: 200, data: structuredClone(found.dto) };
  }

  /* ------------------------------------------------------------------------
     Disputes
     ------------------------------------------------------------------------ */

  async listDisputes(
    assessmentId: string,
  ): Promise<SwApiResult<DisputeListV2Response>> {
    const auth = this.requireAuth<DisputeListV2Response>();
    if (!auth.ok) return auth.result;
    const ass = this.assessments.get(assessmentId);
    if (!ass || ass.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Assessment not found.');
    }
    const existing = this.disputes.get(assessmentId);
    return {
      ok: true,
      status: 200,
      data: { items: existing ? structuredClone(existing.items) : [] },
    };
  }

  async createDispute(params: {
    assessmentId: string;
    payload: CreateDisputeRequest;
    idempotencyKey: string;
  }): Promise<SwApiResult<CreateDisputeResponse>> {
    const auth = this.requireAuth<CreateDisputeResponse>();
    if (!auth.ok) return auth.result;
    const ass = this.assessments.get(params.assessmentId);
    if (!ass || ass.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Assessment not found.');
    }

    const fingerprint = JSON.stringify(params.payload);
    const idem = this.checkIdempotency<CreateDisputeResponse>({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/assessments/${params.assessmentId}/disputes`,
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const classification =
      params.payload.reference_kind === 'observable_error'
        ? 'observable_defect_triage'
        : params.payload.reference_kind === 'human_same_submission'
          ? 'same_submission_delta'
          : 'unverified_dispute';

    const disputeId = createStrongUuid();
    const modelBand = params.payload.criterion
      ? (ass.dto.criteria.find((c) => c.code === params.payload.criterion)?.band ??
          null)
      : ass.dto.overall_estimate;

    const item: DisputeMetadataItem = {
      dispute_id: disputeId,
      assessment_id: params.assessmentId,
      criterion: params.payload.criterion ?? null,
      reason: params.payload.reason,
      evidence_id: params.payload.evidence_id ?? null,
      reference_kind: params.payload.reference_kind,
      reported_band: params.payload.reported_band ?? null,
      model_band_snapshot: modelBand,
      delta_vs_model:
        typeof params.payload.reported_band === 'number' &&
        typeof modelBand === 'number'
          ? Number((params.payload.reported_band - modelBand).toFixed(1))
          : null,
      status: 'unverified_dispute',
      classification,
      created_at: new Date().toISOString(),
    };

    const cur = this.disputes.get(params.assessmentId) ?? {
      ownerUserId: auth.account.user.user_id,
      items: [],
    };
    cur.items.unshift(item);
    this.disputes.set(params.assessmentId, cur);

    const res: CreateDisputeResponse = {
      dispute_id: disputeId,
      status: 'unverified_dispute',
      classification,
    };
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `POST /api/v2/assessments/${params.assessmentId}/disputes`,
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: res,
    });
    return { ok: true, status: 201, data: res };
  }

  /* ------------------------------------------------------------------------
     Question Bank (Built-in Read-Only Catalog + Owner Custom CRUD)
     ------------------------------------------------------------------------ */

  private buildCatalogQuestionItems(): CustomPracticeQuestionBankItemV2[] {
    const writingItems: CustomPracticeQuestionBankItemV2[] =
      LUMIBAND_WRITING_CATALOG.map((w) => ({
        question_id: w.id,
        version: w.version,
        skill: 'writing',
        task: w.task,
        module: w.module,
        stimulus_kind: w.stimulusKind ?? null,
        prompt: w.prompt,
        provenance: 'lumiband_synthetic_cc0_catalog',
        source: 'catalog',
        title: w.title,
        task_subtype: w.taskSubtype,
        gt_letter_context: w.gtLetterContext ?? null,
        stimulus_source: w.hasVisual ? 'approved_dataset' : 'none',
        approved_stimulus_id: w.approvedStimulusId ?? null,
        tags: [w.categoryLabel, w.subTypeLabel],
        version_num: 1,
        is_archived: false,
      }));

    const speakingItems: CustomPracticeQuestionBankItemV2[] =
      LUMIBAND_SPEAKING_CATALOG.map((s) => ({
        question_id: s.id,
        version: s.version,
        skill: 'speaking',
        task: s.part,
        module: null,
        prompt: s.prompt,
        provenance: 'lumiband_synthetic_cc0_catalog',
        source: 'catalog',
        title: s.title,
        speaking_context: {
          questions: s.questions.map((q) => ({
            question_item_id: q.question_item_id,
            position: q.position,
            text: q.text,
          })),
          topic_context: s.topicContext ?? null,
          cue_card_topic: s.part === 'part2' ? s.title : null,
          cue_card_bullets: s.cueBullets ? [...s.cueBullets] : null,
          preparation_seconds: s.part === 'part2' ? 60 : null,
        },
        tags: [s.partLabel, s.category],
        version_num: 1,
        is_archived: false,
      }));

    return [...writingItems, ...speakingItems];
  }

  async listQuestions(
    params?: ListQuestionsParamsV2,
  ): Promise<SwApiResult<CustomPracticeQuestionBankListV2Response>> {
    const auth = this.requireAuth<CustomPracticeQuestionBankListV2Response>();
    if (!auth.ok) return auth.result;

    const profile = params?.profileOverride ?? this.activeProfile;
    const catalog = this.buildCatalogQuestionItems();

    if (profile !== SW_API_EXTENDED_PROFILE_VALUE) {
      // Legacy C21 returns catalog only
      return {
        ok: true,
        status: 200,
        data: { items: catalog, next_cursor: null, has_more: false },
      };
    }

    const ownedCustom = Array.from(this.customQuestions.values())
      .filter((c) => c.ownerUserId === auth.account.user.user_id)
      .map((c) => structuredClone(c.item));

    const source = params?.source ?? 'all';
    let combined: CustomPracticeQuestionBankItemV2[] = [];
    if (source === 'catalog') combined = catalog;
    else if (source === 'custom') combined = ownedCustom;
    else combined = [...ownedCustom, ...catalog];

    const filtered = combined.filter((item) => {
      if (!params?.include_archived && item.is_archived) return false;
      if (params?.skill && item.skill !== params.skill) return false;
      if (params?.task && item.task !== params.task) return false;
      if (params?.module && item.module !== params.module) return false;
      if (params?.q && params.q.trim()) {
        const needle = params.q.trim().toLowerCase();
        const hay = `${item.title ?? ''} ${item.prompt} ${(item.tags ?? []).join(' ')}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });

    return {
      ok: true,
      status: 200,
      data: {
        items: filtered,
        next_cursor: null,
        has_more: false,
      },
    };
  }

  async getQuestion(
    questionId: string,
  ): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    const auth = this.requireAuth<CustomPracticeQuestionBankItemV2>();
    if (!auth.ok) return auth.result;
    const cat = this.buildCatalogQuestionItems().find(
      (c) => c.question_id === questionId,
    );
    if (cat) return { ok: true, status: 200, data: cat };

    const custom = this.customQuestions.get(questionId);
    if (!custom || custom.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Question not found.');
    }
    return { ok: true, status: 200, data: structuredClone(custom.item) };
  }

  async createCustomQuestion(params: {
    payload: CreateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    const auth = this.requireAuth<CustomPracticeQuestionBankItemV2>();
    if (!auth.ok) return auth.result;

    const fingerprint = JSON.stringify(params.payload);
    const idem = this.checkIdempotency<CustomPracticeQuestionBankItemV2>({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/questions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    if (!params.payload.prompt || !params.payload.prompt.trim()) {
      return buildErrorResult(
        422,
        'validation_error',
        'Question prompt cannot be empty.',
      );
    }

    if (params.payload.visual_asset_id) {
      const vis = this.visualAssets.get(params.payload.visual_asset_id);
      if (!vis || vis.dto.owner_user_id !== auth.account.user.user_id) {
        return buildErrorResult(
          404,
          'not_found',
          'Referenced visual_asset_id not found for current learner.',
        );
      }
    }

    const nowIso = new Date().toISOString();
    const qId = createStrongUuid();
    const speakingQuestions = params.payload.speaking_context?.questions?.map(
      (q, i) => ({
        question_item_id:
          q.question_item_id && q.question_item_id.trim()
            ? q.question_item_id.trim()
            : `qi_${createStrongUuid().slice(0, 8)}`,
        position: q.position > 0 ? q.position : i + 1,
        text: q.text,
      }),
    );

    const item: CustomPracticeQuestionBankItemV2 = {
      question_id: qId,
      version: 'v1',
      version_num: 1,
      skill: params.payload.skill,
      task: params.payload.task,
      module: params.payload.module ?? null,
      task_subtype: params.payload.task_subtype ?? null,
      title:
        params.payload.title?.trim() ||
        params.payload.prompt.trim().slice(0, 64),
      prompt: params.payload.prompt,
      provenance: 'learner_custom_question',
      source: 'custom',
      gt_letter_context: params.payload.gt_letter_context ?? null,
      stimulus_source:
        params.payload.stimulus_source ??
        (params.payload.visual_asset_id ? 'private_upload' : 'none'),
      approved_stimulus_id: params.payload.approved_stimulus_id ?? null,
      visual_asset_id: params.payload.visual_asset_id ?? null,
      stimulus_kind: params.payload.visual_asset_id
        ? (this.visualAssets.get(params.payload.visual_asset_id)?.dto
            .stimulus_kind ?? null)
        : null,
      structured_visual_context:
        params.payload.structured_visual_context ?? null,
      speaking_context: params.payload.speaking_context
        ? {
            questions: speakingQuestions ?? null,
            topic_context: params.payload.speaking_context.topic_context ?? null,
            cue_card_topic:
              params.payload.speaking_context.cue_card_topic ?? null,
            cue_card_bullets:
              params.payload.speaking_context.cue_card_bullets ?? null,
            preparation_seconds:
              params.payload.speaking_context.preparation_seconds ?? null,
          }
        : params.payload.skill === 'speaking'
          ? {
              questions: [
                {
                  question_item_id: `qi_${createStrongUuid().slice(0, 8)}`,
                  position: 1,
                  text: params.payload.prompt,
                },
              ],
              topic_context: null,
              cue_card_topic:
                params.payload.task === 'part2'
                  ? (params.payload.title ?? params.payload.prompt.slice(0, 60))
                  : null,
              cue_card_bullets: null,
              preparation_seconds: params.payload.task === 'part2' ? 60 : null,
            }
          : null,
      tags: params.payload.tags ?? [],
      is_archived: false,
      archived_at: null,
      created_at: nowIso,
      updated_at: nowIso,
    };

    this.customQuestions.set(qId, {
      ownerUserId: auth.account.user.user_id,
      item,
    });
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: 'POST /api/v2/questions',
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 201,
      data: item,
    });
    return { ok: true, status: 201, data: structuredClone(item) };
  }

  async updateCustomQuestion(params: {
    questionId: string;
    payload: UpdateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    const auth = this.requireAuth<CustomPracticeQuestionBankItemV2>();
    if (!auth.ok) return auth.result;

    const isCatalog = this.buildCatalogQuestionItems().some(
      (c) => c.question_id === params.questionId,
    );
    if (isCatalog) {
      return buildErrorResult(
        403,
        'catalog_question_read_only',
        'Built-in catalog questions are read-only.',
      );
    }

    const existing = this.customQuestions.get(params.questionId);
    if (!existing || existing.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'Custom question not found.');
    }

    const fingerprint = JSON.stringify(params.payload);
    const idem = this.checkIdempotency<CustomPracticeQuestionBankItemV2>({
      ownerUserId: auth.account.user.user_id,
      operationKey: `PATCH /api/v2/questions/${params.questionId}`,
      idempotencyKey: params.idempotencyKey,
      fingerprint,
    });
    if (idem.hit) return idem.result;
    if (idem.conflictResult) return idem.conflictResult;

    const nowIso = new Date().toISOString();
    const nextVersionNum = (existing.item.version_num ?? 1) + 1;
    const isArchived =
      typeof params.payload.is_archived === 'boolean'
        ? params.payload.is_archived
        : Boolean(existing.item.is_archived);

    const updatedSpeakingQuestions =
      params.payload.speaking_context?.questions?.map((q, idx) => ({
        question_item_id:
          q.question_item_id && q.question_item_id.trim()
            ? q.question_item_id.trim()
            : existing.item.speaking_context?.questions?.[idx]?.question_item_id ??
              `qi_${createStrongUuid().slice(0, 8)}`,
        position: q.position > 0 ? q.position : idx + 1,
        text: q.text,
      }));

    // If prompt changed on a single-item speaking question without explicit speaking_context, keep question_item_id stable and update its text!
    let nextSpeakingCtx = existing.item.speaking_context ?? null;
    if (params.payload.speaking_context) {
      nextSpeakingCtx = {
        questions:
          updatedSpeakingQuestions ?? existing.item.speaking_context?.questions ?? null,
        topic_context:
          params.payload.speaking_context.topic_context ??
          existing.item.speaking_context?.topic_context ??
          null,
        cue_card_topic:
          params.payload.speaking_context.cue_card_topic ??
          existing.item.speaking_context?.cue_card_topic ??
          null,
        cue_card_bullets:
          params.payload.speaking_context.cue_card_bullets ??
          existing.item.speaking_context?.cue_card_bullets ??
          null,
        preparation_seconds:
          params.payload.speaking_context.preparation_seconds ??
          existing.item.speaking_context?.preparation_seconds ??
          null,
      };
    } else if (
      existing.item.skill === 'speaking' &&
      params.payload.prompt &&
      existing.item.speaking_context?.questions?.length === 1
    ) {
      nextSpeakingCtx = {
        ...existing.item.speaking_context,
        questions: [
          {
            ...existing.item.speaking_context.questions[0],
            text: params.payload.prompt,
          },
        ],
      };
    }

    const updated: CustomPracticeQuestionBankItemV2 = {
      ...existing.item,
      title:
        params.payload.title !== undefined
          ? params.payload.title
          : existing.item.title,
      prompt: params.payload.prompt ?? existing.item.prompt,
      task_subtype:
        params.payload.task_subtype !== undefined
          ? params.payload.task_subtype
          : existing.item.task_subtype,
      gt_letter_context:
        params.payload.gt_letter_context !== undefined
          ? params.payload.gt_letter_context
          : existing.item.gt_letter_context,
      stimulus_source:
        params.payload.stimulus_source !== undefined
          ? params.payload.stimulus_source
          : existing.item.stimulus_source,
      visual_asset_id:
        params.payload.visual_asset_id !== undefined
          ? params.payload.visual_asset_id
          : existing.item.visual_asset_id,
      speaking_context: nextSpeakingCtx,
      tags: params.payload.tags ?? existing.item.tags ?? [],
      is_archived: isArchived,
      archived_at: isArchived ? nowIso : null,
      version_num: nextVersionNum,
      version: `v${nextVersionNum}`,
      updated_at: nowIso,
    };

    existing.item = updated;
    this.saveIdempotency({
      ownerUserId: auth.account.user.user_id,
      operationKey: `PATCH /api/v2/questions/${params.questionId}`,
      idempotencyKey: params.idempotencyKey,
      fingerprint,
      status: 200,
      data: updated,
    });
    return { ok: true, status: 200, data: structuredClone(updated) };
  }

  async deleteCustomQuestion(
    questionId: string,
  ): Promise<SwApiResult<DeleteQuestionV2Response>> {
    const auth = this.requireAuth<DeleteQuestionV2Response>();
    if (!auth.ok) return auth.result;
    const isCatalog = this.buildCatalogQuestionItems().some(
      (c) => c.question_id === questionId,
    );
    if (isCatalog) {
      return buildErrorResult(
        403,
        'catalog_question_read_only',
        'Built-in catalog questions cannot be deleted.',
      );
    }
    const existing = this.customQuestions.get(questionId);
    if (!existing || existing.ownerUserId !== auth.account.user.user_id) {
      // Repeated delete returns 404 per §12.1!
      return buildErrorResult(404, 'not_found', 'Custom question not found.');
    }
    this.customQuestions.delete(questionId);
    this.flushSimulatedServerState();
    return {
      ok: true,
      status: 200,
      data: {
        question_id: questionId,
        deleted: true,
        deleted_at: new Date().toISOString(),
      },
    };
  }

  /* ------------------------------------------------------------------------
     Azure Speech F0 BYOK Vault (Zero Raw Key Storage/Echo!)
     ------------------------------------------------------------------------ */

  async listByokConnections(): Promise<SwApiResult<ByokConnectionListV2Response>> {
    const auth = this.requireAuth<ByokConnectionListV2Response>();
    if (!auth.ok) return auth.result;
    const items = Array.from(this.byokConnections.values())
      .filter((c) => c.ownerUserId === auth.account.user.user_id)
      .map((c) => structuredClone(c.dto));
    return { ok: true, status: 200, data: { items } };
  }

  async getByokConnection(
    connectionId: string,
  ): Promise<SwApiResult<ByokConnectionV2Response>> {
    const auth = this.requireAuth<ByokConnectionV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.byokConnections.get(connectionId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'BYOK connection not found.');
    }
    return { ok: true, status: 200, data: structuredClone(found.dto) };
  }

  async upsertByokConnection(params: {
    payload: UpsertByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>> {
    const auth = this.requireAuth<ByokConnectionV2Response>();
    if (!auth.ok) return auth.result;

    if (params.payload.enable_paid_prosody) {
      return buildErrorResult(
        403,
        'paid_s0_prosody_blocked',
        'Paid S0 prosody billing is strictly blocked by zero-paid-budget policy.',
      );
    }
    if (!params.payload.consent_cloud_audio) {
      return buildErrorResult(
        403,
        'audio_consent_required',
        'Explicit consent_cloud_audio is required to register an Azure Speech F0 connection.',
      );
    }
    if (!params.payload.api_key || params.payload.api_key.trim().length < 12) {
      return buildErrorResult(
        422,
        'validation_error',
        'Azure Speech F0 key must be at least 12 characters.',
      );
    }

    let endpointHost = `${params.payload.region.trim()}.stt.speech.microsoft.com`;
    try {
      const parsed = new URL(params.payload.endpoint_url);
      if (parsed.protocol !== 'https:') {
        return buildErrorResult(
          422,
          'validation_error',
          'Azure Speech endpoint_url must use https.',
        );
      }
      endpointHost = parsed.host;
    } catch {
      return buildErrorResult(
        422,
        'validation_error',
        'Malformed endpoint_url.',
      );
    }

    const nowIso = new Date().toISOString();
    const f0Verified = Boolean(params.payload.f0_portal_verified_ack);
    // Never retain params.payload.api_key anywhere in memory or DTO!
    const dto: ByokConnectionV2Response = {
      connection_id: createStrongUuid(),
      owner_user_id: auth.account.user.user_id,
      provider: 'azure_speech',
      region: params.payload.region.trim().toLowerCase(),
      endpoint_host: endpointHost,
      stable_resource_key: `${params.payload.region.trim().toLowerCase()}:${params.payload.resource_slug.trim().toLowerCase()}`,
      tier: 'F0',
      f0_tier_verified: f0Verified,
      outbound_gate_status: f0Verified
        ? 'ready_when_consented'
        : 'blocked_unverified_f0_tier',
      shared_f0_opt_in: Boolean(params.payload.shared_f0_opt_in),
      guaranteed_pa: false,
      masked_key: '****',
      key_version: 1,
      aad_envelope_version: 'sw-byok-v2',
      status: 'active',
      quota: {
        modality_meter: 'speech_pa_audio',
        observed_seconds: 0,
        reserved_seconds: 0,
        unknown_reconcile_seconds: 0,
        provider_reported_seconds: null,
        reference_monthly_cap_seconds: 18_000,
        max_concurrent: 1,
      },
      created_at: nowIso,
      rotated_at: null,
      disconnected_at: null,
    };

    // Replace previous connection for same owner in fixture vault
    for (const [k, v] of this.byokConnections.entries()) {
      if (v.ownerUserId === auth.account.user.user_id) {
        this.byokConnections.delete(k);
      }
    }
    this.byokConnections.set(dto.connection_id, {
      ownerUserId: auth.account.user.user_id,
      dto,
    });
    this.flushSimulatedServerState();
    return { ok: true, status: 201, data: structuredClone(dto) };
  }

  async verifyByokConnection(params: {
    connectionId: string;
    payload: VerifyByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokVerifyV2Response>> {
    const auth = this.requireAuth<ByokVerifyV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.byokConnections.get(params.connectionId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'BYOK connection not found.');
    }
    if (found.dto.status === 'disconnected') {
      return buildErrorResult(
        409,
        'byok_disconnected',
        'Cannot verify a disconnected BYOK connection.',
      );
    }

    const ack =
      params.payload.f0_portal_verified_ack ?? found.dto.f0_tier_verified;
    found.dto = {
      ...found.dto,
      f0_tier_verified: Boolean(ack || params.payload.dry_run),
      outbound_gate_status: 'ready_when_consented',
    };
    this.flushSimulatedServerState();

    return {
      ok: true,
      status: 200,
      data: {
        connection_id: found.dto.connection_id,
        dry_run: params.payload.dry_run !== false,
        outbound_performed: false,
        f0_tier_verified: found.dto.f0_tier_verified,
        outbound_gate_status: found.dto.outbound_gate_status,
        portal_verification_hint:
          'Dry-run verified locally without external network traffic. Confirm F0 Free pricing tier inside Azure Portal before live Speech calls.',
      },
    };
  }

  async rotateByokConnection(params: {
    connectionId: string;
    payload: RotateByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>> {
    const auth = this.requireAuth<ByokConnectionV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.byokConnections.get(params.connectionId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'BYOK connection not found.');
    }
    if (!params.payload.api_key || params.payload.api_key.trim().length < 12) {
      return buildErrorResult(422, 'validation_error', 'Rotated key too short.');
    }
    found.dto = {
      ...found.dto,
      key_version: found.dto.key_version + 1,
      status: 'active',
      outbound_gate_status: found.dto.f0_tier_verified
        ? 'ready_when_consented'
        : 'blocked_unverified_f0_tier',
      rotated_at: new Date().toISOString(),
      disconnected_at: null,
    };
    return { ok: true, status: 200, data: structuredClone(found.dto) };
  }

  async disconnectByokConnection(params: {
    connectionId: string;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokDisconnectV2Response>> {
    const auth = this.requireAuth<ByokDisconnectV2Response>();
    if (!auth.ok) return auth.result;
    const found = this.byokConnections.get(params.connectionId);
    if (!found || found.ownerUserId !== auth.account.user.user_id) {
      return buildErrorResult(404, 'not_found', 'BYOK connection not found.');
    }
    const nowIso = new Date().toISOString();
    found.dto = {
      ...found.dto,
      status: 'disconnected',
      outbound_gate_status: 'disconnected',
      disconnected_at: nowIso,
    };
    this.flushSimulatedServerState();
    // Note (§12.2): Disconnecting BYOK never retroactively alters historical assessment provenance!
    return {
      ok: true,
      status: 200,
      data: {
        connection_id: found.dto.connection_id,
        status: 'disconnected',
        cancelled_pending_jobs: 0,
        disconnected_at: nowIso,
      },
    };
  }

  /* ------------------------------------------------------------------------
     Privacy Center (Metadata JSON Export & Account Erasure)
     ------------------------------------------------------------------------ */

  async exportPrivacyData(params: {
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CustomPracticePrivacyExportV2Response>> {
    const auth = this.requireAuth<CustomPracticePrivacyExportV2Response>();
    if (!auth.ok) return auth.result;
    const profile = params.profileOverride ?? this.activeProfile;
    const uid = auth.account.user.user_id;

    const subs = Array.from(this.submissions.values())
      .filter((s) => s.ownerUserId === uid)
      .map((s) => structuredClone(s.snapshot));
    const assListRes = await this.listAssessments({ profileOverride: profile });
    const assessments = assListRes.ok ? assListRes.data.items : [];
    const disputes: DisputeMetadataItem[] = [];
    for (const d of this.disputes.values()) {
      if (d.ownerUserId === uid) disputes.push(...structuredClone(d.items));
    }
    const byok = Array.from(this.byokConnections.values())
      .filter((c) => c.ownerUserId === uid)
      .map((c) => structuredClone(c.dto));
    const customQuestions = Array.from(this.customQuestions.values())
      .filter((q) => q.ownerUserId === uid)
      .map((q) => structuredClone(q.item));

    const payload: CustomPracticePrivacyExportV2Response = {
      export_receipt_id: createStrongUuid(),
      exported_at: new Date().toISOString(),
      user: { ...auth.account.user },
      preferences: { ...auth.account.preferences },
      submissions_count: subs.length,
      assessments_count: assessments.length,
      disputes_count: disputes.length,
      byok_connections_masked: byok,
      submissions: subs,
      assessments,
      disputes,
      ...(profile === SW_API_EXTENDED_PROFILE_VALUE
        ? {
            custom_questions_count: customQuestions.length,
            custom_questions: customQuestions,
          }
        : {}),
    };
    return { ok: true, status: 200, data: payload };
  }

  async deleteAccountPrivacy(params: {
    payload: PrivacyDeleteV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<PrivacyDeleteReceiptV2Response>> {
    const auth = this.requireAuth<PrivacyDeleteReceiptV2Response>();
    if (!auth.ok) return auth.result;
    if (params.payload.confirm_phrase !== 'DELETE MY ACCOUNT') {
      return buildErrorResult(
        422,
        'validation_error',
        'Exact phrase DELETE MY ACCOUNT is required.',
      );
    }
    if (
      auth.account.user.user_id !== DEMO_SANDBOX_ACTOR_ID &&
      params.payload.current_password !== auth.account.password
    ) {
      return buildErrorResult(
        401,
        'invalid_credentials',
        'Current password verification failed.',
      );
    }

    const uid = auth.account.user.user_id;
    let purged = 0;
    for (const [k, v] of this.visualAssets.entries()) {
      if (v.dto.owner_user_id === uid) {
        this.visualAssets.delete(k);
        purged += 1;
      }
    }
    for (const [k, v] of this.audioArtifacts.entries()) {
      if (v.dto.owner_user_id === uid) {
        this.audioArtifacts.delete(k);
        purged += 1;
      }
    }
    for (const [k, v] of this.customQuestions.entries()) {
      if (v.ownerUserId === uid) this.customQuestions.delete(k);
    }
    for (const [k, v] of this.submissions.entries()) {
      if (v.ownerUserId === uid) this.submissions.delete(k);
    }
    for (const [k, v] of this.assessments.entries()) {
      if (v.ownerUserId === uid) this.assessments.delete(k);
    }
    for (const [k, v] of this.composites.entries()) {
      if (v.ownerUserId === uid) this.composites.delete(k);
    }
    for (const [k, v] of this.byokConnections.entries()) {
      if (v.ownerUserId === uid) this.byokConnections.delete(k);
    }
    let cancelled = 0;
    for (const [k, v] of this.jobs.entries()) {
      if (v.ownerUserId === uid) {
        if (v.job.state === 'queued' || v.job.state === 'processing') {
          cancelled += 1;
        }
        this.jobs.delete(k);
      }
    }

    this.activeUserId = null;
    this.bumpAuthEpochAndAbortAll();
    this.flushSimulatedServerState();
    return {
      ok: true,
      status: 200,
      data: {
        erasure_receipt_id: createStrongUuid(),
        status: 'erased',
        purged_private_artifacts: purged,
        pending_storage_compensations: 0,
        cancelled_jobs: cancelled,
        session_revoked: true,
        completed_at: new Date().toISOString(),
      },
    };
  }
}
