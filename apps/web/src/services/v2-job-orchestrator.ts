import type {
  CustomPracticeAssessmentV2Response,
  PracticeMode,
  WritingCompositeV2Response,
  WritingModule,
} from '@/contracts/v2/sw-api-v2.types';
import {
  buildSpeakingSubmissionV2Payload,
  buildWritingCompositeV2Payload,
  buildWritingSubmissionV2Payload,
  type ClassifiedV2Error,
  type SpeakingSubmissionBuilderInput,
  type WritingSubmissionBuilderInput,
} from '@/contracts/v2/validators';
import { type ResolvedV2Profile, SW_API_EXTENDED_PROFILE_VALUE } from '@/domain/env-config';
import { countWritingWords } from '@/lib/draft-idempotency';
import { SECURE_OPERATION_MESSAGE_VI, withOperationLock } from '@/services/operation-lock';
import { createStrongUuid } from '@/services/security-utils';
import type { SwApiV2Adapter } from '@/services/sw-api-v2-client';
import {
  pipelineIdentitySha256,
  type LumiBandWorkspaceStore,
  type PersistedPipelineRecord,
  type SubmissionIntent,
  type SubmissionRequest,
} from '@/services/workspace-store';

export interface OrchestratorProgressCallback {
  (pipeline: PersistedPipelineRecord): void;
}

export type PipelineExecutionOutcome =
  | {
      readonly ok: true;
      readonly pipeline: PersistedPipelineRecord;
      readonly assessments: ReadonlyArray<CustomPracticeAssessmentV2Response>;
      readonly composite: WritingCompositeV2Response | null;
    }
  | {
      readonly ok: false;
      readonly pipeline: PersistedPipelineRecord | null;
      readonly userTitleVi: string;
      readonly userMessageVi: string;
      readonly recoveryHintVi: string;
      readonly partialAssessments?: ReadonlyArray<CustomPracticeAssessmentV2Response>;
      readonly storageBlocked?: boolean;
    };

interface SubmissionContext {
  ownerNamespace: string;
  lockKey: string;
  titleSnapshot: string;
  existingPipeline?: PersistedPipelineRecord | null;
  onProgress?: OrchestratorProgressCallback;
  signal?: AbortSignal;
  retryJobId?: string;
}

type PipelineMetadata = Pick<PersistedPipelineRecord,
  'kind' | 'titleSnapshot' | 'promptSnapshot' | 'answerOrTranscriptPreview' |
  'wordCountSnapshot' | 'durationMsSnapshot' | 'modeSnapshot' | 'moduleSnapshot' | 'taskSnapshot'>;

type PreparedSubmission =
  | { reason: string }
  | {
      requests: SubmissionRequest[];
      metadata: PipelineMetadata;
      profile: ResolvedV2Profile;
      sessionId?: string | null;
    };

class PipelineStopped extends Error {
  constructor(readonly titleVi: string, readonly messageVi: string, readonly hintVi: string, readonly storageBlocked = false) {
    super(messageVi);
  }
}

function failure(
  pipeline: PersistedPipelineRecord | null,
  userTitleVi: string,
  userMessageVi: string,
  recoveryHintVi: string,
): Extract<PipelineExecutionOutcome, { ok: false }> {
  return { ok: false, pipeline, userTitleVi, userMessageVi, recoveryHintVi };
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal?.addEventListener('abort', done, { once: true });
  });
}

export class V2AssessmentOrchestrator {
  private readonly adapter: SwApiV2Adapter;
  private readonly store: LumiBandWorkspaceStore;
  private readonly pollIntervalMs: number;
  private readonly maxPolls: number;

  constructor(params: {
    adapter: SwApiV2Adapter;
    store: LumiBandWorkspaceStore;
    pollIntervalMs?: number;
    maxPolls?: number;
  }) {
    this.adapter = params.adapter;
    this.store = params.store;
    this.pollIntervalMs = params.pollIntervalMs
      ?? (params.adapter.adapterKind === 'fixture' ? 120 : 1100);
    this.maxPolls = params.maxPolls ?? 45;
  }

