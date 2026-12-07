/**
 * Immutable context-bound, single-flight, bounded job & result polling controller.
 *
 * Remediates FE-002 & INT-001:
 * - Binds every request, timer, AbortController, job update, and materialized assessment
 *   immutably to { generation, sessionUserId, submissionId, jobId, assessmentId, task, mode, promptId, rawPrompt, rawAnswer }.
 * - Guarantees at most one in-flight request per active generation (zero overlapping poll loops).
 * - Immediately aborts in-flight requests and cancels timers on context switch, route exit, unmount, or logout.
 * - Rejects out-of-order responses, stale user sessions, and mismatched assessment_id / submission_id payloads.
 * - Honors server retry_after_seconds and HTTP Retry-After headers without 350ms spin-loops.
 * - Separates terminal job 'succeeded' from result materialization so transient 409 result_not_ready recovers cleanly.
 * - Distinguishes parked deferred configuration holds from bounded provider_rate_limited backoff.
 * - Pauses timer polling while offline and resumes on browser reconnect.
 */

import type { SwApiV1Client } from '@/lib/api-client';
import {
  type AssessmentResponse,
  type ClassifiedApiError,
  type JobStatusResponse,
  type PracticeMode,
  classifyJobPollDirective,
} from '@/lib/contracts';

export interface AssessmentContextInput {
  readonly sessionUserId: string;
  readonly submissionId: string;
  readonly jobId: string;
  readonly assessmentId: string;
  readonly task: 'task1' | 'task2';
  readonly mode: PracticeMode;
  readonly promptId: string;
  readonly rawPrompt: string;
  readonly rawAnswer: string;
  readonly missingVisualChartEvidence?: boolean;
}

export interface BoundAssessmentContext extends AssessmentContextInput {
  readonly generation: number;
}

export interface JobUpdateMeta {
  readonly parkedHold: boolean;
  readonly nextPollDelayMs: number | null;
}

export interface AssessmentPollControllerOptions {
  readonly minPollIntervalMs?: number;
  readonly maxActivePolls?: number;
  readonly maxTransientRetries?: number;
  readonly maxResultNotReadyRetries?: number;
  readonly maxDeferredRateLimitPolls?: number;
  readonly getCurrentSessionUserId?: () => string;
  readonly isOnline?: () => boolean;
  readonly subscribeOnline?: (listener: () => void) => () => void;
  readonly onJobUpdate: (
    ctx: BoundAssessmentContext,
    job: JobStatusResponse,
    meta: JobUpdateMeta,
  ) => void;
  readonly onResultReady: (
    ctx: BoundAssessmentContext,
    assessment: AssessmentResponse,
  ) => void;
  readonly onError: (
    ctx: BoundAssessmentContext,
    error: ClassifiedApiError,
  ) => void;
  readonly onTransientWarning?: (
    ctx: BoundAssessmentContext,
    error: ClassifiedApiError,
    nextRetryDelayMs: number | null,
  ) => void;
  readonly onAuthInvalidated?: (
    ctx: BoundAssessmentContext,
    error: ClassifiedApiError,
  ) => void;
}

type PollClientSlice = Pick<
  SwApiV1Client,
  'getJobStatus' | 'getAssessmentResult'
>;

export class AssessmentPollController {
  private readonly minPollIntervalMs: number;
  private readonly maxActivePolls: number;
  private readonly maxTransientRetries: number;
  private readonly maxResultNotReadyRetries: number;
  private readonly maxDeferredRateLimitPolls: number;
  private readonly getCurrentSessionUserId?: () => string;
  private readonly isOnline: () => boolean;
  private readonly subscribeOnline: (listener: () => void) => () => void;
  private readonly onJobUpdate: AssessmentPollControllerOptions['onJobUpdate'];
  private readonly onResultReady: AssessmentPollControllerOptions['onResultReady'];
  private readonly onError: AssessmentPollControllerOptions['onError'];
  private readonly onTransientWarning?: AssessmentPollControllerOptions['onTransientWarning'];
  private readonly onAuthInvalidated?: AssessmentPollControllerOptions['onAuthInvalidated'];

  private generation = 0;
  private activeContext: BoundAssessmentContext | null = null;
  private activeClient: PollClientSlice | null = null;
  private activeAbort: AbortController | null = null;
  private timerId: ReturnType<typeof setTimeout> | null = null;
  private unsubscribeOnline: (() => void) | null = null;
  private inFlight = false;
  private phase: 'status' | 'result' | 'stopped' = 'stopped';

