/**
 * Dev/E2E-only stateful fixture engine implementing canonical OpenAPI 3.1.0 sw-api-v1.
 *
 * STRICT BOUNDARY:
 * - Blocked in production unless NEXT_PUBLIC_ENABLE_FIXTURE_E2E=1 is explicitly passed.
 * - Never anchors or inflates band estimates from learner's prior/target band signal.
 * - Uses exact 0-based Unicode code-point offsets (Array.from) on raw unmodified submission text.
 * - Never retains or echoes raw BYOK keys.
 * - Enforces anti-BOLA ownership (404 not_found across User A vs User B).
 */

import {
  CONTRACT_VERSION,
  type AssessmentResponse,
  type AuthSessionResponse,
  type CapabilitiesResponse,
  type CreateAssessmentRequest,
  type CreateAssessmentResponse,
  type CreateDisputeRequest,
  type CreateDisputeResponse,
  type CreateSubmissionRequest,
  type CreateSubmissionResponse,
  type CriterionCode,
  type CriterionEvaluation,
  type CsrfResponse,
  type EvidenceItem,
  type JobState,
  type JobStatusResponse,
  type LoginRequest,
  type LogoutResponse,
  sanitizeSubmissionWirePayload,
  validateCreateDisputeRequest,
} from '@/lib/contracts';
import {
  type AdminAccessProbeResult,
  type ApiResult,
  type SwApiV1Client,
} from '@/lib/api-client';
import {
  canonicalJsonStringify,
  countWritingWords,
} from '@/lib/draft-idempotency';

export type FixtureScenario =
  | 'standard'
  | 'quote_mismatch'
  | 'deferred_quota'
  | 'mock_experimental'
  | 'rate_limited_429'
  | 'dispute_unavailable'
  | 'speaking_no_azure'
  | 'backend_503'
  | 'unauthorized_401'
  | 'overall_null';

export const AZURE_SPEECH_REGION_ALLOWLIST = [
  'southeastasia',
  'eastasia',
  'eastus',
  'westus2',
  'westeurope',
  'northeurope',
  'australiaeast',
] as const;

export type AllowedAzureRegion = (typeof AZURE_SPEECH_REGION_ALLOWLIST)[number];

export interface UserByokRecord {
  configured: boolean;
  region: AllowedAzureRegion | null;
  maskedKey: string | null;
  updatedAtIso: string | null;
  lastTestStatus: 'untested' | 'ready' | 'quota_warning';
}

export interface QuotaLedgerSnapshot {
  shared: {
    used: number;
    reserved: number;
    available: number;
    verification: 'estimated' | 'verified';
    resetAt: string | null;
  };
  personalByok: {
    used: number;
    reserved: number;
    available: number | null;
    verification: 'estimated' | 'verified';
    resetAt: string | null;
  };
}

export interface FixtureUserAccount {
  user_id: string;
  email: string;
  password: string;
  invitation_code: string;
  display_name: string;
  locale: 'vi' | 'en';
  role: 'learner' | 'admin';
}

export const SYNTHETIC_FIXTURE_ACCOUNTS: readonly FixtureUserAccount[] = [
  {
    user_id: '01939b10-4a00-7000-8000-000000000001',
    email: 'learner.demo@example.invalid',
    password: 'InviteOnly-Demo-Pass-2026!',
    invitation_code: 'INV-SW-2026-DEMO',
    display_name: 'Learner A (Synthetic)',
    locale: 'vi',
    role: 'learner',
  },
  {
    user_id: '01939b10-4a00-7000-8000-000000000002',
    email: 'learner.b@example.invalid',
    password: 'InviteOnly-UserB-Pass-2026!',
    invitation_code: 'INV-SW-2026-USERB',
    display_name: 'Learner B (Synthetic)',
    locale: 'en',
    role: 'learner',
  },
  {
    user_id: '01939b10-4a00-7000-8000-000000000009',
    email: 'admin.demo@example.invalid',
    password: 'InviteOnly-Admin-Pass-2026!',
    invitation_code: 'INV-SW-2026-ADMIN',
    display_name: 'Lab Maintainer (Synthetic Admin)',
    locale: 'vi',
    role: 'admin',
  },
] as const;

interface StoredSubmission {
  submissionId: string;
  userId: string;
  req: CreateSubmissionRequest;
  payloadSignature: string;
  createdAtMs: number;
}

interface StoredJob {
  jobId: string;
  assessmentId: string;
  submissionId: string;
  userId: string;
  state: JobState;
  reasonCode: string | null;
  retryAfterSeconds: number | null;
  pollCount: number;
}

interface StoredDispute {
  disputeId: string;
  assessmentId: string;
  userId: string;
  req: CreateDisputeRequest;
  status: 'new';
  classification:
    | 'unverified_dispute'
    | 'same_submission_delta'
    | 'observable_defect_triage';
}

function makeDeterministicUuid(prefixHex: string, seq: number): string {
  const tail = seq.toString(16).padStart(12, '0');
  return `01939b19-${prefixHex}-7000-8000-${tail}`;
}