  private writingInput(
    input: WritingSubmissionBuilderInput,
    titleSnapshot: string,
    promptSnapshot: string,
    profile: ResolvedV2Profile,
  ): PreparedSubmission {
    const built = buildWritingSubmissionV2Payload({
      ...input,
      useExtendedProfile: profile === SW_API_EXTENDED_PROFILE_VALUE,
    });
    if (!built.ok) return { reason: built.reason };
    return {
      requests: [{ skill: 'writing', payload: built.data }],
      profile,
      sessionId: input.sessionId,
      metadata: {
        kind: 'writing_single',
        titleSnapshot,
        promptSnapshot,
        answerOrTranscriptPreview: input.answer.slice(0, 180),
        wordCountSnapshot: countWritingWords(input.answer),
        durationMsSnapshot: null,
        modeSnapshot: input.mode,
        moduleSnapshot: input.kind === 'task2' ? input.module
          : input.kind === 'gt_task1' ? 'general_training' : 'academic',
        taskSnapshot: input.kind === 'task2' ? 'task2' : 'task1',
      },
    };
  }

  submitSingleWriting(params: SubmissionContext & {
    promptSnapshot: string;
    builderInput: WritingSubmissionBuilderInput;
  }): Promise<PipelineExecutionOutcome> {
    return this.execute(params, () => this.writingInput(
      params.builderInput,
      params.titleSnapshot,
      params.promptSnapshot,
      params.builderInput.useExtendedProfile ? SW_API_EXTENDED_PROFILE_VALUE : this.adapter.getActiveProfile(),
    ));
  }

  submitFullWritingSession(params: SubmissionContext & {
    sessionId: string;
    module: WritingModule;
    mode: PracticeMode;
    task1Input: WritingSubmissionBuilderInput | null;
    task2Input: WritingSubmissionBuilderInput | null;
  }): Promise<PipelineExecutionOutcome> {
    return this.execute(params, () => {
      const prepare = (input: WritingSubmissionBuilderInput | null) => input?.answer.trim()
        ? this.writingInput(
            { ...input, sessionId: params.sessionId },
            params.titleSnapshot,
            input.prompt ?? '',
            SW_API_EXTENDED_PROFILE_VALUE,
          )
        : null;
      const first = prepare(params.task1Input);
      const second = prepare(params.task2Input);
      if (!first && !second) return { reason: 'Hãy viết ít nhất một phần thi trước khi nộp bài.' };
      if (first && 'reason' in first) return first;
      if (second && 'reason' in second) return second;
      if (!first || !second) return (first ?? second)!;
      return {
        requests: [...first.requests, ...second.requests],
        profile: first.profile,
        sessionId: params.sessionId,
        metadata: {
          kind: 'writing_full_composite',
          titleSnapshot: params.titleSnapshot,
          promptSnapshot: first.metadata.promptSnapshot + '\n---\n' + second.metadata.promptSnapshot,
          answerOrTranscriptPreview:
            'Task 1 (' + first.metadata.wordCountSnapshot + ' từ) + Task 2 (' + second.metadata.wordCountSnapshot + ' từ)',
          wordCountSnapshot: (first.metadata.wordCountSnapshot ?? 0) + (second.metadata.wordCountSnapshot ?? 0),
          durationMsSnapshot: null,
          modeSnapshot: params.mode,
          moduleSnapshot: params.module,
          taskSnapshot: 'full_writing',
        },
      };
    });
  }

  submitSpeaking(params: SubmissionContext & {
    promptSnapshot: string;
    totalDurationMsSnapshot: number | null;
    sessionId?: string;
    builderInput: SpeakingSubmissionBuilderInput;
  }): Promise<PipelineExecutionOutcome> {
    return this.execute(params, () => {
      const input = params.builderInput;
      const profile = input.useExtendedProfile ? SW_API_EXTENDED_PROFILE_VALUE : this.adapter.getActiveProfile();
      const built = buildSpeakingSubmissionV2Payload({
        ...input,
        useExtendedProfile: profile === SW_API_EXTENDED_PROFILE_VALUE,
      });
      if (!built.ok) return { reason: built.reason };
      return {
        requests: [{ skill: 'speaking', payload: built.data }],
        profile,
        sessionId: params.sessionId,
        metadata: {
          kind: input.task === 'speaking_full' ? 'speaking_full' : 'speaking_single',
          titleSnapshot: params.titleSnapshot,
          promptSnapshot: params.promptSnapshot,
          answerOrTranscriptPreview: input.parts.length + ' bản thu',
          wordCountSnapshot: null,
          durationMsSnapshot: params.totalDurationMsSnapshot,
          modeSnapshot: input.mode,
          moduleSnapshot: 'speaking',
          taskSnapshot: input.task,
        },
      };
    });
  }

