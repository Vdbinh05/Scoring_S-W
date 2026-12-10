/**
 * Typed sw-api-v2 (latest-e790551) transport adapter interface and live FastAPI HTTP client.
 *
 * Security & Contract Invariants:
 * - Cookie session (`credentials: 'include'`) + ephemeral in-memory `X-CSRF-Token`.
 * - Monotonic `authEpoch` aborts in-flight requests and drops stale callbacks on logout/account switch.
 * - Consistent `X-SW-API-Profile` across all 17 negotiated V2 operations, with frozen per-operation
 *   profile override so pending jobs/replays never drift if settings change.
 * - Extended-profile probe before classifying a 404 on negotiated direct reads (§7.1).
 * - Runtime payload validation on every 2xx response (malformed 200/201/202 fails closed).
 * - Optional V1 compatibility transport when NEXT_PUBLIC_API_VERSION=v1 for legacy stub suites.
 */

import { SECURE_OPERATION_MESSAGE_VI, withOperationLock } from '@/services/operation-lock';
import type {
  AdminProvidersV2Response,
  AssessmentV2Response,
  AudioArtifactV2Response,
  AuthSessionV2Response,
  ByokConnectionListV2Response,
  ByokConnectionV2Response,
  ByokDisconnectV2Response,
  RotateByokConnectionV2Request,
  UpsertByokConnectionV2Request,
  VerifyByokConnectionV2Request,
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
  CustomPracticeAssessmentHistoryListV2Response,
  CustomPracticeAssessmentV2Response,
  CustomPracticeAudioArtifactV2Response,
  CustomPracticeCreateSpeakingSubmissionV2Request,
  CustomPracticeCreateWritingSubmissionV2Request,
  CustomPracticePrivacyExportV2Response,
  CustomPracticeQuestionBankItemV2,
  CustomPracticeQuestionBankListV2Response,
  CustomPracticeSubmissionHistoryListV2Response,
  CustomPracticeSubmissionSnapshotV2Response,
  DeleteQuestionV2Response,
  DisputeListV2Response,
  JobStatusV2Response,
  LoginRequest,
  LogoutResponse,
  MediaDeleteReceiptV2Response,
  PracticeMode,
  PrivacyDeleteReceiptV2Response,
  PrivacyDeleteV2Request,
  SpeakingPart,
  StimulusKind,
  UpdateCustomQuestionV2Request,
  UpdateUserPreferencesRequest,
  UserPreferencesDTO,
  VisualAssetV2Response,
  WritingCompositeV2Response,
  WritingModule,
} from '@/contracts/v2/sw-api-v2.types';
import {
  type ClassifiedV2Error,
  classifyV2HttpError,
  doesV2OperationNegotiateProfile,
  validateAdminProvidersV2,
  validateAssessmentHistoryV2,
  validateAssessmentV2,
  validateAudioArtifactV2,
  validateAuthSessionV2,
  validateByokConnectionListV2,
  validateByokConnectionV2,
  validateByokDisconnectV2,
  validateByokVerifyV2,
  validateCapabilitiesV2,
  validateCreateAssessmentReceiptV2,
  validateCreateDisputeV2,
  validateCreateSubmissionReceiptV2,
  validateCsrfV2,
  validateDeleteQuestionV2,
  validateDisputeListV2,
  validateJobStatusV2,
  validateLogoutV2,
  validateMediaDeleteReceiptV2,
  validatePrivacyDeleteV2,
  validatePrivacyExportV2,
  validateQuestionBankItemV2,
  validateQuestionBankListV2,
  validateSubmissionHistoryV2,
  validateSubmissionSnapshotV2,
  validateUserPreferencesV2,
  validateVisualAssetV2,
  validateWritingCompositeV2,
  type V2ValidationResult,
} from '@/contracts/v2/validators';
import {
  type ResolvedApiVersion,
  type ResolvedV2Profile,
  SW_API_EXTENDED_PROFILE_HEADER_NAME,
  SW_API_EXTENDED_PROFILE_VALUE,
} from '@/domain/env-config';

export type SwApiResult<T> =
  | { readonly ok: true; readonly status: number; readonly data: T }
  | { readonly ok: false; readonly error: ClassifiedV2Error };