function extractAuthenticCodePointSpans(
  answer: string,
  criteriaCodes: readonly CriterionCode[],
  injectMismatchOnCriterion?: CriterionCode,
): EvidenceItem[] {
  const cps = Array.from(answer);
  const totalLen = cps.length;
  if (totalLen === 0) return [];

  const chunks: {
    start: number;
    end: number;
    quote: string;
    hasRichUnicode: boolean;
  }[] = [];
  let cursor = 0;
  while (cursor < totalLen) {
    while (cursor < totalLen && /\s/u.test(cps[cursor])) {
      cursor++;
    }
    if (cursor >= totalLen) break;
    const start = cursor;
    while (cursor < totalLen && cps[cursor] !== '\r' && cps[cursor] !== '\n') {
      const ch = cps[cursor];
      cursor++;
      if ((ch === '.' || ch === '!' || ch === '?') && cursor - start >= 12) {
        break;
      }
    }
    let end = cursor;
    while (end > start && /\s/u.test(cps[end - 1])) {
      end--;
    }
    if (end > start) {
      const sliceCps = cps.slice(start, end);
      const quote = sliceCps.join('');
      const hasRichUnicode = sliceCps.some(
        (cp) => cp.length > 1 || /\p{M}/u.test(cp) || cp.charCodeAt(0) > 127,
      );
      chunks.push({ start, end, quote, hasRichUnicode });
    }
  }

  if (chunks.length === 0) return [];

  // Prefer spans after or containing astral characters, combining marks, and CRLF line breaks
  const orderedChunks = [
    ...chunks.slice().reverse().filter((c) => c.hasRichUnicode),
    ...chunks.slice().reverse().filter((c) => !c.hasRichUnicode),
  ];

  const items: EvidenceItem[] = [];
  for (let i = 0; i < criteriaCodes.length; i++) {
    const code = criteriaCodes[i];
    const chosen = orderedChunks[i % orderedChunks.length];
    if (injectMismatchOnCriterion && code === injectMismatchOnCriterion) {
      items.push({
        id: `ev-${code.toLowerCase()}-mismatch`,
        kind: 'text',
        criterion: code,
        quote: 'This fabricated clause never appeared in the learner submission.',
        start: chosen.start,
        end: chosen.end,
        comment: 'Synthetic quote-mismatch test vector.',
      });
    } else {
      items.push({
        id: `ev-${code.toLowerCase()}-${i + 1}`,
        kind: 'text',
        criterion: code,
        quote: chosen.quote,
        start: chosen.start,
        end: chosen.end,
        comment: `Verified 0-based code-point span [${chosen.start}, ${chosen.end}).`,
      });
    }
  }
  return items;
}

const FIXTURE_SESSION_KEY = 'ielts_ai_lab:dev_fixture_account';
const FIXTURE_SCENARIO_KEY = 'ielts_ai_lab:dev_fixture_scenario';
const FIXTURE_CONN_MASK_PREFIX = 'ielts_ai_lab:dev_fixture_conn_mask:';

export class StatefulFixtureEngine {
  private scenario: FixtureScenario = 'standard';
  private seq = 1000;
  private extraAccounts: FixtureUserAccount[] = [];
  private activeUser: FixtureUserAccount | null = SYNTHETIC_FIXTURE_ACCOUNTS[0];
  private csrfToken = 'csrf_fixture_9f8e7d6c5b4a39281726354453627180';
  private authEpoch = 0;
  private backingStore: {
    getItem(k: string): string | null;
    setItem(k: string, v: string): void;
    removeItem(k: string): void;
  } | null = null;

  private submissions = new Map<string, StoredSubmission>();
  private subIdemp = new Map<string, { submissionId: string; payloadSignature: string }>();
  private assIdemp = new Map<
    string,
    { assessmentId: string; jobId: string; submissionId: string }
  >();
  private jobs = new Map<string, StoredJob>();
  private assessments = new Map<string, AssessmentResponse>();
  private disputes = new Map<string, StoredDispute>();
  private disputeIdemp = new Map<
    string,
    { stored: StoredDispute; payloadSignature: string }
  >();
  private byokByUser = new Map<string, UserByokRecord>();
  private quotaByUser = new Map<string, QuotaLedgerSnapshot>();

  constructor(backingStore?: {
    getItem(k: string): string | null;
    setItem(k: string, v: string): void;
    removeItem(k: string): void;
  }) {
    this.backingStore = backingStore ?? null;
    if (this.backingStore) {
      const savedEmail = this.backingStore.getItem(FIXTURE_SESSION_KEY);
      if (savedEmail === '__logged_out__') {
        this.activeUser = null;
      } else if (savedEmail) {
        const match = this.getAllAccounts().find(
          (u) => u.email.toLowerCase() === savedEmail.toLowerCase(),
        );
        if (match) this.activeUser = match;
      }
      const savedScenario = this.backingStore.getItem(
        FIXTURE_SCENARIO_KEY,
      ) as FixtureScenario | null;
      if (savedScenario) {
        this.scenario = savedScenario;
      }
    }
  }

  private persistSessionEmail(email: string | null): void {
    if (!this.backingStore) return;
    this.backingStore.setItem(FIXTURE_SESSION_KEY, email ?? '__logged_out__');
  }

  setScenario(next: FixtureScenario): void {
    this.scenario = next;
    this.backingStore?.setItem(FIXTURE_SCENARIO_KEY, next);
  }

  getScenario(): FixtureScenario {
    return this.scenario;
  }

  private getAllAccounts(): FixtureUserAccount[] {
    return [...SYNTHETIC_FIXTURE_ACCOUNTS, ...this.extraAccounts];
  }

  registerEphemeralTestAccount(account: FixtureUserAccount): void {
    this.extraAccounts = [
      ...this.extraAccounts.filter(
        (a) =>
          a.user_id !== account.user_id &&
          a.email.toLowerCase() !== account.email.toLowerCase(),
      ),
      account,
    ];
  }

  getActiveRole(): 'learner' | 'admin' | null {
    return this.activeUser?.role ?? null;
  }

  setActiveUserByEmail(email: string | null): FixtureUserAccount | null {
    if (!email) {
      this.activeUser = null;
      return null;
    }
    const found =
      this.getAllAccounts().find(
        (u) => u.email.toLowerCase() === email.trim().toLowerCase(),
      ) ?? null;
    this.activeUser = found;
    return found;
  }