  async resumePersistedPipeline(params: {
    ownerNamespace: string;
    pipeline: PersistedPipelineRecord;
    onProgress?: OrchestratorProgressCallback;
    signal?: AbortSignal;
    retryJobId?: string;
  }): Promise<PipelineExecutionOutcome> {
    return this.execute({
      ...params,
      titleSnapshot: params.pipeline.titleSnapshot,
      existingPipeline: params.pipeline,
      lockKey: params.pipeline.intent?.scope ?? params.pipeline.pipelineId,
    });
  }

  private createPipeline(params: SubmissionContext, prepared: Exclude<PreparedSubmission, { reason: string }>): PersistedPipelineRecord {
    const now = new Date().toISOString();
    const intent: SubmissionIntent = {
      schemaVersion: 1,
      scope: params.lockKey,
      sessionId: prepared.sessionId ?? createStrongUuid(),
      apiVersion: this.adapter.getContractVersion(),
      requests: structuredClone(prepared.requests),
    };
    const record: PersistedPipelineRecord = {
      ...prepared.metadata,
      intent,
      pipelineId: createStrongUuid(),
      ownerNamespace: params.ownerNamespace,
      apiProfile: prepared.profile,
      createdAtIso: now,
      updatedAtIso: now,
      provenance: this.adapter.adapterKind === 'fixture' ? 'synthetic_demo_attempt' : 'live_backend',
      steps: intent.requests.map((_, index) => ({
        stepKey: intent.requests.length === 1 ? 'primary' : index === 0 ? 'task1' : 'task2',
        submissionIdempotencyKey: createStrongUuid(),
        enqueueIdempotencyKey: createStrongUuid(),
        submissionId: null,
        assessmentId: null,
        jobId: null,
        jobState: 'submitting',
        pipelineStage: 'queued',
        reasonCode: null,
        errorMessageVi: null,
      })),
      compositeIdempotencyKey: intent.requests.length === 2 ? createStrongUuid() : null,
      compositeId: null,
      terminalResultIds: [],
    };
    return { ...record, intentSha256: pipelineIdentitySha256(record) };
  }

  private assertSession(epoch: number, signal?: AbortSignal): void {
    if (signal?.aborted || this.adapter.getAuthEpoch() !== epoch) {
      throw new PipelineStopped('Đã tạm dừng xử lý trên trang này',
        'Bài đã gửi vẫn có thể đang được máy chủ xử lý.',
        'Hãy kiểm tra Nhật ký bài nộp bằng tài khoản đã gửi bài.');
    }
  }