  private requestSeq = 0;
  private latestAppliedSeq = 0;
  private activePollCount = 0;
  private transientRetryCount = 0;
  private resultNotReadyCount = 0;
  private deferredRateLimitCount = 0;

  constructor(options: AssessmentPollControllerOptions) {
    this.minPollIntervalMs = Math.max(50, options.minPollIntervalMs ?? 1500);
    this.maxActivePolls = Math.max(1, options.maxActivePolls ?? 90);
    this.maxTransientRetries = Math.max(1, options.maxTransientRetries ?? 5);
    this.maxResultNotReadyRetries = Math.max(
      1,
      options.maxResultNotReadyRetries ?? 6,
    );
    this.maxDeferredRateLimitPolls = Math.max(
      0,
      options.maxDeferredRateLimitPolls ?? 3,
    );
    this.getCurrentSessionUserId = options.getCurrentSessionUserId;
    this.isOnline =
      options.isOnline ??
      (() => (typeof navigator === 'undefined' ? true : navigator.onLine !== false));
    this.subscribeOnline =
      options.subscribeOnline ??
      ((listener: () => void) => {
        if (typeof window === 'undefined') return () => {};
        window.addEventListener('online', listener);
        return () => window.removeEventListener('online', listener);
      });
    this.onJobUpdate = options.onJobUpdate;
    this.onResultReady = options.onResultReady;
    this.onError = options.onError;
    this.onTransientWarning = options.onTransientWarning;
    this.onAuthInvalidated = options.onAuthInvalidated;
  }

  get currentGeneration(): number {
    return this.generation;
  }

  get currentContext(): BoundAssessmentContext | null {
    return this.activeContext;
  }

  cancelActive(): void {
    this.generation += 1;
    this.phase = 'stopped';
    this.inFlight = false;
    this.activeContext = null;
    this.activeClient = null;
    this.clearScheduledWork();
  }

  private clearScheduledWork(): void {
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    if (this.unsubscribeOnline !== null) {
      this.unsubscribeOnline();
      this.unsubscribeOnline = null;
    }
    if (this.activeAbort !== null) {
      this.activeAbort.abort();
      this.activeAbort = null;
    }
  }

  start(params: {
    client: PollClientSlice;
    context: AssessmentContextInput;
  }): number {
    this.clearScheduledWork();
    this.generation += 1;
    const frozenContext: BoundAssessmentContext = Object.freeze({
      ...params.context,
      generation: this.generation,
    });
    this.activeContext = frozenContext;
    this.activeClient = params.client;
    this.inFlight = false;
    this.phase = 'status';
    this.requestSeq = 0;
    this.latestAppliedSeq = 0;
    this.activePollCount = 0;
    this.transientRetryCount = 0;
    this.resultNotReadyCount = 0;
    this.deferredRateLimitCount = 0;

    void this.executeStep(frozenContext);
    return frozenContext.generation;
  }

  /**
   * Deliberate manual refresh or deferred retry within the exact same bound context.
   * Resets transient / parked hold counters for one deliberate user-triggered check.
   */
  triggerManualCheck(): void {
    const ctx = this.activeContext;
    if (!ctx || !this.isContextStillValid(ctx) || this.inFlight) {
      return;
    }
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    if (this.unsubscribeOnline !== null) {
      this.unsubscribeOnline();
      this.unsubscribeOnline = null;
    }
    if (this.phase === 'stopped') {
      this.phase = 'status';
    }
    this.transientRetryCount = 0;
    void this.executeStep(ctx);
  }

  private isContextStillValid(ctx: BoundAssessmentContext): boolean {
    if (ctx.generation !== this.generation || this.activeContext !== ctx) {
      return false;
    }
    if (
      this.getCurrentSessionUserId &&
      this.getCurrentSessionUserId() !== ctx.sessionUserId
    ) {
      return false;
    }
    return true;
  }

  private scheduleNext(ctx: BoundAssessmentContext, delayMs: number): void {
    if (!this.isContextStillValid(ctx)) return;
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    const clampedDelay = Math.max(50, delayMs);
    this.timerId = setTimeout(() => {
      this.timerId = null;
      if (!this.isContextStillValid(ctx)) return;
      void this.executeStep(ctx);
    }, clampedDelay);
  }

  private waitForOnlineReconnect(
    ctx: BoundAssessmentContext,
    error: ClassifiedApiError,
  ): void {
    if (!this.isContextStillValid(ctx)) return;
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    if (this.unsubscribeOnline !== null) {
      this.unsubscribeOnline();
      this.unsubscribeOnline = null;
    }
    this.onTransientWarning?.(ctx, error, null);
    this.unsubscribeOnline = this.subscribeOnline(() => {
      if (this.unsubscribeOnline !== null) {
        this.unsubscribeOnline();
        this.unsubscribeOnline = null;
      }
      if (!this.isContextStillValid(ctx) || this.inFlight) return;
      void this.executeStep(ctx);
    });
  }