export interface ListQuestionsParamsV2 {
  readonly source?: 'all' | 'catalog' | 'custom';
  readonly skill?: 'writing' | 'speaking';
  readonly task?: string;
  readonly module?: WritingModule;
  readonly include_archived?: boolean;
  readonly q?: string;
  readonly limit?: number;
  readonly cursor?: string;
  readonly profileOverride?: ResolvedV2Profile;
}

export interface ListHistoryParamsV2 {
  readonly skill?: 'writing' | 'speaking';
  readonly task?: string;
  readonly mode?: PracticeMode;
  readonly assessment_scope?: 'single_question' | 'single_part' | 'full_speaking';
  readonly question_source?: 'catalog' | 'inline_custom' | 'saved_custom';
  readonly custom_question_id?: string;
  readonly limit?: number;
  readonly cursor?: string;
  readonly profileOverride?: ResolvedV2Profile;
}

export interface UploadVisualAssetParamsV2 {
  readonly file: Blob;
  readonly fileName: string;
  readonly stimulusKind: StimulusKind;
  readonly idempotencyKey: string;
}

export interface UploadSpeakingAudioParamsV2 {
  readonly file: Blob;
  readonly fileName: string;
  readonly part: SpeakingPart;
  readonly idempotencyKey: string;
  readonly profileOverride?: ResolvedV2Profile;
  readonly questionId?: string | null;
  readonly questionVersion?: string | null;
  readonly customQuestionId?: string | null;
  readonly questionItemId?: string | null;
  readonly questionText?: string | null;
  readonly questionTextSha256?: string | null;
  readonly sourceRecording?: 'microphone_live' | 'file_upload' | 'synthetic_fixture';
}

export interface SwApiV2Adapter {
  readonly adapterKind: 'live' | 'fixture';
  getContractVersion(): ResolvedApiVersion;
  getAuthEpoch(): number;
  getActiveProfile(): ResolvedV2Profile;
  setActiveProfile(profile: ResolvedV2Profile): void;
  bumpAuthEpochAndAbortAll(): number;

  // Auth & Preferences
  fetchCsrf(): Promise<SwApiResult<{ readonly csrf_token: string }>>;
  getCurrentSession(): Promise<SwApiResult<AuthSessionV2Response>>;
  login(payload: LoginRequest): Promise<SwApiResult<AuthSessionV2Response>>;
  logout(): Promise<SwApiResult<LogoutResponse>>;
  getPreferences(): Promise<SwApiResult<UserPreferencesDTO>>;
  updatePreferences(
    payload: UpdateUserPreferencesRequest,
  ): Promise<SwApiResult<UserPreferencesDTO>>;

  // Capabilities & Admin Probe
  getCapabilities(): Promise<SwApiResult<CapabilitiesV2Response>>;
  getAdminProviders(): Promise<SwApiResult<AdminProvidersV2Response>>;