  getQuota(userId: string): QuotaLedgerSnapshot {
    let q = this.quotaByUser.get(userId);
    if (!q) {
      q = {
        shared: {
          used: 2,
          reserved: 0,
          available: this.scenario === 'deferred_quota' ? 0 : 8,
          verification: 'estimated',
          resetAt: null,
        },
        personalByok: {
          used: 0,
          reserved: 0,
          available: null,
          verification: 'estimated',
          resetAt: null,
        },
      };
      this.quotaByUser.set(userId, q);
    }
    if (this.scenario === 'deferred_quota') {
      return {
        ...q,
        shared: { ...q.shared, available: 0 },
      };
    }
    return q;
  }

  getByokStatus(userId: string): UserByokRecord {
    const mem = this.byokByUser.get(userId);
    if (mem) return mem;
    const raw = this.backingStore?.getItem(`${FIXTURE_CONN_MASK_PREFIX}${userId}`);
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as UserByokRecord;
        this.byokByUser.set(userId, parsed);
        return parsed;
      } catch {
        // ignore
      }
    }
    return {
      configured: false,
      region: null,
      maskedKey: null,
      updatedAtIso: null,
      lastTestStatus: 'untested',
    };
  }

  configureUserByok(
    userId: string,
    rawKey: string,
    region: string,
  ): { ok: true; record: UserByokRecord } | { ok: false; error: string } {
    if (!AZURE_SPEECH_REGION_ALLOWLIST.includes(region as AllowedAzureRegion)) {
      return {
        ok: false,
        error: 'Selected Azure Speech region is outside the allowed region list.',
      };
    }
    const trimmed = rawKey.trim();
    if (trimmed.length < 16) {
      return {
        ok: false,
        error: 'Azure Speech key must contain at least 16 characters.',
      };
    }
    const tail = trimmed.slice(-4);
    const record: UserByokRecord = {
      configured: true,
      region: region as AllowedAzureRegion,
      maskedKey: `****-****-****-${tail}`,
      updatedAtIso: new Date().toISOString(),
      lastTestStatus: 'untested',
    };
    this.byokByUser.set(userId, record);
    this.backingStore?.setItem(
      `${FIXTURE_CONN_MASK_PREFIX}${userId}`,
      JSON.stringify(record),
    );
    return { ok: true, record };
  }

  testUserByokConnection(userId: string): UserByokRecord | null {
    const rec = this.getByokStatus(userId);
    if (!rec || !rec.configured) return null;
    const q = this.getQuota(userId);
    q.personalByok.used += 1;
    const updated: UserByokRecord = {
      ...rec,
      lastTestStatus: 'ready',
      updatedAtIso: new Date().toISOString(),
    };
    this.byokByUser.set(userId, updated);
    this.backingStore?.setItem(
      `${FIXTURE_CONN_MASK_PREFIX}${userId}`,
      JSON.stringify(updated),
    );
    return updated;
  }

  disconnectUserByok(userId: string): UserByokRecord {
    const cleared: UserByokRecord = {
      configured: false,
      region: null,
      maskedKey: null,
      updatedAtIso: null,
      lastTestStatus: 'untested',
    };
    this.byokByUser.set(userId, cleared);
    this.backingStore?.removeItem(`${FIXTURE_CONN_MASK_PREFIX}${userId}`);
    return cleared;
  }

  retryDeferredJob(jobId: string): ApiResult<JobStatusResponse> {
    if (!this.activeUser) {
      return {
        ok: false,
        error: {
          category: 'unauthorized',
          httpStatus: 401,
          code: 'unauthenticated',
          message: 'Sign in required to retry job.',
          retryable: false,
          requestId: `req_${++this.seq}`,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }
    const job = this.jobs.get(jobId);
    if (!job || job.userId !== this.activeUser.user_id) {
      return {
        ok: false,
        error: {
          category: 'not_found',
          httpStatus: 404,
          code: 'not_found',
          message: 'Job not found for current user.',
          retryable: false,
          requestId: `req_${++this.seq}`,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }
    if (this.scenario === 'deferred_quota') {
      return {
        ok: true,
        status: 200,
        data: {
          job_id: job.jobId,
          assessment_id: job.assessmentId,
          state: 'deferred',
          reason_code: 'provider_rate_limited',
          retry_after_seconds: 30,
        },
      };
    }
    job.state = 'succeeded';
    job.reasonCode = null;
    job.retryAfterSeconds = null;
    const sub = this.submissions.get(job.submissionId);
    if (sub && !this.assessments.has(job.assessmentId)) {
      this.assessments.set(
        job.assessmentId,
        this.synthesizeAssessment(job.assessmentId, sub),
      );
    }
    return {
      ok: true,
      status: 200,
      data: {
        job_id: job.jobId,
        assessment_id: job.assessmentId,
        state: job.state,
        reason_code: null,
      },
    };
  }

  createClient(): SwApiV1Client {
    const checkGlobalFault = <T>(requireAuth: boolean): ApiResult<T> | null => {
      if (this.scenario === 'backend_503') {
        return {
          ok: false,
          error: {
            category: 'provider_unavailable',
            httpStatus: 503,
            code: 'service_unavailable',
            message: 'Assessment worker queue is temporarily unavailable (fixture 503).',
            retryable: true,
            requestId: `req_503_${++this.seq}`,
            retryAfterSeconds: null,
            details: [],
          },
        };
      }
      if (this.scenario === 'rate_limited_429') {
        return {
          ok: false,
          error: {
            category: 'rate_limited',
            httpStatus: 429,
            code: 'rate_limited',
            message: 'Shared rate limit reached. Retry after cooldown with identical Idempotency-Key.',
            retryable: true,
            requestId: `req_429_${++this.seq}`,
            retryAfterSeconds: 30,
            details: [],
          },
        };
      }
      if (requireAuth && (this.scenario === 'unauthorized_401' || !this.activeUser)) {
        return {
          ok: false,
          error: {
            category: 'unauthorized',
            httpStatus: 401,
            code: 'unauthenticated',
            message: 'Invitation session missing or expired. Local draft remains preserved.',
            retryable: false,
            requestId: `req_401_${++this.seq}`,
            retryAfterSeconds: null,
            details: [],
          },
        };
      }
      return null;
    };

    return {
      mode: 'fixture',
      baseUrl: 'fixture://sw-api-v1',
      getAuthEpoch: () => this.authEpoch,
      advanceAuthEpoch: (nextCsrfToken = null) => {
        this.authEpoch += 1;
        this.csrfToken = nextCsrfToken ?? `csrf_fixture_reset_${++this.seq}`;
        return this.authEpoch;
      },
      clearCsrfToken: () => {
        this.csrfToken = `csrf_fixture_reset_${++this.seq}`;
      },

      getCsrfToken: async (): Promise<ApiResult<CsrfResponse>> => {
        const fault = checkGlobalFault<CsrfResponse>(false);
        if (fault) return fault;
        return {
          ok: true,
          status: 200,
          data: { csrf_token: this.csrfToken },
        };
      },

      getCurrentSession: async (): Promise<ApiResult<AuthSessionResponse>> => {
        const fault = checkGlobalFault<AuthSessionResponse>(true);
        if (fault) return fault;
        const u = this.activeUser!;
        return {
          ok: true,
          status: 200,
          data: {
            user: {
              user_id: u.user_id,
              email: u.email,
              display_name: u.display_name,
              locale: u.locale,
            },
            csrf_token: this.csrfToken,
            expires_at: '2026-12-31T23:59:59Z',
          },
        };
      },

      login: async (req: LoginRequest): Promise<ApiResult<AuthSessionResponse>> => {
        const fault = checkGlobalFault<AuthSessionResponse>(false);
        if (fault) return fault;

        const matched = this.getAllAccounts().find(
          (acc) =>
            acc.email.toLowerCase() === req.email.trim().toLowerCase() &&
            acc.password === req.password &&
            (!req.invitation_code || acc.invitation_code === req.invitation_code.trim()),
        );
        if (!matched) {
          return {
            ok: false,
            error: {
              category: 'unauthorized',
              httpStatus: 401,
              code: 'invalid_credentials',
              message: 'Email, password, or invitation code did not match a synthetic fixture account.',
              retryable: false,
              requestId: `req_login_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }
        this.activeUser = matched;
        this.persistSessionEmail(matched.email);
        if (this.scenario === 'unauthorized_401') {
          this.setScenario('standard');
        }
        this.authEpoch += 1;
        this.csrfToken = `csrf_fixture_${matched.user_id.slice(-8)}_${++this.seq}`;
        return {
          ok: true,
          status: 200,
          data: {
            user: {
              user_id: matched.user_id,
              email: matched.email,
              display_name: matched.display_name,
              locale: matched.locale,
            },
            csrf_token: this.csrfToken,
            expires_at: '2026-12-31T23:59:59Z',
          },
        };
      },

      logout: async (): Promise<ApiResult<LogoutResponse>> => {
        this.authEpoch += 1;
        this.activeUser = null;
        this.persistSessionEmail(null);
        return {
          ok: true,
          status: 200,
          data: { status: 'logged_out' },
        };
      },

      getCapabilities: async (): Promise<ApiResult<CapabilitiesResponse>> => {
        if (this.scenario === 'backend_503') {
          return checkGlobalFault<CapabilitiesResponse>(false)!;
        }
        const userId = this.activeUser?.user_id ?? 'anonymous';
        const byok = this.getByokStatus(userId);
        const azureReady = byok.configured && this.scenario !== 'speaking_no_azure';
        const quotaZero = this.scenario === 'deferred_quota';

        return {
          ok: true,
          status: 200,
          data: {
            contract_version: CONTRACT_VERSION,
            features: [
              {
                id: 'auth.invitation_session',
                skill: 'platform',
                task: null,
                status: 'ready',
                reason: 'Dev fixture invitation session active.',
                modes: [],
              },
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status:
                  this.scenario === 'mock_experimental' ? 'experimental' : 'ready',
                reason:
                  this.scenario === 'mock_experimental'
                    ? 'Rubric calibration in progress; daily and advanced practice allowed, mock blocked.'
                    : quotaZero
                      ? 'Protocol ready; zero shared quota will save Mock runs in deferred state without model downgrade.'
                      : 'Deterministic synthetic rubric fixture active for Writing Task 2.',
                modes:
                  this.scenario === 'mock_experimental'
                    ? ['daily', 'advanced']
                    : ['daily', 'advanced', 'mock'],
              },
              {
                id: 'writing.task1.scoring',
                skill: 'writing',
                task: 'task1',
                status:
                  this.scenario === 'mock_experimental' ? 'experimental' : 'ready',
                reason:
                  this.scenario === 'mock_experimental'
                    ? 'Task 1 rubric calibration in progress; mock blocked.'
                    : 'Synthetic Task 1 TA/CC/LR/GRA fixture active with visual chart preflight.',
                modes:
                  this.scenario === 'mock_experimental'
                    ? ['daily', 'advanced']
                    : ['daily', 'advanced', 'mock'],
              },
              {
                id: 'speaking.assessment',
                skill: 'speaking',
                task: 'speaking_full',
                status: azureReady ? 'ready' : 'experimental',
                reason: azureReady
                  ? 'Personal Azure Speech BYOK connected in dev fixture.'
                  : 'Audio capture and transcript practice active; acoustic Pronunciation (P) requires personal Azure Speech BYOK and is never inferred from text.',
                modes: azureReady ? ['daily', 'mock'] : ['daily'],
              },
              {
                id: 'disputes.intake',
                skill: 'platform',
                task: null,
                status:
                  this.scenario === 'dispute_unavailable' ? 'unavailable' : 'ready',
                reason:
                  this.scenario === 'dispute_unavailable'
                    ? 'Dispute intake simulated as unavailable in current fixture scenario.'
                    : 'Structured dispute intake active (records receipt without altering band).',
                modes: [],
              },
            ],
            providers: [
              {
                provider_id: 'deterministic-synthetic-stub',
                modality: 'text',
                status: 'ready',
                reason: 'Offline deterministic dev fixture engine (not an official examiner).',
                requires_cloud_consent: false,
                supports_byok: false,
              },
              {
                provider_id: 'gemini',
                modality: 'audio_asr',
                status: 'experimental',
                reason: 'Optional cloud transcript/content practice; does not provide acoustic Pronunciation band.',
                requires_cloud_consent: true,
                supports_byok: true,
              },
              {
                provider_id: 'azure-speech',
                modality: 'pronunciation',
                status: azureReady ? 'ready' : 'unavailable',
                reason: azureReady
                  ? `Connected via personal BYOK (${byok.region}, ${byok.maskedKey}).`
                  : 'No Azure Speech BYOK key connected for this user.',
                requires_cloud_consent: true,
                supports_byok: true,
              },
            ],
          },
        };
      },

      createSubmission: async (
        req: CreateSubmissionRequest,
        idempotencyKey: string,
      ): Promise<ApiResult<CreateSubmissionResponse>> => {
        const fault = checkGlobalFault<CreateSubmissionResponse>(true);
        if (fault) return fault;

        const userId = this.activeUser!.user_id;
        const requiresCloud =
          req.provider_id && req.provider_id !== 'deterministic-synthetic-stub';
        if (requiresCloud && !req.consent.cloud_text) {
          return {
            ok: false,
            error: {
              category: 'forbidden',
              httpStatus: 403,
              code: 'consent_required',
              message: 'Explicit cloud consent is required for external provider submission.',
              retryable: false,
              requestId: `req_403_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        const payloadSignature = canonicalJsonStringify({
          userId,
          wire: sanitizeSubmissionWirePayload(req),
        });
        const scopedKey = `${userId}:${idempotencyKey}`;
        const existing = this.subIdemp.get(scopedKey);
        if (existing) {
          if (existing.payloadSignature !== payloadSignature) {
            return {
              ok: false,
              error: {
                category: 'conflict',
                httpStatus: 409,
                code: 'idempotency_conflict',
                message: 'Idempotency-Key reused with modified submission payload.',
                retryable: false,
                requestId: `req_409_${++this.seq}`,
                retryAfterSeconds: null,
                details: [],
              },
            };
          }
          return {
            ok: true,
            status: 201,
            data: { submission_id: existing.submissionId },
          };
        }

        const submissionId = makeDeterministicUuid('1111', ++this.seq);
        this.submissions.set(submissionId, {
          submissionId,
          userId,
          req,
          payloadSignature,
          createdAtMs: Date.now(),
        });
        this.subIdemp.set(scopedKey, { submissionId, payloadSignature });

        return {
          ok: true,
          status: 201,
          data: { submission_id: submissionId },
        };
      },

      createAssessment: async (
        req: CreateAssessmentRequest,
        idempotencyKey: string,
      ): Promise<ApiResult<CreateAssessmentResponse>> => {
        const fault = checkGlobalFault<CreateAssessmentResponse>(true);
        if (fault) return fault;

        const userId = this.activeUser!.user_id;
        const sub = this.submissions.get(req.submission_id);
        if (!sub || sub.userId !== userId) {
          return {
            ok: false,
            error: {
              category: 'not_found',
              httpStatus: 404,
              code: 'not_found',
              message: 'Submission not found for authenticated user.',
              retryable: false,
              requestId: `req_404_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        const scopedKey = `${userId}:${idempotencyKey}`;
        const existing = this.assIdemp.get(scopedKey);
        if (existing) {
          if (existing.submissionId !== req.submission_id) {
            return {
              ok: false,
              error: {
                category: 'conflict',
                httpStatus: 409,
                code: 'idempotency_conflict',
                message: 'Idempotency-Key reused with a different submission_id.',
                retryable: false,
                requestId: `req_409_${++this.seq}`,
                retryAfterSeconds: null,
                details: [],
              },
            };
          }
          return {
            ok: true,
            status: 202,
            data: {
              assessment_id: existing.assessmentId,
              job_id: existing.jobId,
            },
          };
        }

        const assessmentId = makeDeterministicUuid('2222', ++this.seq);
        const jobId = makeDeterministicUuid('3333', ++this.seq);
        const shouldDefer =
          this.scenario === 'deferred_quota' ||
          (sub.req.mode === 'mock' && this.getQuota(userId).shared.available <= 0);

        const job: StoredJob = {
          jobId,
          assessmentId,
          submissionId: sub.submissionId,
          userId,
          state: shouldDefer ? 'deferred' : 'queued',
          reasonCode: shouldDefer ? 'provider_rate_limited' : null,
          retryAfterSeconds: shouldDefer ? 30 : null,
          pollCount: 0,
        };
        this.jobs.set(jobId, job);
        this.assIdemp.set(scopedKey, {
          assessmentId,
          jobId,
          submissionId: sub.submissionId,
        });

        if (!shouldDefer) {
          const q = this.getQuota(userId);
          q.shared.used += 1;
          q.shared.available = Math.max(0, q.shared.available - 1);
        }

        return {
          ok: true,
          status: 202,
          data: { assessment_id: assessmentId, job_id: jobId },
        };
      },

      getJobStatus: async (jobId: string): Promise<ApiResult<JobStatusResponse>> => {
        const fault = checkGlobalFault<JobStatusResponse>(true);
        if (fault) return fault;

        const userId = this.activeUser!.user_id;
        const job = this.jobs.get(jobId);
        if (!job || job.userId !== userId) {
          return {
            ok: false,
            error: {
              category: 'not_found',
              httpStatus: 404,
              code: 'not_found',
              message: 'Job not found for authenticated user.',
              retryable: false,
              requestId: `req_404_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        if (job.state === 'queued') {
          job.pollCount += 1;
          job.state = 'processing';
        } else if (job.state === 'processing') {
          job.pollCount += 1;
          job.state = 'succeeded';
          const sub = this.submissions.get(job.submissionId)!;
          if (!this.assessments.has(job.assessmentId)) {
            this.assessments.set(
              job.assessmentId,
              this.synthesizeAssessment(job.assessmentId, sub),
            );
          }
        }

        return {
          ok: true,
          status: 200,
          data: {
            job_id: job.jobId,
            assessment_id: job.assessmentId,
            state: job.state,
            reason_code: job.reasonCode,
            ...(job.retryAfterSeconds ? { retry_after_seconds: job.retryAfterSeconds } : {}),
          },
        };
      },

      getAssessmentResult: async (
        assessmentId: string,
      ): Promise<ApiResult<AssessmentResponse>> => {
        const fault = checkGlobalFault<AssessmentResponse>(true);
        if (fault) return fault;

        const userId = this.activeUser!.user_id;
        const job = Array.from(this.jobs.values()).find(
          (j) => j.assessmentId === assessmentId && j.userId === userId,
        );
        if (!job) {
          return {
            ok: false,
            error: {
              category: 'not_found',
              httpStatus: 404,
              code: 'not_found',
              message: 'Assessment not found for authenticated user.',
              retryable: false,
              requestId: `req_404_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        if (job.state !== 'succeeded') {
          return {
            ok: false,
            error: {
              category: 'result_not_ready',
              httpStatus: 409,
              code: 'result_not_ready',
              message: `Assessment result is not ready while job state is '${job.state}'.`,
              retryable: true,
              requestId: `req_409_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        return {
          ok: true,
          status: 200,
          data: structuredClone(this.assessments.get(assessmentId)!),
        };
      },

      createDispute: async (
        assessmentId: string,
        req: CreateDisputeRequest,
        idempotencyKey: string,
      ): Promise<ApiResult<CreateDisputeResponse>> => {
        const fault = checkGlobalFault<CreateDisputeResponse>(true);
        if (fault) return fault;

        if (this.scenario === 'dispute_unavailable') {
          return {
            ok: false,
            error: {
              category: 'capability_blocked',
              httpStatus: 503,
              code: 'capability_unavailable',
              message: 'Dispute intake is currently marked unavailable in capabilities.',
              retryable: false,
              requestId: `req_503_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        const userId = this.activeUser!.user_id;
        const job = Array.from(this.jobs.values()).find(
          (j) => j.assessmentId === assessmentId && j.userId === userId,
        );
        if (!job || !this.assessments.has(assessmentId)) {
          return {
            ok: false,
            error: {
              category: 'not_found',
              httpStatus: 404,
              code: 'not_found',
              message: 'Assessment not found for authenticated user.',
              retryable: false,
              requestId: `req_404_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        const validatedReq = validateCreateDisputeRequest(req);
        const cleanReq = validatedReq.ok ? validatedReq.data : req;
        const disputePayloadSignature = canonicalJsonStringify({
          userId,
          assessment_id: assessmentId,
          wire: cleanReq,
        });

        const idempLookupKey = `${userId}:${assessmentId}:${idempotencyKey}`;
        const replay = this.disputeIdemp.get(idempLookupKey);
        if (replay) {
          if (replay.payloadSignature !== disputePayloadSignature) {
            return {
              ok: false,
              error: {
                category: 'conflict',
                httpStatus: 409,
                code: 'idempotency_conflict',
                message:
                  'Idempotency-Key reused with modified dispute request payload.',
                retryable: false,
                requestId: `req_409_${++this.seq}`,
                retryAfterSeconds: null,
                details: [],
              },
            };
          }
          return {
            ok: true,
            status: 201,
            data: {
              dispute_id: replay.stored.disputeId,
              status: replay.stored.status,
              classification: replay.stored.classification,
            },
          };
        }

        const duplicate = Array.from(this.disputes.values()).find(
          (d) =>
            d.userId === userId &&
            d.assessmentId === assessmentId &&
            d.req.criterion === req.criterion &&
            d.req.reference_kind === req.reference_kind &&
            d.req.reason.trim().toLowerCase() === req.reason.trim().toLowerCase(),
        );
        if (duplicate) {
          return {
            ok: false,
            error: {
              category: 'conflict',
              httpStatus: 409,
              code: 'duplicate_dispute',
              message: `Duplicate dispute: receipt ${duplicate.disputeId} already exists for this criterion and reason.`,
              retryable: false,
              requestId: `req_409_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }

        const classification =
          req.reference_kind === 'self_report'
            ? 'unverified_dispute'
            : req.reference_kind === 'human_same_submission'
              ? 'same_submission_delta'
              : 'observable_defect_triage';

        const disputeId = makeDeterministicUuid('4444', ++this.seq);
        const stored: StoredDispute = {
          disputeId,
          assessmentId,
          userId,
          req,
          status: 'new',
          classification,
        };
        this.disputes.set(disputeId, stored);
        this.disputeIdemp.set(idempLookupKey, {
          stored,
          payloadSignature: disputePayloadSignature,
        });

        return {
          ok: true,
          status: 201,
          data: {
            dispute_id: disputeId,
            status: 'new',
            classification,
          },
        };
      },

      probeAdminAccess: async (): Promise<AdminAccessProbeResult> => {
        const fault = checkGlobalFault<unknown>(true);
        if (fault && !fault.ok) {
          if (fault.error.category === 'unauthorized') {
            return { status: 'unauthenticated', error: fault.error };
          }
          return { status: 'unverified_gate', error: fault.error };
        }
        if (this.activeUser!.role !== 'admin') {
          return {
            status: 'forbidden',
            error: {
              category: 'forbidden',
              httpStatus: 403,
              code: 'forbidden',
              message: 'Administrator role is required for this endpoint.',
              retryable: false,
              requestId: `req_admin_403_${++this.seq}`,
              retryAfterSeconds: null,
              details: [],
            },
          };
        }
        return { status: 'authorized' };
      },
    };
  }

  /**
   * Local dev-fixture Speaking preview helper (honest partial assessment when Azure Pronunciation is absent).
   */
  synthesizeSpeakingPracticeResult(params: {
    userId: string;
    transcript: string;
    hasVerifiedAudioBlob: boolean;
    durationMs: number;
    mode?: 'daily' | 'mock';
  }): AssessmentResponse {
    const byok = this.getByokStatus(params.userId);
    const hasPron =
      params.hasVerifiedAudioBlob &&
      byok.configured &&
      this.scenario !== 'speaking_no_azure';
    const words = countWritingWords(params.transcript);

    const evidence = extractAuthenticCodePointSpans(
      params.transcript,
      ['FC', 'LR', 'GRA'],
      this.scenario === 'quote_mismatch' ? 'LR' : undefined,
    );
    if (params.hasVerifiedAudioBlob && params.durationMs >= 1000) {
      evidence.push({
        id: 'ev-audio-fc-1',
        kind: 'audio',
        criterion: 'FC',
        start_ms: 250,
        end_ms: Math.min(params.durationMs, 4500),
        transcript_quote: params.transcript.slice(0, 80) || null,
      });
    }

    const assessmentId = makeDeterministicUuid('2229', ++this.seq);
    const submissionId = makeDeterministicUuid('1119', ++this.seq);
    const jobId = makeDeterministicUuid('3339', ++this.seq);

    const result: AssessmentResponse = {
      assessment_id: assessmentId,
      submission_id: submissionId,
      quality: hasPron ? 'provisional' : 'incomplete',
      overall_estimate: hasPron ? (words >= 80 ? 6.5 : 6.0) : null,
      criteria: [
        {
          code: 'FC',
          band: words >= 60 ? 6.5 : 6.0,
          rationale:
            'Maintains topical relevance across spoken turns with occasional repetition.',
          rationale_vi:
            'Duy trì mạch trả lời bám sát chủ đề, đôi chỗ còn lặp cụm từ chuyển ý.',
        },
        {
          code: 'LR',
          band: words >= 80 ? 6.5 : 6.0,
          rationale:
            'Uses adequate topic vocabulary; collocation variety can be broadened.',
          rationale_vi:
            'Từ vựng đủ diễn đạt ý chính; có thể mở rộng thêm các cụm từ tự nhiên.',
        },
        {
          code: 'GRA',
          band: 6.0,
          rationale:
            'Combines simple and subordinate clauses with noticeable tense/agreement slips.',
          rationale_vi:
            'Kết hợp câu đơn và câu phụ thuộc nhưng còn một số lỗi chia thì/số ít nhiều.',
        },
        {
          code: 'P',
          band: hasPron ? 6.5 : null,
          rationale: hasPron
            ? 'Segmental intelligibility and phrase stress evaluated via personal Azure Speech audio.'
            : 'Acoustic Pronunciation (P) is withheld (null, never 0) because verified pronunciation audio scoring is not active. Pronunciation is never inferred from text transcripts.',
          rationale_vi: hasPron
            ? 'Độ rõ âm và trọng âm cụm từ được đánh giá qua tệp ghi âm và Azure Speech cá nhân.'
            : 'Tiêu chí Phát âm (P) để trống (null, không gán 0) vì chưa có luồng chấm âm thanh xác thực. Hệ thống tuyệt đối không suy đoán phát âm từ văn bản.',
        },
      ],
      evidence,
      limitations: [
        {
          code: 'single_speaking_practice_scope',
          message:
            'Synthetic dev-fixture feedback for practice verification only, never an official IELTS Speaking band or 4-skill score.',
          message_vi:
            'Nhận xét giả lập phục vụ kiểm thử luồng luyện tập, không phải điểm IELTS chính thức hay điểm 4 kỹ năng.',
        },
        ...(hasPron
          ? []
          : [
              {
                code: 'pronunciation_unassessed_without_audio_provider',
                message:
                  'Overall Speaking estimate is null because Pronunciation (P) cannot be inferred without acoustic speech analysis.',
                message_vi:
                  'Ước lượng tổng thể để null vì không thể chấm Phát âm (P) khi thiếu phân tích âm thanh.',
              },
            ]),
      ],
      versions: {
        rubric: 'ielts-speaking-v1',
        protocol: params.mode
          ? `sw-speaking-${params.mode}-v1`
          : 'sw-speaking-practice-v1',
        model: 'deterministic-synthetic-stub-v1',
        calibration: null,
      },
    };

    this.jobs.set(jobId, {
      jobId,
      assessmentId,
      submissionId,
      userId: params.userId,
      state: 'succeeded',
      reasonCode: null,
      retryAfterSeconds: null,
      pollCount: 1,
    });
    this.assessments.set(assessmentId, structuredClone(result));
    return result;
  }

  private synthesizeAssessment(
    assessmentId: string,
    sub: StoredSubmission,
  ): AssessmentResponse {
    const { req } = sub;
    const words = countWritingWords(req.answer);
    const firstCode: CriterionCode = req.task === 'task1' ? 'TA' : 'TR';
    const minWords = req.task === 'task1' ? 150 : 250;
    const isUnderdeveloped = words < minWords;
    const triggerMismatch =
      this.scenario === 'quote_mismatch' ||
      req.answer.includes('[TRIGGER_QUOTE_MISMATCH]') ||
      req.prompt.includes('[TRIGGER_QUOTE_MISMATCH]');
    const forceOverallNull =
      this.scenario === 'overall_null' ||
      req.answer.includes('[TRIGGER_OVERALL_NULL]');

    const firstBand = forceOverallNull ? null : isUnderdeveloped ? 6.0 : 6.5;
    const ccBand = forceOverallNull ? null : isUnderdeveloped ? 6.0 : 6.5;
    const lrBand = forceOverallNull ? null : 6.5;
    const graBand = forceOverallNull ? null : 6.0;

    const criteria: CriterionEvaluation[] = [
      {
        code: firstCode,
        band: firstBand,
        rationale: forceOverallNull
          ? 'Withheld pending human review; unassessed band is null (never 0).'
          : isUnderdeveloped
            ? `Response length (${words} words) leaves main claims partially developed below the recommended ${minWords}-word task threshold; prior learner band signals are ignored during blind scoring.`
            : 'Addresses all parts of the prompt with relevant main arguments and supporting points.',
        rationale_vi: forceOverallNull
          ? 'Tạm giữ chờ người chấm kiểm tra; tiêu chí chưa chấm trả về null (không gán 0).'
          : isUnderdeveloped
            ? `Độ dài bài viết (${words} từ) chưa phát triển hết luận điểm so với ngưỡng khuyến nghị ${minWords} từ; hệ thống chấm mù không dùng band cũ của người học để nâng điểm.`
            : 'Trả lời đầy đủ các phần của đề bài với luận điểm rõ ràng và ví dụ phù hợp.',
      },
      {
        code: 'CC',
        band: ccBand,
        rationale: forceOverallNull
          ? 'Withheld pending human review.'
          : 'Organizes ideas into paragraphs with clear progression, though some transitions remain formulaic.',
        rationale_vi: forceOverallNull
          ? 'Tạm giữ chờ người chấm kiểm tra.'
          : 'Chia đoạn rõ ràng, mạch ý tiến triển hợp lý dù một vài từ nối còn khuôn mẫu.',
      },
      {
        code: 'LR',
        band: lrBand,
        rationale: forceOverallNull
          ? 'Withheld pending human review.'
          : 'Uses topic-relevant vocabulary with generally accurate collocation choices.',
        rationale_vi: forceOverallNull
          ? 'Tạm giữ chờ người chấm kiểm tra.'
          : 'Sử dụng từ vựng đúng chủ đề và kết hợp từ khá tự nhiên.',
      },
      {
        code: 'GRA',
        band: graBand,
        rationale: forceOverallNull
          ? 'Withheld pending human review.'
          : 'Combines simple and complex clause forms with occasional control slips.',
        rationale_vi: forceOverallNull
          ? 'Tạm giữ chờ người chấm kiểm tra.'
          : 'Kết hợp câu đơn và câu phức, đôi chỗ còn lỗi nhỏ về mệnh đề và mạo từ.',
      },
    ];

    const overallEstimate = forceOverallNull
      ? null
      : isUnderdeveloped
        ? 6.0
        : 6.5;

    return {
      assessment_id: assessmentId,
      submission_id: sub.submissionId,
      quality: forceOverallNull ? 'needs_human_review' : 'provisional',
      overall_estimate: overallEstimate,
      criteria,
      evidence: forceOverallNull
        ? []
        : extractAuthenticCodePointSpans(
            req.answer,
            [firstCode, 'CC', 'LR', 'GRA'],
            triggerMismatch ? 'CC' : undefined,
          ),
      limitations: [
        {
          code: 'single_task_scope_only',
          message:
            'overall_estimate reflects only this single Writing task submission, never a full two-task Writing band or a 4-skill IELTS Overall score.',
          message_vi:
            'Ước lượng này chỉ phản ánh riêng bài viết đơn lẻ hiện tại, không phải điểm Writing toàn bài thi 2 task và tuyệt đối không phải điểm IELTS Overall 4 kỹ năng.',
        },
        {
          code: 'synthetic_fixture_non_examiner',
          message:
            'Generated by the deterministic local dev fixture for UI/contract verification; prior/target learner band signals never anchor this estimate.',
          message_vi:
            'Được tạo bởi bộ dữ liệu giả lập dev để kiểm thử giao diện và hợp đồng; mục tiêu hay band cũ của người học không bao giờ làm neo điểm.',
        },
      ],
      versions: {
        rubric: req.task === 'task1' ? 'ielts-writing-t1-v1' : 'ielts-writing-t2-v1',
        protocol: `sw-blind-rubric-${req.mode}-v1`,
        model: 'deterministic-synthetic-stub-v1',
        calibration: null,
      },
    };
  }
}