  private computeTransientBackoffMs(
    error: ClassifiedApiError,
    attemptOneBased: number,
  ): number {
    if (
      typeof error.retryAfterSeconds === 'number' &&
      Number.isFinite(error.retryAfterSeconds) &&
      error.retryAfterSeconds >= 0
    ) {
      return Math.max(this.minPollIntervalMs, error.retryAfterSeconds * 1000);
    }
    const exp = Math.min(4, Math.max(0, attemptOneBased - 1));
    return this.minPollIntervalMs * 2 ** exp;
  }

  private handleRequestFailure(
    ctx: BoundAssessmentContext,
    error: ClassifiedApiError,
  ): void {
    if (!this.isContextStillValid(ctx)) return;

    // 401 -> immediate stop + auth invalidation
    if (error.category === 'unauthorized' || error.httpStatus === 401) {
      this.phase = 'stopped';
      this.clearScheduledWork();
      this.onAuthInvalidated?.(ctx, error);
      this.onError(ctx, error);
      return;
    }

    // 403 / 404 / validation / contract / conflict -> non-retryable immediate stop
    if (
      error.category === 'forbidden' ||
      error.httpStatus === 403 ||
      error.category === 'not_found' ||
      error.category === 'validation_error' ||
      error.category === 'contract_violation' ||
      error.category === 'conflict' ||
      error.category === 'capability_blocked'
    ) {
      this.phase = 'stopped';
      this.clearScheduledWork();
      this.onError(ctx, error);
      return;
    }

    // Transient 409 result_not_ready during result fetch phase
    if (this.phase === 'result' && error.category === 'result_not_ready') {
      this.resultNotReadyCount += 1;
      if (this.resultNotReadyCount > this.maxResultNotReadyRetries) {
        this.phase = 'stopped';
        this.clearScheduledWork();
        this.onError(ctx, error);
        return;
      }
      const delayMs = this.computeTransientBackoffMs(
        error,
        this.resultNotReadyCount,
      );
      this.onTransientWarning?.(ctx, error, delayMs);
      this.scheduleNext(ctx, delayMs);
      return;
    }

    // Offline -> pause timer loop until browser fires 'online'
    if (
      error.category === 'network_unreachable' &&
      !this.isOnline()
    ) {
      this.transientRetryCount += 1;
      if (this.transientRetryCount > this.maxTransientRetries) {
        this.phase = 'stopped';
        this.clearScheduledWork();
        this.onError(ctx, error);
        return;
      }
      this.waitForOnlineReconnect(ctx, error);
      return;
    }

    // Transient 429 / 5xx / online network blip -> bounded backoff
    if (
      error.retryable ||
      error.category === 'rate_limited' ||
      error.category === 'provider_unavailable' ||
      error.category === 'server_error' ||
      error.category === 'network_unreachable'
    ) {
      this.transientRetryCount += 1;
      if (this.transientRetryCount > this.maxTransientRetries) {
        this.phase = 'stopped';
        this.clearScheduledWork();
        this.onError(ctx, error);
        return;
      }
      const delayMs = this.computeTransientBackoffMs(
        error,
        this.transientRetryCount,
      );
      this.onTransientWarning?.(ctx, error, delayMs);
      this.scheduleNext(ctx, delayMs);
      return;
    }

    this.phase = 'stopped';
    this.clearScheduledWork();
    this.onError(ctx, error);
  }

  private async executeStep(ctx: BoundAssessmentContext): Promise<void> {
    if (!this.isContextStillValid(ctx) || this.inFlight || !this.activeClient) {
      return;
    }
    const client = this.activeClient;
    const seq = ++this.requestSeq;
    const abort = new AbortController();
    this.activeAbort = abort;
    this.inFlight = true;

    try {
      if (this.phase === 'result') {
        await this.runResultFetch(ctx, client, seq, abort.signal);
      } else if (this.phase === 'status') {
        await this.runStatusPoll(ctx, client, seq, abort.signal);
      }
    } finally {
      if (this.activeContext === ctx && ctx.generation === this.generation) {
        this.inFlight = false;
        if (this.activeAbort === abort) {
          this.activeAbort = null;
        }
      }
    }
  }

