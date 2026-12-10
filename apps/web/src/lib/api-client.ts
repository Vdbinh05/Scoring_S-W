/**
 * Strict Live-vs-Fixture boundary resolver and canonical sw-api-v1 client.
 *
 * CRITICAL INVARIANTS:
 * 1. Production build defaults strictly to 'live' mode. Fixture mode activates ONLY when:
 *    - NODE_ENV !== 'production' AND NEXT_PUBLIC_API_MODE === 'fixture', OR
 *    - NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' AND NEXT_PUBLIC_API_MODE === 'fixture'.
 * 2. Live mode NEVER falls back to fixture data on network error, 401, 403, 429, 500, 503, or invalid JSON.
 * 3. Every state-changing POST attaches X-CSRF-Token (from /api/v1/auth/csrf or /api/v1/auth/me)
 *    and Idempotency-Key (on submissions, assessments, disputes).
 */

import {
  type AuthSessionResponse,
  type CapabilitiesResponse,
  type ClassifiedApiError,
  type CreateAssessmentRequest,
  type CreateAssessmentResponse,
  type CreateDisputeRequest,
  type CreateDisputeResponse,
  type CreateSubmissionRequest,
  type CreateSubmissionResponse,
  type CsrfResponse,
  type JobStatusResponse,
  type LoginRequest,
  type LogoutResponse,
  type AssessmentResponse,
  classifyHttpError,
  sanitizeSubmissionWirePayload,
  validateAssessmentResponse,
  validateAuthSessionResponse,
  validateCapabilitiesResponse,
  validateCreateAssessmentResponse,
  validateCreateDisputeRequest,
  validateCreateDisputeResponse,
  validateCreateSubmissionResponse,
  validateCsrfResponse,
  validateJobStatusResponse,
  validateLogoutResponse,
} from '@/lib/contracts';

export type ApiAdapterMode = 'live' | 'fixture';

export interface AdapterEnvConfig {
  nodeEnv: string;
  publicApiMode?: string;
  publicApiBaseUrl?: string;
  enableFixtureE2eInProd?: string;
}

export interface ResolvedAdapterBoundary {
  mode: ApiAdapterMode;
  baseUrl: string;
  fixtureBlockedByProdGuard: boolean;
}

export function resolveAdapterBoundary(env: AdapterEnvConfig): ResolvedAdapterBoundary {
  const trimmedBase = (env.publicApiBaseUrl ?? '').trim();
  // Support relative same-origin API base ("", "/", or unset) without forcing http://127.0.0.1:8000
  // into browser bundles, while preserving explicit loopback/origin URLs (e.g. http://127.0.0.1:8000).
  const rawBase =
    trimmedBase === '' || /^\/+$/.test(trimmedBase)
      ? ''
      : trimmedBase.replace(/\/+$/, '');
  const requestedFixture = (env.publicApiMode ?? '').trim().toLowerCase() === 'fixture';
  const isProd = env.nodeEnv === 'production';
  const explicitFixtureE2e =
    env.enableFixtureE2eInProd === '1' || env.enableFixtureE2eInProd === 'true';

  if (requestedFixture) {
    if (!isProd || explicitFixtureE2e) {
      return {
        mode: 'fixture',
        baseUrl: rawBase,
        fixtureBlockedByProdGuard: false,
      };
    }
    return {
      mode: 'live',
      baseUrl: rawBase,
      fixtureBlockedByProdGuard: true,
    };
  }

  return {
    mode: 'live',
    baseUrl: rawBase,
    fixtureBlockedByProdGuard: false,
  };
}

export type AdminAccessProbeResult =
  | { status: 'authorized' }
  | { status: 'forbidden'; error: ClassifiedApiError }
  | { status: 'unauthenticated'; error: ClassifiedApiError }
  | { status: 'unverified_gate'; error: ClassifiedApiError };

export type ApiResult<T> =
  | { ok: true; status: number; data: T }
  | { ok: false; error: ClassifiedApiError };