  private execute(
    params: SubmissionContext,
    prepare?: () => PreparedSubmission,
  ): Promise<PipelineExecutionOutcome> {
    const epoch = this.adapter.getAuthEpoch();
    return withOperationLock<PipelineExecutionOutcome>(
      JSON.stringify([params.ownerNamespace, params.lockKey]),
      async () => {
        let current: PersistedPipelineRecord | null = null;
        const materialized: CustomPracticeAssessmentV2Response[] = [];
        try {
          this.assertSession(epoch, params.signal);
          const saved = this.store.readPipelines(params.ownerNamespace);
          if (!saved.ok) throw this.storageBlocked(saved.messageVi);
          if (params.existingPipeline) {
            current = saved.records.find((record) => record.pipelineId === params.existingPipeline?.pipelineId) ?? null;
            if (!current || params.existingPipeline.ownerNamespace !== params.ownerNamespace
              || (current.intent && current.intent.scope !== params.lockKey)) {
              return failure(null, 'Không tìm thấy lượt nộp',
                'Lượt nộp này không thuộc phiên làm việc của bạn.',
                'Hãy mở lại Nhật ký bài nộp của tài khoản hiện tại.');
            }
          } else {
            current = saved.records.find((record) => record.intent?.scope === params.lockKey
              && record.terminalResultIds.length === 0
              && !record.steps.some((step) => step.jobState === 'cancelled'
                || (record.steps.every((candidate) => !candidate.submissionId)
                  && step.jobState === 'rejected' && step.reasonCode !== 'idempotency_conflict'))) ?? null;
          }
          if (!current) {
            const input = prepare?.();
            if (!input || 'reason' in input) return failure(null, 'Chưa thể nộp bài',
              input?.reason ?? 'Không tìm thấy bản nộp đã lưu.', 'Kiểm tra lại bài làm trước khi thử lại.');
            const latest = saved.records.find((record) => record.intent?.scope === params.lockKey);
            if (latest && !latest.steps.some((step) => step.jobState === 'cancelled') && latest.apiProfile === input.profile
              && JSON.stringify(latest.intent?.requests) === JSON.stringify(input.requests)) {
              current = latest;
            } else {
              current = this.createPipeline(params, input);
            }
          }
          if ((current.intent?.apiVersion ?? 'v2') !== this.adapter.getContractVersion()) {
            return failure(current, 'Lượt nộp thuộc cấu hình máy chủ trước',
              'Hãy mở lại ứng dụng với cấu hình máy chủ đã dùng lúc nộp bài.',
              'Mã của lượt nộp vẫn được giữ trên thiết bị.');
          }
          const progress = (record: PersistedPipelineRecord) => {
            this.assertSession(epoch, params.signal);
            const persisted = this.store.upsertPipeline(record);
            if (!persisted.ok) throw this.storageBlocked(persisted.messageVi);
            current = persisted.record;
            params.onProgress?.(structuredClone(persisted.record));
          };
          progress(current);
          if (params.retryJobId) {
            const index = current.steps.findIndex((step) => step.jobId === params.retryJobId);
            const step = current.steps[index];
            if (!step || (!step.retryIdempotencyKey && step.jobState !== 'deferred' && step.jobState !== 'failed')) {
              return failure(current, 'Chưa thể chấm lại', 'Lượt chấm đã đổi trạng thái.',
                'Tải lại Nhật ký bài nộp để kiểm tra.');
            }
            const idempotencyKey = step.retryIdempotencyKey ?? createStrongUuid();
            const staged = this.updateStep(current, index, { retryIdempotencyKey: idempotencyKey });
            progress(staged);
            const result = await this.adapter.retryJob({
              jobId: params.retryJobId,
              idempotencyKey,
              profileOverride: staged.apiProfile,
            });
            this.assertSession(epoch, params.signal);
            if (!result.ok) return failure(staged, result.error.userTitleVi,
              result.error.userMessageVi, result.error.recoveryHintVi);
            if (result.data.job_id !== step.jobId || result.data.assessment_id !== step.assessmentId) {
              return failure(staged, 'Mã tiến trình không khớp bài nộp',
                'Chưa thể xác minh phản hồi khi thử chấm lại.', 'Kiểm tra Nhật ký bài nộp.');
            }
            current = this.updateStep(staged, index, {
              retryIdempotencyKey: null,
              jobState: result.data.state,
              reasonCode: result.data.reason_code,
              pipelineStage: result.data.pipeline_stage,
            });
            progress(current);
          }
          for (let index = 0; index < current.steps.length; index++) {
            const request = current.intent?.requests[index];
            const step = current.steps[index];
            if (!request && (!step.jobId || !step.assessmentId)) {
              return failure(current, 'Chưa thể tiếp tục lượt nộp trước',
                'Thiết bị không có đủ dữ liệu để gửi lại đúng bản nộp.',
                'Kiểm tra Nhật ký bài nộp trước khi gửi lượt mới.');
            }
            const result = await this.driveSingleStep({
              pipeline: current,
              stepIndex: index,
              epochAtStart: epoch,
              createSubmissionFn: (idempotencyKey) => {
                const profileOverride = current!.apiProfile;
                if (!request) throw new Error('Submission snapshot missing');
                return request.skill === 'writing'
                  ? this.adapter.createWritingSubmission({ payload: structuredClone(request.payload), idempotencyKey, profileOverride })
                  : this.adapter.createSpeakingSubmission({ payload: structuredClone(request.payload), idempotencyKey, profileOverride });
              },
              onProgress: progress,
              signal: params.signal,
            });
            this.assertSession(epoch, params.signal);
            current = result.pipeline;
            if (!result.ok) {
              return { ...failure(current, result.titleVi, result.messageVi, result.hintVi), partialAssessments: materialized };
            }
            materialized.push(result.assessment);
          }
          let composite: WritingCompositeV2Response | null = null;
          if (current.kind === 'writing_full_composite' && materialized.length === 2
            && materialized.every((assessment) => assessment.overall_estimate !== null)) {
            const request = buildWritingCompositeV2Payload({
              task1AssessmentId: materialized[0].assessment_id,
              task2AssessmentId: materialized[1].assessment_id,
              sessionId: current.intent?.sessionId,
            });
            if (current.compositeState === 'rejected' || !request.ok || (!current.compositeId && (!current.intent || !current.compositeIdempotencyKey))) {
              return {
                ...failure(current, 'Chưa thể tổng hợp điểm Writing', 'Hai kết quả riêng vẫn có thể xem.',
                  'Hãy mở từng kết quả trong Nhật ký bài nộp.'),
                partialAssessments: materialized,
              };
            }
            if (!current.compositeId) {
              current = { ...current, compositeState: 'unknown_outcome' };
              progress(current);
            }
            const result = current.compositeId
              ? await this.adapter.getWritingComposite(current.compositeId)
              : await this.adapter.createWritingComposite({ payload: request.data, idempotencyKey: current.compositeIdempotencyKey! });
            this.assertSession(epoch, params.signal);
            if (!result.ok && result.error.code === 'idempotency_conflict') {
              current = { ...current, compositeState: 'rejected' };
              progress(current);
            }
            if (!result.ok) return {
              ...failure(current, 'Chưa thể tổng hợp điểm Writing',
                'Hai kết quả riêng vẫn có thể xem. ' + result.error.userMessageVi,
                'Hãy thử lại từ Nhật ký bài nộp.'),
              partialAssessments: materialized,
            };
            composite = result.data;
          }
          const completed = {
            ...current,
            compositeId: composite?.composite_id ?? null,
            compositeState: composite ? 'accepted' as const : 'unavailable' as const,
            terminalResultIds: materialized.map((assessment) => assessment.assessment_id),
            updatedAtIso: new Date().toISOString(),
          };
          progress(completed);
          return { ok: true, pipeline: completed, assessments: materialized, composite };
        } catch (error) {
          if (!(error instanceof PipelineStopped)) throw error;
          const stillOwner = epoch === this.adapter.getAuthEpoch();
          return {
            ...failure(stillOwner ? current : null, error.titleVi, error.messageVi, error.hintVi),
            partialAssessments: stillOwner ? materialized : [],
            storageBlocked: error.storageBlocked,
          };
        }
      },
      (reason) => failure(null, 'Chưa thể bắt đầu lượt nộp',
        reason === 'unsupported' ? SECURE_OPERATION_MESSAGE_VI : 'Một lượt nộp đang được xử lý ở thẻ khác.',
        reason === 'unsupported' ? 'Bản nháp của bạn vẫn ở trên thiết bị.' : 'Kiểm tra thẻ đang mở rồi thử lại.'),
    );
  }