  private async runStatusPoll(
    ctx: BoundAssessmentContext,
    client: PollClientSlice,
    seq: number,
    signal: AbortSignal,
  ): Promise<void> {
    const jobRes = await client.getJobStatus(ctx.jobId, signal);
    if (
      signal.aborted ||
      !this.isContextStillValid(ctx) ||
      seq < this.latestAppliedSeq
    ) {
      return;
    }
    this.latestAppliedSeq = seq;

    if (!jobRes.ok) {
      this.handleRequestFailure(ctx, jobRes.error);
      return;
    }

    const job = jobRes.data;
    if (job.job_id !== ctx.jobId || job.assessment_id !== ctx.assessmentId) {
      this.phase = 'stopped';
      this.clearScheduledWork();
      this.onError(ctx, {
        category: 'contract_violation',
        httpStatus: 200,
        code: 'job_context_mismatch',
        message: `Job response (${job.job_id}/${job.assessment_id}) did not match expected context (${ctx.jobId}/${ctx.assessmentId}).`,
        retryable: false,
        requestId: null,
        retryAfterSeconds: null,
        details: [],
      });
      return;
    }

    // Reset transient error counter on healthy 200 status response
    this.transientRetryCount = 0;

    const directive = classifyJobPollDirective(job, this.minPollIntervalMs);

    if (directive.kind === 'poll_active') {
      this.activePollCount += 1;
      if (this.activePollCount >= this.maxActivePolls) {
        this.phase = 'stopped';
        this.onJobUpdate(ctx, job, {
          parkedHold: true,
          nextPollDelayMs: null,
        });
        this.onError(ctx, {
          category: 'provider_unavailable',
          httpStatus: null,
          code: 'poll_budget_exhausted',
          message: 'Automatic status polling budget reached; use manual refresh to check again.',
          retryable: true,
          requestId: null,
          retryAfterSeconds: null,
          details: [],
        });
        return;
      }
      this.onJobUpdate(ctx, job, {
        parkedHold: false,
        nextPollDelayMs: directive.delayMs,
      });
      this.scheduleNext(ctx, directive.delayMs);
      return;
    }

    if (directive.kind === 'backoff_rate_limited') {
      if (this.deferredRateLimitCount >= this.maxDeferredRateLimitPolls) {
        this.phase = 'stopped';
        this.onJobUpdate(ctx, job, {
          parkedHold: true,
          nextPollDelayMs: null,
        });
        return;
      }
      this.deferredRateLimitCount += 1;
      this.onJobUpdate(ctx, job, {
        parkedHold: false,
        nextPollDelayMs: directive.delayMs,
      });
      this.scheduleNext(ctx, directive.delayMs);
      return;
    }

    if (directive.kind === 'parked_config_hold') {
      this.phase = 'stopped';
      this.onJobUpdate(ctx, job, {
        parkedHold: true,
        nextPollDelayMs: null,
      });
      return;
    }

    if (directive.kind === 'terminal_stop') {
      this.phase = 'stopped';
      this.onJobUpdate(ctx, job, {
        parkedHold: false,
        nextPollDelayMs: null,
      });
      return;
    }

    // directive.kind === 'fetch_result' (job.state === 'succeeded')
    this.onJobUpdate(ctx, job, {
      parkedHold: false,
      nextPollDelayMs: null,
    });
    this.phase = 'result';
    await this.runResultFetch(ctx, client, seq, signal);
  }

  private async runResultFetch(
    ctx: BoundAssessmentContext,
    client: PollClientSlice,
    seq: number,
    signal: AbortSignal,
  ): Promise<void> {
    const assRes = await client.getAssessmentResult(ctx.assessmentId, { signal });
    if (
      signal.aborted ||
      !this.isContextStillValid(ctx) ||
      seq < this.latestAppliedSeq
    ) {
      return;
    }
    this.latestAppliedSeq = seq;

    if (!assRes.ok) {
      this.handleRequestFailure(ctx, assRes.error);
      return;
    }

    const ass = assRes.data;
    if (
      ass.assessment_id !== ctx.assessmentId ||
      ass.submission_id !== ctx.submissionId
    ) {
      this.phase = 'stopped';
      this.clearScheduledWork();
      this.onError(ctx, {
        category: 'contract_violation',
        httpStatus: 200,
        code: 'assessment_context_mismatch',
        message: `Assessment response (${ass.assessment_id}/${ass.submission_id}) did not match expected context (${ctx.assessmentId}/${ctx.submissionId}).`,
        retryable: false,
        requestId: null,
        retryAfterSeconds: null,
        details: [],
      });
      return;
    }

    this.phase = 'stopped';
    this.clearScheduledWork();
    this.onResultReady(ctx, ass);
  }
}