  // Visual Assets & Speaking Audio Artifacts
  uploadVisualAsset(
    params: UploadVisualAssetParamsV2,
  ): Promise<SwApiResult<VisualAssetV2Response>>;
  getVisualAsset(visualAssetId: string): Promise<SwApiResult<VisualAssetV2Response>>;
  deleteVisualAsset(
    visualAssetId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>>;

  uploadSpeakingAudioArtifact(
    params: UploadSpeakingAudioParamsV2,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  >;
  getSpeakingAudioArtifact(
    audioArtifactId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  >;
  deleteSpeakingAudioArtifact(
    audioArtifactId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>>;

  // Submissions, Jobs, Assessments & Composites
  createWritingSubmission(params: {
    payload:
      | CreateWritingSubmissionV2Request
      | CustomPracticeCreateWritingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>>;

  createSpeakingSubmission(params: {
    payload:
      | CreateSpeakingSubmissionV2Request
      | CustomPracticeCreateSpeakingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>>;

  enqueueAssessment(params: {
    submissionId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateAssessmentV2Response>>;

  getJobStatus(
    jobId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<JobStatusV2Response>>;

  retryJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>>;

  cancelJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>>;

  getAssessment(
    assessmentId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAssessmentV2Response | AssessmentV2Response>
  >;

  listAssessments(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeAssessmentHistoryListV2Response>>;

  listSubmissions(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeSubmissionHistoryListV2Response>>;

  getSubmissionSnapshot(
    submissionId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<CustomPracticeSubmissionSnapshotV2Response>>;

  createWritingComposite(params: {
    payload: CreateWritingCompositeV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<WritingCompositeV2Response>>;

  getWritingComposite(
    compositeId: string,
  ): Promise<SwApiResult<WritingCompositeV2Response>>;

  // Disputes
  listDisputes(
    assessmentId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<DisputeListV2Response>>;

  createDispute(params: {
    assessmentId: string;
    payload: CreateDisputeRequest;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateDisputeResponse>>;

  // Question Bank
  listQuestions(
    params?: ListQuestionsParamsV2,
  ): Promise<SwApiResult<CustomPracticeQuestionBankListV2Response>>;

  getQuestion(
    questionId: string,
  ): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>>;

  createCustomQuestion(params: {
    payload: CreateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>>;

  updateCustomQuestion(params: {
    questionId: string;
    payload: UpdateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>>;

  deleteCustomQuestion(
    questionId: string,
  ): Promise<SwApiResult<DeleteQuestionV2Response>>;

  // BYOK Azure Speech F0
  listByokConnections(): Promise<SwApiResult<ByokConnectionListV2Response>>;
  getByokConnection(
    connectionId: string,
  ): Promise<SwApiResult<ByokConnectionV2Response>>;
  upsertByokConnection(params: {
    payload: UpsertByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>>;
  verifyByokConnection(params: {
    connectionId: string;
    payload: VerifyByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokVerifyV2Response>>;
  rotateByokConnection(params: {
    connectionId: string;
    payload: RotateByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>>;
  disconnectByokConnection(params: {
    connectionId: string;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokDisconnectV2Response>>;

  // Privacy Center
  exportPrivacyData(params: {
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CustomPracticePrivacyExportV2Response>>;

  deleteAccountPrivacy(params: {
    payload: PrivacyDeleteV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<PrivacyDeleteReceiptV2Response>>;
}

export interface LiveSwApiV2ClientOptions {
  readonly baseUrl: string;
  readonly apiVersion: ResolvedApiVersion;
  readonly initialProfile: ResolvedV2Profile;
  readonly fetchImpl?: typeof fetch;
  readonly requestTimeoutMs?: number;
  readonly onUnauthorizedSessionExpired?: () => void;
}

export class LiveSwApiV2Client implements SwApiV2Adapter {
  readonly adapterKind = 'live' as const;
  private readonly baseUrl: string;
  private activeProfile: ResolvedV2Profile;
  private readonly fetchImpl: typeof fetch;
  private readonly requestTimeoutMs: number;
  private readonly onUnauthorized?: () => void;

  private csrfToken: string | null = null;
  private authEpoch = 1;
  private inFlightControllers = new Set<AbortController>();

  constructor(options: LiveSwApiV2ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    if (options.apiVersion !== 'v2') {
      throw new Error('The LumiBand transport requires API V2. Use the independent sw-api-v1 client for legacy consumers.');
    }
    this.activeProfile = options.initialProfile;
    this.fetchImpl =
      options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    this.requestTimeoutMs = options.requestTimeoutMs ?? 20_000;
    this.onUnauthorized = options.onUnauthorizedSessionExpired;
  }

  getContractVersion(): ResolvedApiVersion {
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
    this.csrfToken = null;
    for (const ctrl of this.inFlightControllers) {
      try {
        ctrl.abort();
      } catch {
        // ignore
      }
    }
    this.inFlightControllers.clear();
    return this.authEpoch;
  }

  private resolveUrl(path: string): string {
    if (!this.baseUrl) return path;
    return `${this.baseUrl}${path}`;
  }

  private async ensureCsrfToken(): Promise<string | null> {
    if (this.csrfToken) return this.csrfToken;
    const res = await this.fetchCsrf();
    return res.ok ? res.data.csrf_token : null;
  }

  private staleSession(): SwApiResult<never> {
    return {
          ok: false,
          error: {
            category: 'unauthorized',
            httpStatus: 401,
            code: 'stale_auth_epoch',
            rawMessage: 'Discarded response from superseded auth session',
            userTitleVi: 'Phiên tài khoản đã thay đổi',
            userMessageVi: 'Phản hồi từ phiên trước đã được chặn để bảo vệ dữ liệu tài khoản mới.',
            recoveryHintVi: 'Vui lòng thực hiện thao tác trên phiên hiện tại.',
            retryable: false,
            retryAfterSeconds: null,
            requestId: null,
            details: [],
          },
        };
  }

  private async executeRequest<T>(params: {
    method: 'GET' | 'POST' | 'PATCH' | 'DELETE';
    path: string;
    jsonBody?: unknown;
    multipartBody?: FormData;
    idempotencyKey?: string;
    requiresCsrf?: boolean;
    profileOverride?: ResolvedV2Profile;
    validator: (raw: unknown) => V2ValidationResult<T>;
    suppressUnauthorizedCallback?: boolean;
    retryExtendedProfileOn404?: boolean;
  }): Promise<SwApiResult<T>> {
    const startEpoch = this.authEpoch;
    const effectiveProfile = params.profileOverride ?? this.activeProfile;
    const wirePath = params.path;

    let csrfHeader: string | null = null;
    if (params.requiresCsrf) {
      csrfHeader = await this.ensureCsrfToken();
      if (startEpoch !== this.authEpoch) return this.staleSession();
      if (!csrfHeader) {
        return { ok: false, error: classifyV2HttpError({
          httpStatus: 403, body: { error: { code: 'csrf_invalid' } },
        }) };
      }
    }

    const headers = new Headers();
    headers.set('Accept', 'application/json');

    if (params.jsonBody !== undefined) {
      headers.set('Content-Type', 'application/json');
    }
    if (csrfHeader) {
      headers.set('X-CSRF-Token', csrfHeader);
    }
    if (params.idempotencyKey) {
      headers.set('Idempotency-Key', params.idempotencyKey);
    }
    if (
      effectiveProfile === SW_API_EXTENDED_PROFILE_VALUE &&
      doesV2OperationNegotiateProfile(params.method, params.path)
    ) {
      headers.set(
        SW_API_EXTENDED_PROFILE_HEADER_NAME,
        SW_API_EXTENDED_PROFILE_VALUE,
      );
    }

    const controller = new AbortController();
    this.inFlightControllers.add(controller);
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        controller.abort();
      } catch {
        // ignore
      }
    }, this.requestTimeoutMs);

    try {
      const response = await this.fetchImpl(this.resolveUrl(wirePath), {
        method: params.method,
        headers,
        credentials: 'include',
        cache: 'no-store',
        body:
          params.multipartBody !== undefined
            ? params.multipartBody
            : params.jsonBody !== undefined
              ? JSON.stringify(params.jsonBody)
              : undefined,
        signal: controller.signal,
      });

      if (startEpoch !== this.authEpoch) {
        return this.staleSession();
      }

      const rawText = await response.text();
      if (startEpoch !== this.authEpoch) return this.staleSession();
      let parsedBody: unknown = null;
      if (rawText.trim().length > 0) {
        try {
          parsedBody = JSON.parse(rawText);
        } catch {
          if (response.ok) {
            return {
              ok: false,
              error: {
                category: 'contract_violation',
                httpStatus: response.status,
                code: 'malformed_json_2xx',
                rawMessage: 'Server returned non-JSON payload on 2xx status',
                userTitleVi: 'Phản hồi từ máy chủ không đúng định dạng JSON',
                userMessageVi:
                  'Dữ liệu trả về bị lỗi cú pháp nên hệ thống không hiển thị kết quả giả định. Bài làm của bạn vẫn được lưu an toàn.',
                recoveryHintVi: 'Thử tải lại trạng thái sau ít giây.',
                retryable: true,
                retryAfterSeconds: null,
                requestId: null,
                details: [],
              },
            };
          }
        }
      }

      if (!response.ok) {
        // §7.1: Check extended profile before classifying a direct negotiated GET 404 as missing
        if (
          response.status === 404 &&
          params.retryExtendedProfileOn404 &&
          effectiveProfile !== SW_API_EXTENDED_PROFILE_VALUE &&
          doesV2OperationNegotiateProfile(params.method, params.path)
        ) {
          return this.executeRequest({
            ...params,
            profileOverride: SW_API_EXTENDED_PROFILE_VALUE,
            retryExtendedProfileOn404: false,
          });
        }

        const classified = classifyV2HttpError({
          httpStatus: response.status,
          body: parsedBody,
          retryAfterHeader: response.headers.get('Retry-After'),
        });

        if (
          response.status === 401 &&
          !params.suppressUnauthorizedCallback &&
          this.onUnauthorized
        ) {
          this.bumpAuthEpochAndAbortAll();
          this.onUnauthorized();
        }
        if (classified.category === 'csrf_invalid') {
          this.csrfToken = null;
        }
        return { ok: false, error: classified };
      }

      const validation = params.validator(parsedBody);
      if (!validation.ok) {
        return {
          ok: false,
          error: {
            category: 'contract_violation',
            httpStatus: response.status,
            code: 'schema_validation_failed',
            rawMessage: validation.reason,
            userTitleVi: 'Phản hồi máy chủ không khớp hợp đồng dữ liệu V2',
            userMessageVi:
              'Hệ thống đã chặn dữ liệu không hợp lệ để không hiển thị điểm số sai lệch. Bài nháp trên thiết bị vẫn nguyên vẹn.',
            recoveryHintVi: 'Kiểm tra đồng bộ phiên bản API máy chủ.',
            retryable: false,
            retryAfterSeconds: null,
            requestId: null,
            details: [],
          },
        };
      }

      return {
        ok: true,
        status: response.status,
        data: validation.data,
      };
    } catch {
      if (startEpoch !== this.authEpoch) return this.staleSession();
      return {
        ok: false,
        error: classifyV2HttpError({
          httpStatus: null,
          body: null,
          networkFailureKind: timedOut ? 'timeout' : 'network',
        }),
      };
    } finally {
      clearTimeout(timer);
      this.inFlightControllers.delete(controller);
    }
  }

  async fetchCsrf(): Promise<SwApiResult<{ readonly csrf_token: string }>> {
    const res = await this.executeRequest({
      method: 'GET',
      path: '/api/v2/auth/csrf',
      validator: validateCsrfV2,
      suppressUnauthorizedCallback: true,
    });
    if (res.ok) {
      this.csrfToken = res.data.csrf_token;
    }
    return res;
  }

  async getCurrentSession(): Promise<SwApiResult<AuthSessionV2Response>> {
    const res = await this.executeRequest({
      method: 'GET',
      path: '/api/v2/auth/me',
      validator: validateAuthSessionV2,
      suppressUnauthorizedCallback: true,
    });
    if (res.ok) {
      this.csrfToken = res.data.csrf_token;
    }
    return res;
  }

  private authOperationBlocked(reason: 'busy' | 'unsupported'): SwApiResult<never> {
    const message = reason === 'busy' ? 'Đang cập nhật phiên đăng nhập ở thẻ khác. Hãy thử lại sau.'
      : SECURE_OPERATION_MESSAGE_VI;
    return {
      ok: false,
      error: {
        ...classifyV2HttpError({ httpStatus: 503, body: { error: { code: 'capability_disabled' } } }),
        code: reason === 'busy' ? 'auth_busy' : 'auth_lock_unavailable',
        userTitleVi: 'Chưa thể cập nhật phiên',
        userMessageVi: message,
      },
    };
  }

  async login(payload: LoginRequest): Promise<SwApiResult<AuthSessionV2Response>> {
    return withOperationLock<SwApiResult<AuthSessionV2Response>>(
      'live-auth-session', () => this.performLogin(payload), (reason) => this.authOperationBlocked(reason),
    );
  }

  private async performLogin(payload: LoginRequest): Promise<SwApiResult<AuthSessionV2Response>> {
    const epoch = this.authEpoch;
    const csrf = await this.fetchCsrf();
    if (epoch !== this.authEpoch) return this.staleSession();
    if (!csrf.ok) return csrf;
    const res = await this.executeRequest({
      method: 'POST',
      path: '/api/v2/auth/login',
      jsonBody: payload,
      requiresCsrf: true,
      validator: validateAuthSessionV2,
      suppressUnauthorizedCallback: true,
    });
    if (res.ok) {
      this.bumpAuthEpochAndAbortAll();
      this.csrfToken = res.data.csrf_token;
    }
    return res;
  }

  async logout(): Promise<SwApiResult<LogoutResponse>> {
    return withOperationLock<SwApiResult<LogoutResponse>>('live-auth-session', async () => {
      const res = await this.executeRequest({
        method: 'POST',
        path: '/api/v2/auth/logout',
        requiresCsrf: true,
        validator: validateLogoutV2,
        suppressUnauthorizedCallback: true,
      });
      if (res.ok || (res.error.category === 'unauthorized' && res.error.code !== 'stale_auth_epoch')) {
        this.bumpAuthEpochAndAbortAll();
      }
      return res;
    }, (reason) => this.authOperationBlocked(reason));
  }

  async getPreferences(): Promise<SwApiResult<UserPreferencesDTO>> {
    return this.executeRequest({
      method: 'GET',
      path: '/api/v2/users/me/preferences',
      validator: validateUserPreferencesV2,
    });
  }

  async updatePreferences(
    payload: UpdateUserPreferencesRequest,
  ): Promise<SwApiResult<UserPreferencesDTO>> {
    return this.executeRequest({
      method: 'PATCH',
      path: '/api/v2/users/me/preferences',
      jsonBody: payload,
      requiresCsrf: true,
      validator: validateUserPreferencesV2,
    });
  }

  async getCapabilities(): Promise<SwApiResult<CapabilitiesV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: '/api/v2/capabilities',
      validator: validateCapabilitiesV2,
      suppressUnauthorizedCallback: true,
    });
  }

  async getAdminProviders(): Promise<SwApiResult<AdminProvidersV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: '/api/v2/admin/providers',
      validator: validateAdminProvidersV2,
      suppressUnauthorizedCallback: true,
    });
  }

  async uploadVisualAsset(
    params: UploadVisualAssetParamsV2,
  ): Promise<SwApiResult<VisualAssetV2Response>> {
    const fd = new FormData();
    fd.append('file', params.file, params.fileName);
    fd.append(
      'metadata_json',
      JSON.stringify({ stimulus_kind: params.stimulusKind }),
    );
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/writing/visual-assets',
      multipartBody: fd,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateVisualAssetV2,
    });
  }

  async getVisualAsset(
    visualAssetId: string,
  ): Promise<SwApiResult<VisualAssetV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/writing/visual-assets/${encodeURIComponent(visualAssetId)}`,
      validator: validateVisualAssetV2,
    });
  }

  async deleteVisualAsset(
    visualAssetId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>> {
    return this.executeRequest({
      method: 'DELETE',
      path: `/api/v2/writing/visual-assets/${encodeURIComponent(visualAssetId)}`,
      idempotencyKey,
      requiresCsrf: true,
      validator: validateMediaDeleteReceiptV2,
    });
  }

  async uploadSpeakingAudioArtifact(
    params: UploadSpeakingAudioParamsV2,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  > {
    const fd = new FormData();
    fd.append('file', params.file, params.fileName);
    fd.append('part', params.part);
    if (params.questionId) fd.append('question_id', params.questionId);
    if (params.questionVersion) fd.append('question_version', params.questionVersion);
    if (params.sourceRecording) fd.append('source_recording', params.sourceRecording);

    const profile = params.profileOverride ?? this.activeProfile;
    if (profile === SW_API_EXTENDED_PROFILE_VALUE) {
      if (params.customQuestionId) {
        fd.append('custom_question_id', params.customQuestionId);
      }
      if (params.questionItemId) {
        fd.append('question_item_id', params.questionItemId);
      }
      if (params.questionText) {
        fd.append('question_text', params.questionText);
      }
      if (params.questionTextSha256) {
        fd.append('question_text_sha256', params.questionTextSha256);
      }
    }

    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/speaking/audio-artifacts',
      multipartBody: fd,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: profile,
      validator: validateAudioArtifactV2,
    });
  }

  async getSpeakingAudioArtifact(
    audioArtifactId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAudioArtifactV2Response | AudioArtifactV2Response>
  > {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/speaking/audio-artifacts/${encodeURIComponent(audioArtifactId)}`,
      profileOverride,
      retryExtendedProfileOn404: true,
      validator: validateAudioArtifactV2,
    });
  }

  async deleteSpeakingAudioArtifact(
    audioArtifactId: string,
    idempotencyKey: string,
  ): Promise<SwApiResult<MediaDeleteReceiptV2Response>> {
    return this.executeRequest({
      method: 'DELETE',
      path: `/api/v2/speaking/audio-artifacts/${encodeURIComponent(audioArtifactId)}`,
      idempotencyKey,
      requiresCsrf: true,
      validator: validateMediaDeleteReceiptV2,
    });
  }

  async createWritingSubmission(params: {
    payload:
      | CreateWritingSubmissionV2Request
      | CustomPracticeCreateWritingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/writing/submissions',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateCreateSubmissionReceiptV2,
    });
  }

  async createSpeakingSubmission(params: {
    payload:
      | CreateSpeakingSubmissionV2Request
      | CustomPracticeCreateSpeakingSubmissionV2Request;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateSubmissionV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/speaking/submissions',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateCreateSubmissionReceiptV2,
    });
  }

  async enqueueAssessment(params: {
    submissionId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateAssessmentV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/assessments',
      jsonBody: { submission_id: params.submissionId },
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateCreateAssessmentReceiptV2,
    });
  }

  async getJobStatus(
    jobId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<JobStatusV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/jobs/${encodeURIComponent(jobId)}`,
      profileOverride,
      retryExtendedProfileOn404: true,
      validator: validateJobStatusV2,
    });
  }

  async retryJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/jobs/${encodeURIComponent(params.jobId)}/retry`,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateJobStatusV2,
    });
  }

  async cancelJob(params: {
    jobId: string;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<JobStatusV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/jobs/${encodeURIComponent(params.jobId)}/cancel`,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateJobStatusV2,
    });
  }

  async getAssessment(
    assessmentId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<
    SwApiResult<CustomPracticeAssessmentV2Response | AssessmentV2Response>
  > {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/assessments/${encodeURIComponent(assessmentId)}`,
      profileOverride,
      retryExtendedProfileOn404: true,
      validator: validateAssessmentV2,
    });
  }

  async listAssessments(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeAssessmentHistoryListV2Response>> {
    const qs = new URLSearchParams();
    const profile = params?.profileOverride ?? this.activeProfile;
    if (params?.skill) qs.set('skill', params.skill);
    if (params?.task) qs.set('task', params.task);
    if (params?.mode) qs.set('mode', params.mode);
    if (params?.limit) qs.set('limit', String(params.limit));
    if (params?.cursor) qs.set('cursor', params.cursor);
    if (profile === SW_API_EXTENDED_PROFILE_VALUE) {
      if (params?.assessment_scope) {
        qs.set('assessment_scope', params.assessment_scope);
      }
      if (params?.question_source) {
        qs.set('question_source', params.question_source);
      }
      if (params?.custom_question_id) {
        qs.set('custom_question_id', params.custom_question_id);
      }
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/assessments${suffix}`,
      profileOverride: profile,
      validator: validateAssessmentHistoryV2 as (
        raw: unknown,
      ) => V2ValidationResult<CustomPracticeAssessmentHistoryListV2Response>,
    });
  }

  async listSubmissions(
    params?: ListHistoryParamsV2,
  ): Promise<SwApiResult<CustomPracticeSubmissionHistoryListV2Response>> {
    const qs = new URLSearchParams();
    const profile = params?.profileOverride ?? this.activeProfile;
    if (params?.skill) qs.set('skill', params.skill);
    if (params?.task) qs.set('task', params.task);
    if (params?.mode) qs.set('mode', params.mode);
    if (params?.limit) qs.set('limit', String(params.limit));
    if (params?.cursor) qs.set('cursor', params.cursor);
    if (profile === SW_API_EXTENDED_PROFILE_VALUE) {
      if (params?.assessment_scope) {
        qs.set('assessment_scope', params.assessment_scope);
      }
      if (params?.question_source) {
        qs.set('question_source', params.question_source);
      }
      if (params?.custom_question_id) {
        qs.set('custom_question_id', params.custom_question_id);
      }
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/submissions${suffix}`,
      profileOverride: profile,
      validator: validateSubmissionHistoryV2,
    });
  }

  async getSubmissionSnapshot(
    submissionId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<CustomPracticeSubmissionSnapshotV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/submissions/${encodeURIComponent(submissionId)}`,
      profileOverride,
      retryExtendedProfileOn404: true,
      validator: validateSubmissionSnapshotV2,
    });
  }

  async createWritingComposite(params: {
    payload: CreateWritingCompositeV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<WritingCompositeV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/writing/composites',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateWritingCompositeV2,
    });
  }

  async getWritingComposite(
    compositeId: string,
  ): Promise<SwApiResult<WritingCompositeV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/writing/composites/${encodeURIComponent(compositeId)}`,
      validator: validateWritingCompositeV2,
    });
  }

  async listDisputes(
    assessmentId: string,
    profileOverride?: ResolvedV2Profile,
  ): Promise<SwApiResult<DisputeListV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/assessments/${encodeURIComponent(assessmentId)}/disputes`,
      profileOverride,
      validator: validateDisputeListV2,
    });
  }

  async createDispute(params: {
    assessmentId: string;
    payload: CreateDisputeRequest;
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CreateDisputeResponse>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/assessments/${encodeURIComponent(params.assessmentId)}/disputes`,
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validateCreateDisputeV2,
    });
  }

  async listQuestions(
    params?: ListQuestionsParamsV2,
  ): Promise<SwApiResult<CustomPracticeQuestionBankListV2Response>> {
    const profile = params?.profileOverride ?? this.activeProfile;
    const qs = new URLSearchParams();
    if (profile === SW_API_EXTENDED_PROFILE_VALUE) {
      if (params?.source) qs.set('source', params.source);
      if (params?.skill) qs.set('skill', params.skill);
      if (params?.task) qs.set('task', params.task);
      if (params?.module) qs.set('module', params.module);
      if (typeof params?.include_archived === 'boolean') {
        qs.set('include_archived', String(params.include_archived));
      }
      if (params?.q) qs.set('q', params.q);
      if (params?.limit) qs.set('limit', String(params.limit));
      if (params?.cursor) qs.set('cursor', params.cursor);
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/questions${suffix}`,
      profileOverride: profile,
      validator: validateQuestionBankListV2,
    });
  }

  async getQuestion(
    questionId: string,
  ): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/questions/${encodeURIComponent(questionId)}`,
      validator: validateQuestionBankItemV2,
    });
  }

  async createCustomQuestion(params: {
    payload: CreateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/questions',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateQuestionBankItemV2,
    });
  }

  async updateCustomQuestion(params: {
    questionId: string;
    payload: UpdateCustomQuestionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<CustomPracticeQuestionBankItemV2>> {
    return this.executeRequest({
      method: 'PATCH',
      path: `/api/v2/questions/${encodeURIComponent(params.questionId)}`,
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateQuestionBankItemV2,
    });
  }

  async deleteCustomQuestion(
    questionId: string,
  ): Promise<SwApiResult<DeleteQuestionV2Response>> {
    // §12.1: DELETE /api/v2/questions/{id} has NO Idempotency-Key header!
    return this.executeRequest({
      method: 'DELETE',
      path: `/api/v2/questions/${encodeURIComponent(questionId)}`,
      requiresCsrf: true,
      validator: validateDeleteQuestionV2,
    });
  }

  async listByokConnections(): Promise<SwApiResult<ByokConnectionListV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: '/api/v2/byok/connections',
      validator: validateByokConnectionListV2,
    });
  }

  async getByokConnection(
    connectionId: string,
  ): Promise<SwApiResult<ByokConnectionV2Response>> {
    return this.executeRequest({
      method: 'GET',
      path: `/api/v2/byok/connections/${encodeURIComponent(connectionId)}`,
      validator: validateByokConnectionV2,
    });
  }

  async upsertByokConnection(params: {
    payload: UpsertByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/byok/connections',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateByokConnectionV2,
    });
  }

  async verifyByokConnection(params: {
    connectionId: string;
    payload: VerifyByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokVerifyV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/byok/connections/${encodeURIComponent(params.connectionId)}/verify`,
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateByokVerifyV2,
    });
  }

  async rotateByokConnection(params: {
    connectionId: string;
    payload: RotateByokConnectionV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokConnectionV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/byok/connections/${encodeURIComponent(params.connectionId)}/rotate`,
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateByokConnectionV2,
    });
  }

  async disconnectByokConnection(params: {
    connectionId: string;
    idempotencyKey: string;
  }): Promise<SwApiResult<ByokDisconnectV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: `/api/v2/byok/connections/${encodeURIComponent(params.connectionId)}/disconnect`,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validateByokDisconnectV2,
    });
  }

  async exportPrivacyData(params: {
    idempotencyKey: string;
    profileOverride?: ResolvedV2Profile;
  }): Promise<SwApiResult<CustomPracticePrivacyExportV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/privacy/export',
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      profileOverride: params.profileOverride,
      validator: validatePrivacyExportV2,
    });
  }

  async deleteAccountPrivacy(params: {
    payload: PrivacyDeleteV2Request;
    idempotencyKey: string;
  }): Promise<SwApiResult<PrivacyDeleteReceiptV2Response>> {
    return this.executeRequest({
      method: 'POST',
      path: '/api/v2/privacy/delete',
      jsonBody: params.payload,
      idempotencyKey: params.idempotencyKey,
      requiresCsrf: true,
      validator: validatePrivacyDeleteV2,
    });
  }
}