  private storageBlocked(messageVi: string): PipelineStopped {
    return new PipelineStopped(
      'Chưa xác minh được trạng thái lưu',
      messageVi,
      'Sao lưu bài làm trước khi rời trang. Sau khi bộ nhớ khả dụng, bạn có thể thử lại.',
      true,
    );
  }

  private confirmedRejection(error: ClassifiedV2Error): boolean {
    return error.code === 'idempotency_conflict'
      || error.httpStatus === 400 || error.httpStatus === 413 || error.httpStatus === 422;
  }

  private updateStep(
    pipeline: PersistedPipelineRecord,
    stepIndex: number,
    patch: Partial<PersistedPipelineRecord['steps'][number]>,
  ): PersistedPipelineRecord {
    const nextSteps = pipeline.steps.map((s, idx) =>
      idx === stepIndex ? { ...s, ...patch } : s,
    );
    return {
      ...pipeline,
      steps: nextSteps,
      updatedAtIso: new Date().toISOString(),
    };
  }

  private async driveSingleStep(params: {
    epochAtStart: number;
    pipeline: PersistedPipelineRecord;
    stepIndex: number;
    createSubmissionFn: (
      idempotencyKey: string,
    ) => ReturnType<SwApiV2Adapter['createWritingSubmission']>;
    onProgress: (next: PersistedPipelineRecord) => void;
    signal?: AbortSignal;
  }): Promise<
    | {
        ok: true;
        pipeline: PersistedPipelineRecord;
        assessment: CustomPracticeAssessmentV2Response;
      }
    | {
        ok: false;
        pipeline: PersistedPipelineRecord;
        titleVi: string;
        messageVi: string;
        hintVi: string;
      }
  > {
    let cur = params.pipeline;
    let step = cur.steps[params.stepIndex];

    this.assertSession(params.epochAtStart, params.signal);
    if (step.jobState === 'rejected') {
      return { ok: false, pipeline: cur, titleVi: 'Lượt nộp cần được kiểm tra',
        messageVi: step.errorMessageVi ?? 'Máy chủ từ chối dữ liệu của lượt nộp này.',
        hintVi: 'Kiểm tra Nhật ký bài nộp trước khi tạo lượt nộp mới.' };
    }

    // 1. Create Submission if submissionId not yet recorded
    if (!step.submissionId) {
      cur = this.updateStep(cur, params.stepIndex, { jobState: 'unknown_outcome' });
      params.onProgress(cur);
      const subRes = await params.createSubmissionFn(
        step.submissionIdempotencyKey,
      );
      this.assertSession(params.epochAtStart, params.signal);
      if (!subRes.ok) {
        const rejected = this.confirmedRejection(subRes.error);
        cur = this.updateStep(cur, params.stepIndex, {
          jobState: rejected ? 'rejected' : 'unknown_outcome',
          reasonCode: subRes.error.code ?? null,
          errorMessageVi: subRes.error.userMessageVi,
        });
        params.onProgress(cur);
        return {
          ok: false,
          pipeline: cur,
          titleVi: subRes.error.userTitleVi,
          messageVi: subRes.error.userMessageVi,
          hintVi: subRes.error.recoveryHintVi,
        };
      }
      cur = this.updateStep(cur, params.stepIndex, {
        submissionId: subRes.data.submission_id,
      });
      step = cur.steps[params.stepIndex];
      params.onProgress(cur);
    }

    // 2. Enqueue Assessment (`POST /api/v2/assessments` with ONLY `{submission_id}`)
    if (!step.jobId || !step.assessmentId) {
      cur = this.updateStep(cur, params.stepIndex, { jobState: 'unknown_outcome' });
      params.onProgress(cur);
      const enqRes = await this.adapter.enqueueAssessment({
        submissionId: step.submissionId!,
        idempotencyKey: step.enqueueIdempotencyKey,
        profileOverride: cur.apiProfile,
      });
      this.assertSession(params.epochAtStart, params.signal);
      if (!enqRes.ok) {
        const conflict = enqRes.error.code === 'idempotency_conflict';
        cur = this.updateStep(cur, params.stepIndex, {
          jobState: conflict ? 'rejected' : 'unknown_outcome',
          reasonCode: enqRes.error.code ?? null,
          errorMessageVi: enqRes.error.userMessageVi,
        });
        params.onProgress(cur);
        return {
          ok: false,
          pipeline: cur,
          titleVi: enqRes.error.userTitleVi,
          messageVi: enqRes.error.userMessageVi,
          hintVi: enqRes.error.recoveryHintVi,
        };
      }
      cur = this.updateStep(cur, params.stepIndex, {
        assessmentId: enqRes.data.assessment_id,
        jobId: enqRes.data.job_id,
        jobState: enqRes.data.state,
      });
      params.onProgress(cur);
    }

    // 3. Poll Job to Terminal & Materialize Assessment
    return this.pollExistingJobToAssessment({
      epochAtStart: params.epochAtStart,
      pipeline: cur,
      stepIndex: params.stepIndex,
      onProgress: params.onProgress,
      signal: params.signal,
    });
  }