export type FetchLike = (
  input: string,
  init?: {
    method?: string;
    headers?: Record<string, string>;
    body?: string;
    credentials?: 'include' | 'same-origin' | 'omit';
    signal?: AbortSignal;
  },
) => Promise<{
  ok: boolean;
  status: number;
  headers: { get(name: string): string | null };
  text(): Promise<string>;
}>;

export interface UnauthorizedEventMeta {
  readonly requestEpoch: number;
  readonly currentEpoch: number;
  readonly path: string;
}

export function shouldAcceptUnauthorizedForEpoch(params: {
  requestEpoch: number;
  providerSessionEpoch: number;
  clientAuthEpoch: number;
  hasActiveSession: boolean;
}): boolean {
  return (
    params.hasActiveSession &&
    params.requestEpoch === params.providerSessionEpoch &&
    params.requestEpoch === params.clientAuthEpoch
  );
}

export interface SwApiV1Client {
  readonly mode: ApiAdapterMode;
  readonly baseUrl: string;
  getAuthEpoch(): number;
  advanceAuthEpoch(nextCsrfToken?: string | null): number;
  clearCsrfToken(): void;
  getCsrfToken(signal?: AbortSignal): Promise<ApiResult<CsrfResponse>>;
  getCurrentSession(signal?: AbortSignal): Promise<ApiResult<AuthSessionResponse>>;
  login(req: LoginRequest, signal?: AbortSignal): Promise<ApiResult<AuthSessionResponse>>;
  logout(signal?: AbortSignal): Promise<ApiResult<LogoutResponse>>;
  getCapabilities(signal?: AbortSignal): Promise<ApiResult<CapabilitiesResponse>>;
  createSubmission(
    req: CreateSubmissionRequest,
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<ApiResult<CreateSubmissionResponse>>;
  createAssessment(
    req: CreateAssessmentRequest,
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<ApiResult<CreateAssessmentResponse>>;
  getJobStatus(jobId: string, signal?: AbortSignal): Promise<ApiResult<JobStatusResponse>>;
  getAssessmentResult(
    assessmentId: string,
    options?: { hasAudio?: boolean; signal?: AbortSignal },
  ): Promise<ApiResult<AssessmentResponse>>;
  createDispute(
    assessmentId: string,
    req: CreateDisputeRequest,
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<ApiResult<CreateDisputeResponse>>;
  probeAdminAccess(signal?: AbortSignal): Promise<AdminAccessProbeResult>;
}

export function createLiveSwApiClient(options: {
  baseUrl: string;
  fetchFn: FetchLike;
  now?: () => number;
  onUnauthorized?: (
    error: ClassifiedApiError,
    meta: UnauthorizedEventMeta,
  ) => void;
}): SwApiV1Client {
  const baseUrl = options.baseUrl.replace(/\/+$/, '');
  const now = options.now ?? (() => Date.now());
  let activeCsrfToken: string | null = null;
  let authEpoch = 0;

  async function ensureCsrf(
    signal: AbortSignal | undefined,
    expectedEpoch: number,
  ): Promise<string | null> {
    if (activeCsrfToken && authEpoch === expectedEpoch) {
      return activeCsrfToken;
    }
    const res = await requestJson({
      path: '/api/v1/auth/csrf',
      method: 'GET',
      signal,
      capturedEpoch: expectedEpoch,
      validate: validateCsrfResponse,
    });
    if (res.ok) {
      if (authEpoch === expectedEpoch) {
        activeCsrfToken = res.data.csrf_token;
      }
      return res.data.csrf_token;
    }
    return null;
  }

  async function requestJson<T>(params: {
    path: string;
    method: 'GET' | 'POST';
    body?: unknown;
    idempotencyKey?: string;
    requireCsrf?: boolean;
    explicitCsrfToken?: string | null;
    capturedEpoch?: number;
    signal?: AbortSignal;
    validate: (raw: unknown) => { ok: true; data: T } | { ok: false; error: string };
  }): Promise<ApiResult<T>> {
    const requestEpoch = params.capturedEpoch ?? authEpoch;
    const headers: Record<string, string> = {
      Accept: 'application/json',
    };
    if (params.body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    if (params.idempotencyKey) {
      headers['Idempotency-Key'] = params.idempotencyKey;
    }
    if (params.explicitCsrfToken) {
      headers['X-CSRF-Token'] = params.explicitCsrfToken;
    } else if (params.requireCsrf) {
      const token = await ensureCsrf(params.signal, requestEpoch);
      if (token) {
        headers['X-CSRF-Token'] = token;
      }
    }

    let resp: Awaited<ReturnType<FetchLike>>;
    try {
      resp = await options.fetchFn(`${baseUrl}${params.path}`, {
        method: params.method,
        headers,
        body: params.body !== undefined ? JSON.stringify(params.body) : undefined,
        credentials: 'include',
        signal: params.signal,
      });
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : 'Unable to reach IELTS AI Lab API';
      return {
        ok: false,
        error: {
          category: 'network_unreachable',
          httpStatus: null,
          code: 'network_unreachable',
          message: msg,
          retryable: true,
          requestId: null,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }

    let rawText: string;
    try {
      rawText = await resp.text();
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : 'Interrupted while reading API response body';
      return {
        ok: false,
        error: {
          category: 'network_unreachable',
          httpStatus: resp.status ?? null,
          code: 'response_body_read_failed',
          message: msg,
          retryable: true,
          requestId: null,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }

    if (!resp.ok) {
      const classified = classifyHttpError({
        httpStatus: resp.status,
        rawText,
        retryAfterHeader: resp.headers.get('retry-after'),
        nowMs: now(),
      });
      const isCurrentEpoch = requestEpoch === authEpoch;
      if (
        isCurrentEpoch &&
        (resp.status === 401 ||
          (resp.status === 403 &&
            classified.code.toLowerCase().includes('csrf')))
      ) {
        activeCsrfToken = null;
      }
      if (
        isCurrentEpoch &&
        resp.status === 401 &&
        params.path !== '/api/v1/auth/login' &&
        params.path !== '/api/v1/auth/logout'
      ) {
        options.onUnauthorized?.(classified, {
          requestEpoch,
          currentEpoch: authEpoch,
          path: params.path,
        });
      }
      return {
        ok: false,
        error: classified,
      };
    }

    let parsed: unknown;
    try {
      parsed = JSON.parse(rawText);
    } catch {
      return {
        ok: false,
        error: {
          category: 'invalid_json',
          httpStatus: resp.status,
          code: 'invalid_json',
          message: 'API returned malformed JSON on 2xx response',
          retryable: false,
          requestId: null,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }

    const validated = params.validate(parsed);
    if (!validated.ok) {
      return {
        ok: false,
        error: {
          category: 'contract_violation',
          httpStatus: resp.status,
          code: 'contract_violation',
          message: validated.error,
          retryable: false,
          requestId: null,
          retryAfterSeconds: null,
          details: [],
        },
      };
    }

    return {
      ok: true,
      status: resp.status,
      data: validated.data,
    };
  }

  return {
    mode: 'live',
    baseUrl,
    getAuthEpoch() {
      return authEpoch;
    },
    advanceAuthEpoch(nextCsrfToken = null) {
      authEpoch += 1;
      activeCsrfToken = nextCsrfToken;
      return authEpoch;
    },
    clearCsrfToken() {
      activeCsrfToken = null;
    },
    async getCsrfToken(signal) {
      const reqEpoch = authEpoch;
      const res = await requestJson({
        path: '/api/v1/auth/csrf',
        method: 'GET',
        signal,
        capturedEpoch: reqEpoch,
        validate: validateCsrfResponse,
      });
      if (res.ok && authEpoch === reqEpoch) {
        activeCsrfToken = res.data.csrf_token;
      }
      return res;
    },
    async getCurrentSession(signal) {
      const reqEpoch = authEpoch;
      const res = await requestJson({
        path: '/api/v1/auth/me',
        method: 'GET',
        signal,
        capturedEpoch: reqEpoch,
        validate: validateAuthSessionResponse,
      });
      if (res.ok && authEpoch === reqEpoch) {
        activeCsrfToken = res.data.csrf_token;
      }
      return res;
    },
    async login(req, signal) {
      const reqEpoch = authEpoch;
      const res = await requestJson({
        path: '/api/v1/auth/login',
        method: 'POST',
        body: req,
        requireCsrf: true,
        capturedEpoch: reqEpoch,
        signal,
        validate: validateAuthSessionResponse,
      });
      if (res.ok) {
        authEpoch += 1;
        activeCsrfToken = res.data.csrf_token;
      }
      return res;
    },
    async logout(signal) {
      const cachedCsrf = activeCsrfToken;
      const logoutEpoch = ++authEpoch;
      activeCsrfToken = null;
      const res = await requestJson({
        path: '/api/v1/auth/logout',
        method: 'POST',
        explicitCsrfToken: cachedCsrf,
        requireCsrf: cachedCsrf === null,
        capturedEpoch: logoutEpoch,
        signal,
        validate: validateLogoutResponse,
      });
      // Always invalidate cached CSRF token on logout attempt (success or failure)
      // without wiping a newer login session's CSRF token if epoch moved ahead.
      if (authEpoch === logoutEpoch) {
        activeCsrfToken = null;
      }
      return res;
    },
    getCapabilities(signal) {
      return requestJson({
        path: '/api/v1/capabilities',
        method: 'GET',
        signal,
        validate: validateCapabilitiesResponse,
      });
    },
    createSubmission(req, idempotencyKey, signal) {
      return requestJson({
        path: '/api/v1/submissions',
        method: 'POST',
        body: sanitizeSubmissionWirePayload(req),
        idempotencyKey,
        requireCsrf: true,
        signal,
        validate: validateCreateSubmissionResponse,
      });
    },
    createAssessment(req, idempotencyKey, signal) {
      return requestJson({
        path: '/api/v1/assessments',
        method: 'POST',
        body: { submission_id: req.submission_id },
        idempotencyKey,
        requireCsrf: true,
        signal,
        validate: validateCreateAssessmentResponse,
      });
    },
    getJobStatus(jobId, signal) {
      return requestJson({
        path: `/api/v1/jobs/${encodeURIComponent(jobId)}`,
        method: 'GET',
        signal,
        validate: validateJobStatusResponse,
      });
    },
    getAssessmentResult(assessmentId, opts) {
      return requestJson({
        path: `/api/v1/assessments/${encodeURIComponent(assessmentId)}`,
        method: 'GET',
        signal: opts?.signal,
        validate: (raw) =>
          validateAssessmentResponse(raw, { hasAudio: opts?.hasAudio }),
      });
    },
    createDispute(assessmentId, req, idempotencyKey, signal) {
      const reqValid = validateCreateDisputeRequest(req);
      if (!reqValid.ok) {
        return Promise.resolve({
          ok: false,
          error: {
            category: 'validation_error',
            httpStatus: null,
            code: 'client_validation_error',
            message: reqValid.error,
            retryable: false,
            requestId: null,
            retryAfterSeconds: null,
            details: [],
          },
        });
      }
      return requestJson({
        path: `/api/v1/assessments/${encodeURIComponent(assessmentId)}/disputes`,
        method: 'POST',
        body: reqValid.data,
        idempotencyKey,
        requireCsrf: true,
        signal,
        validate: validateCreateDisputeResponse,
      });
    },
    async probeAdminAccess(signal) {
      const res = await requestJson({
        path: '/api/v1/admin/providers',
        method: 'GET',
        signal,
        validate: (raw) =>
          typeof raw === 'object' && raw !== null
            ? { ok: true as const, data: raw }
            : { ok: false as const, error: 'Invalid admin probe response' },
      });
      if (res.ok) {
        return { status: 'authorized' };
      }
      if (res.error.category === 'unauthorized' || res.error.httpStatus === 401) {
        return { status: 'unauthenticated', error: res.error };
      }
      if (res.error.category === 'forbidden' || res.error.httpStatus === 403) {
        return { status: 'forbidden', error: res.error };
      }
      return { status: 'unverified_gate', error: res.error };
    },
  };
}