  private async pollExistingJobToAssessment(params: {
    epochAtStart: number;
    pipeline: PersistedPipelineRecord;
    stepIndex: number;
    onProgress: (next: PersistedPipelineRecord) => void;
    signal?: AbortSignal;
  }): Promise<
    | {
        ok: true;
        pipeline: PersistedPipelineRecord;
        assessment: CustomPracticeAssessmentV2Response;
      }
    | {
        ok: false;
        pipeline: PersistedPipelineRecord;
        titleVi: string;
        messageVi: string;
        hintVi: string;
      }
  > {
    let cur = params.pipeline;
    let step = cur.steps[params.stepIndex];

    for (let pollIdx = 0; pollIdx < this.maxPolls; pollIdx += 1) {
      if (params.signal?.aborted) {
        return {
          ok: false,
          pipeline: cur,
          titleVi: 'Đã tạm dừng theo dõi trên màn hình này',
          messageVi:
            'Tiến trình chấm trên máy chủ vẫn đang tiếp tục (rời trang không hủy bài đã gửi).',
          hintVi: 'Bạn có thể kiểm tra kết quả trong mục Nhật ký bài nộp.',
        };
      }
      if (this.adapter.getAuthEpoch() !== params.epochAtStart) {
        return {
          ok: false,
          pipeline: cur,
          titleVi: 'Phiên đăng nhập đã thay đổi',
          messageVi: 'Đã dừng nhận kết quả từ phiên tài khoản trước.',
          hintVi: 'Vui lòng kiểm tra trên đúng tài khoản đã nộp bài.',
        };
      }

      if (step.jobState === 'queued' || step.jobState === 'processing' || step.jobState === 'unknown_outcome') {
        if (pollIdx > 0 || this.adapter.adapterKind === 'fixture') {
          await sleepWithAbort(this.pollIntervalMs, params.signal);
        }
        this.assertSession(params.epochAtStart, params.signal);
        const jobRes = await this.adapter.getJobStatus(
          step.jobId!,
          cur.apiProfile,
        );
        this.assertSession(params.epochAtStart, params.signal);
        if (!jobRes.ok) {
          if (jobRes.error.retryable && pollIdx + 1 < this.maxPolls) {
            const backoffMs =
              (jobRes.error.retryAfterSeconds ?? 2) *
              (this.adapter.adapterKind === 'fixture' ? 80 : 1000);
            await sleepWithAbort(backoffMs, params.signal);
            continue;
          }
          cur = this.updateStep(cur, params.stepIndex, {
            jobState: 'unknown_outcome',
            errorMessageVi: jobRes.error.userMessageVi,
          });
          params.onProgress(cur);
          return {
            ok: false,
            pipeline: cur,
            titleVi: jobRes.error.userTitleVi,
            messageVi: jobRes.error.userMessageVi,
            hintVi: jobRes.error.recoveryHintVi,
          };
        }

        if (jobRes.data.job_id !== step.jobId || jobRes.data.assessment_id !== step.assessmentId) {
          return { ok: false, pipeline: cur, titleVi: 'Mã tiến trình không khớp bài nộp',
            messageVi: 'Chưa thể liên kết kết quả với bài nộp gốc.',
            hintVi: 'Hãy kiểm tra Nhật ký bài nộp.' };
        }
        cur = this.updateStep(cur, params.stepIndex, {
          jobState: jobRes.data.state,
          pipelineStage: jobRes.data.pipeline_stage,
          reasonCode: jobRes.data.reason_code,
        });
        step = cur.steps[params.stepIndex];
        params.onProgress(cur);

        if (step.jobState === 'queued' || step.jobState === 'processing') {
          continue;
        }
      }

      if (step.jobState === 'succeeded') {
        const assRes = await this.adapter.getAssessment(
          step.assessmentId!,
          cur.apiProfile,
        );
        this.assertSession(params.epochAtStart, params.signal);
        if (!assRes.ok) {
          if (
            assRes.error.category === 'result_not_ready' &&
            pollIdx + 1 < this.maxPolls
          ) {
            await sleepWithAbort(this.pollIntervalMs, params.signal);
            continue;
          }
          return {
            ok: false,
            pipeline: cur,
            titleVi: assRes.error.userTitleVi,
            messageVi: assRes.error.userMessageVi,
            hintVi: assRes.error.recoveryHintVi,
          };
        }
        if (assRes.data.assessment_id !== step.assessmentId
          || (step.submissionId && assRes.data.submission_id !== step.submissionId)) {
          return {
            ok: false,
            pipeline: cur,
            titleVi: 'Mã kết quả trả về không khớp bài nộp',
            messageVi:
              'Hệ thống đã chặn hiển thị do mã assessment_id không khớp với yêu cầu gốc.',
            hintVi: 'Tải lại từ Nhật ký bài nộp để đối chiếu.',
          };
        }
        return {
          ok: true,
          pipeline: cur,
          assessment: assRes.data as CustomPracticeAssessmentV2Response,
        };
      }

      if (step.reasonCode === 'quota_exhausted'
        && (step.jobState === 'failed' || step.jobState === 'deferred')) {
        return {
          ok: false,
          pipeline: cur,
          titleVi: 'Đã hết hạn mức chấm hiện tại',
          messageVi: 'Máy chủ đã lưu bài nộp. Lượt chấm chưa được gửi đi vì hạn mức đã hết.',
          hintVi: 'Mở Nhật ký bài nộp và thử chấm lại trên cùng bài khi hạn mức khả dụng.',
        };
      }

      if (step.jobState === 'deferred') {
        return {
          ok: false,
          pipeline: cur,
          titleVi: 'Bài nộp đang được tạm hoãn chờ lượt xử lý',
          messageVi: 'Máy chủ đã ghi nhận bài nộp và đang tạm xếp hàng chờ tài nguyên rảnh.',
          hintVi: 'Bạn có thể kiểm tra hoặc thử chấm lại trên cùng bài nộp trong Nhật ký.',
        };
      }

      if (step.jobState === 'cancelled') {
        return {
          ok: false,
          pipeline: cur,
          titleVi: 'Đã hủy tiến trình chấm trong hàng đợi',
          messageVi: 'Bài làm gốc của bạn vẫn được giữ an toàn trên trình duyệt.',
          hintVi: 'Bạn có thể chỉnh sửa tiếp và gửi lượt nộp mới bất cứ lúc nào.',
        };
      }

      // Failed
      const postDispatch =
        step.reasonCode === 'provider_timeout_post_dispatch';
      return {
        ok: false,
        pipeline: cur,
        titleVi: 'Tiến trình chấm chưa thể hoàn tất',
        messageVi: postDispatch
          ? 'Kết nối tới trợ lý chấm bị ngắt sau khi gửi yêu cầu nên hệ thống khóa tự động thử lại để bảo vệ hạn mức miễn phí.'
          : 'Máy chủ gặp lỗi trong lúc chấm bài nộp này. Bản nháp gốc của bạn vẫn an toàn.',
        hintVi: postDispatch
          ? 'Kiểm tra Nhật ký bài nộp hoặc gửi lượt mới nếu cần.'
          : 'Bấm Thử chấm lại để chạy lại tiến trình trên cùng bài nộp.',
      };
    }

    return {
      ok: false,
      pipeline: cur,
      titleVi: 'Quá thời gian chờ kết quả chấm',
      messageVi:
        'Máy chủ vẫn đang xử lý lâu hơn dự kiến. Bài nộp đã được lưu mã tiến trình.',
      hintVi: 'Bạn có thể kiểm tra lại bất cứ lúc nào trong Nhật ký bài nộp.',
    };
  }
}
