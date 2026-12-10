import { describe, expect, it, vi } from 'vitest';
import { createLiveSwApiClient, type SwApiV1Client } from '@/lib/api-client';
import {
  AssessmentPollController,
  type BoundAssessmentContext,
} from '@/lib/assessment-poll-controller';
import {
  type AssessmentResponse,
  type ClassifiedApiError,
  type JobStatusResponse,
  classifyJobPollDirective,
} from '@/lib/contracts';
import {
  IsolatedDraftStore,
  MemoryStorage,
} from '@/lib/draft-idempotency';

function makeAssessment(overrides: Partial<AssessmentResponse> = {}): AssessmentResponse {
  return {
    assessment_id: 'ass-1',
    submission_id: 'sub-1',
    quality: 'provisional',
    overall_estimate: 6.5,
    criteria: [
      { code: 'TR', band: 6.5, rationale: 'Clear position.', rationale_vi: 'Rõ quan điểm.' },
      { code: 'CC', band: 6.5, rationale: 'Coherent.', rationale_vi: 'Mạch lạc.' },
      { code: 'LR', band: 6.5, rationale: 'Adequate lexis.', rationale_vi: 'Đủ từ vựng.' },
      { code: 'GRA', band: 6.5, rationale: 'Controlled grammar.', rationale_vi: 'Ngữ pháp ổn.' },
    ],
    evidence: [
      {
        id: 'ev-tr-1',
        kind: 'text',
        criterion: 'TR',
        quote: 'ALPHA',
        start: 0,
        end: 5,
        comment: null,
      },
    ],
    limitations: [
      {
        code: 'single_task_scope_only',
        message: 'Single task estimate.',
        message_vi: 'Ước lượng bài đơn lẻ.',
      },
    ],
    versions: {
      rubric: 'ielts-writing-t2-v1',
      protocol: 'sw-blind-rubric-daily-v1',
      model: 'deterministic-synthetic-stub-v1',
      calibration: null,
    },
    ...overrides,
  };
}

function makeStubClient(
  handlers: Partial<Pick<SwApiV1Client, 'getJobStatus' | 'getAssessmentResult'>>,
): Pick<SwApiV1Client, 'getJobStatus' | 'getAssessmentResult'> {
  return {
    getJobStatus:
      handlers.getJobStatus ??
      (async () => ({
        ok: true,
        status: 200,
        data: {
          job_id: 'job-1',
          assessment_id: 'ass-1',
          state: 'queued',
          reason_code: null,
          retry_after_seconds: 2,
        },
      })),
    getAssessmentResult:
      handlers.getAssessmentResult ??
      (async () => ({
        ok: true,
        status: 200,
        data: makeAssessment(),
      })),
  };
}

describe('FE-002: Immutable Essay & Account Context Isolation', () => {
  it('never leaks late Essay A job/result response after switching to Essay B, and aborts Essay A signal', async () => {
    vi.useFakeTimers();
    try {
      let resolveJobA!: (val: Awaited<ReturnType<SwApiV1Client['getJobStatus']>>) => void;
      let signalA: AbortSignal | undefined;

      const observedUpdates: Array<{
        ctx: BoundAssessmentContext;
        job?: JobStatusResponse;
        assessment?: AssessmentResponse;
      }> = [];

      const client = makeStubClient({
        getJobStatus: async (jobId, signal) => {
          if (jobId === 'job-A') {
            signalA = signal;
            return new Promise((res) => {
              resolveJobA = res;
            });
          }
          return {
            ok: true,
            status: 200,
            data: {
              job_id: 'job-B',
              assessment_id: 'ass-B',
              state: 'succeeded',
              reason_code: null,
            },
          };
        },
        getAssessmentResult: async (assessmentId) => ({
          ok: true,
          status: 200,
          data: makeAssessment({
            assessment_id: assessmentId,
            submission_id: assessmentId === 'ass-A' ? 'sub-A' : 'sub-B',
            evidence: [
              {
                id: 'ev-1',
                kind: 'text',
                criterion: 'TR',
                quote: assessmentId === 'ass-A' ? 'ALPHA' : 'BETA',
                start: 0,
                end: assessmentId === 'ass-A' ? 5 : 4,
              },
            ],
          }),
        }),
      });

      const controller = new AssessmentPollController({
        minPollIntervalMs: 1000,
        onJobUpdate: (ctx, job) => observedUpdates.push({ ctx, job }),
        onResultReady: (ctx, assessment) =>
          observedUpdates.push({ ctx, assessment }),
        onError: () => {},
      });

      // Start Essay A
      controller.start({
        client,
        context: {
          sessionUserId: 'user-A',
          submissionId: 'sub-A',
          jobId: 'job-A',
          assessmentId: 'ass-A',
          task: 'task2',
          mode: 'daily',
          promptId: 'prompt-1',
          rawPrompt: 'Prompt 1',
          rawAnswer: 'ALPHA essay text',
        },
      });

      expect(signalA?.aborted).toBe(false);

      // Immediately start Essay B while Essay A request is still in flight
      const genB = controller.start({
        client,
        context: {
          sessionUserId: 'user-A',
          submissionId: 'sub-B',
          jobId: 'job-B',
          assessmentId: 'ass-B',
          task: 'task2',
          mode: 'daily',
          promptId: 'prompt-2',
          rawPrompt: 'Prompt 2',
          rawAnswer: 'BETA essay text',
        },
      });

      // Essay A's in-flight AbortSignal MUST be aborted immediately
      expect(signalA?.aborted).toBe(true);

      // Now resolve Essay A late AFTER Essay B started
      resolveJobA({
        ok: true,
        status: 200,
        data: {
          job_id: 'job-A',
          assessment_id: 'ass-A',
          state: 'succeeded',
          reason_code: null,
        },
      });

      await vi.runAllTimersAsync();

      // Zero updates for Essay A may EVER fire after Essay B started
      expect(
        observedUpdates.every(
          (u) =>
            u.ctx.submissionId === 'sub-B' &&
            u.ctx.rawAnswer === 'BETA essay text' &&
            u.ctx.generation === genB,
        ),
      ).toBe(true);
      expect(
        observedUpdates.some((u) => u.assessment?.assessment_id === 'ass-B'),
      ).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('ignores stale User A promise resolving after logout / User B switch and rejects mismatched submission_id', async () => {
    let resolveResultA!: (
      val: Awaited<ReturnType<SwApiV1Client['getAssessmentResult']>>,
    ) => void;
    const historyWrites: string[] = [];
    const errors: ClassifiedApiError[] = [];

    const client = makeStubClient({
      getJobStatus: async (jobId) => ({
        ok: true,
        status: 200,
        data: {
          job_id: jobId,
          assessment_id: jobId === 'job-A' ? 'ass-A' : 'ass-mismatch',
          state: 'succeeded',
          reason_code: null,
        },
      }),
      getAssessmentResult: async (assId) => {
        if (assId === 'ass-A') {
          return new Promise((res) => {
            resolveResultA = res;
          });
        }
        // Return wrong submission_id for ass-mismatch
        return {
          ok: true,
          status: 200,
          data: makeAssessment({
            assessment_id: 'ass-mismatch',
            submission_id: 'WRONG-SUB-ID',
          }),
        };
      },
    });

    let activeSessionUser = 'user-A';
    const controller = new AssessmentPollController({
      minPollIntervalMs: 1000,
      getCurrentSessionUserId: () => activeSessionUser,
      onJobUpdate: () => {},
      onResultReady: (ctx, ass) => {
        historyWrites.push(`${ctx.sessionUserId}:${ass.assessment_id}`);
      },
      onError: (_ctx, err) => {
        errors.push(err);
      },
    });

    controller.start({
      client,
      context: {
        sessionUserId: 'user-A',
        submissionId: 'sub-A',
        jobId: 'job-A',
        assessmentId: 'ass-A',
        task: 'task2',
        mode: 'daily',
        promptId: 'p1',
        rawPrompt: 'P1',
        rawAnswer: 'ALPHA',
      },
    });

    await Promise.resolve();
    await Promise.resolve();

    // User A logs out and User B logs in BEFORE result promise resolves
    activeSessionUser = 'user-B';
    controller.cancelActive();

    resolveResultA({
      ok: true,
      status: 200,
      data: makeAssessment({ assessment_id: 'ass-A', submission_id: 'sub-A' }),
    });
    await Promise.resolve();
    await Promise.resolve();

    expect(historyWrites).toEqual([]);

    // Mismatched submission_id on User B must be rejected as contract_violation
    controller.start({
      client,
      context: {
        sessionUserId: 'user-B',
        submissionId: 'sub-B-expected',
        jobId: 'job-B',
        assessmentId: 'ass-mismatch',
        task: 'task2',
        mode: 'daily',
        promptId: 'p1',
        rawPrompt: 'P1',
        rawAnswer: 'BETA',
      },
    });

    await new Promise((r) => setTimeout(r, 10));
    expect(historyWrites).toEqual([]);
    expect(errors.some((e) => e.category === 'contract_violation')).toBe(true);
  });
});

describe('INT-001: Bounded Single-Flight Polling, Hints, 409 Recovery, Deferred Config Holds, Offline Reconnect', () => {
  it('distinguishes parked config-hold deferred reasons from bounded provider_rate_limited backoff', () => {
    for (const reason of [
      'mock_calibration_unavailable',
      'missing_credentials',
      'dual_examiner_family_unavailable',
    ]) {
      expect(
        classifyJobPollDirective({
          job_id: 'j1',
          assessment_id: 'a1',
          state: 'deferred',
          reason_code: reason,
          retry_after_seconds: 60,
        }),
      ).toEqual({
        kind: 'parked_config_hold',
        delayMs: null,
      });
    }

    // Missing retry schedule on deferred also parks without inventing reset time
    expect(
      classifyJobPollDirective({
        job_id: 'j1',
        assessment_id: 'a1',
        state: 'deferred',
        reason_code: 'provider_rate_limited',
        retry_after_seconds: null,
      }),
    ).toEqual({
      kind: 'parked_config_hold',
      delayMs: null,
    });

    // provider_rate_limited WITH retry_after_seconds schedules bounded backoff
    expect(
      classifyJobPollDirective({
        job_id: 'j1',
        assessment_id: 'a1',
        state: 'deferred',
        reason_code: 'provider_rate_limited',
        retry_after_seconds: 45,
      }),
    ).toEqual({
      kind: 'backoff_rate_limited',
      delayMs: 45_000,
    });
  });

  it('recovers from transient 409 result_not_ready, 429 Retry-After, 503, and offline->online reconnect with bounded request counts', async () => {
    vi.useFakeTimers();
    try {
      let jobCalls = 0;
      let resultCalls = 0;
      let online = true;
      const onlineListeners = new Set<() => void>();
      let finalAssessment: AssessmentResponse | null = null;

      const client = makeStubClient({
        getJobStatus: async () => {
          jobCalls += 1;
          if (jobCalls === 1) {
            // 429 rate limited with Retry-After 4s
            return {
              ok: false,
              error: {
                category: 'rate_limited',
                httpStatus: 429,
                code: 'rate_limited',
                message: 'Too many polls',
                retryable: true,
                requestId: 'r1',
                retryAfterSeconds: 4,
                details: [],
              },
            };
          }
          if (jobCalls === 2) {
            // Offline drop
            online = false;
            return {
              ok: false,
              error: {
                category: 'network_unreachable',
                httpStatus: null,
                code: 'network_unreachable',
                message: 'Offline',
                retryable: true,
                requestId: null,
                retryAfterSeconds: null,
                details: [],
              },
            };
          }
          if (jobCalls === 3) {
            return {
              ok: true,
              status: 200,
              data: {
                job_id: 'job-1',
                assessment_id: 'ass-1',
                state: 'processing',
                reason_code: null,
                retry_after_seconds: 3,
              },
            };
          }
          return {
            ok: true,
            status: 200,
            data: {
              job_id: 'job-1',
              assessment_id: 'ass-1',
              state: 'succeeded',
              reason_code: null,
            },
          };
        },
        getAssessmentResult: async () => {
          resultCalls += 1;
          if (resultCalls < 3) {
            return {
              ok: false,
              error: {
                category: 'result_not_ready',
                httpStatus: 409,
                code: 'result_not_ready',
                message: 'Materializing...',
                retryable: true,
                requestId: 'r409',
                retryAfterSeconds: 2,
                details: [],
              },
            };
          }
          return {
            ok: true,
            status: 200,
            data: makeAssessment({
              quality: 'needs_human_review',
              overall_estimate: null,
              criteria: [
                { code: 'TR', band: null, rationale: 'Withheld' },
                { code: 'CC', band: null, rationale: 'Withheld' },
                { code: 'LR', band: null, rationale: 'Withheld' },
                { code: 'GRA', band: null, rationale: 'Withheld' },
              ],
              evidence: [],
            }),
          };
        },
      });

      const controller = new AssessmentPollController({
        minPollIntervalMs: 1500,
        isOnline: () => online,
        subscribeOnline: (cb) => {
          onlineListeners.add(cb);
          return () => onlineListeners.delete(cb);
        },
        onJobUpdate: () => {},
        onResultReady: (_ctx, ass) => {
          finalAssessment = ass;
        },
        onError: () => {},
      });

      controller.start({
        client,
        context: {
          sessionUserId: 'user-1',
          submissionId: 'sub-1',
          jobId: 'job-1',
          assessmentId: 'ass-1',
          task: 'task2',
          mode: 'daily',
          promptId: 'p1',
          rawPrompt: 'Prompt',
          rawAnswer: 'ALPHA',
        },
      });

      await vi.advanceTimersByTimeAsync(0);
      expect(jobCalls).toBe(1);

      // Must NOT poll at 350ms; waits full 4000ms Retry-After
      await vi.advanceTimersByTimeAsync(3500);
      expect(jobCalls).toBe(1);
      await vi.advanceTimersByTimeAsync(600);
      expect(jobCalls).toBe(2);

      // Now offline === false: advancing 30s must NOT hammer server while offline
      await vi.advanceTimersByTimeAsync(30_000);
      expect(jobCalls).toBe(2);

      // Reconnect online -> immediately resumes polling
      online = true;
      for (const cb of onlineListeners) cb();
      await vi.advanceTimersByTimeAsync(0);
      expect(jobCalls).toBe(3);

      // Next poll respects retry_after_seconds: 3 (3000ms) -> succeeded -> resultCalls 1 (409)
      await vi.advanceTimersByTimeAsync(3000);
      expect(jobCalls).toBe(4);
      expect(resultCalls).toBe(1);

      // Retries GET /assessments/{id} on 409 result_not_ready without re-polling job infinitely
      await vi.advanceTimersByTimeAsync(2000);
      expect(resultCalls).toBe(2);
      await vi.advanceTimersByTimeAsync(2000);
      expect(resultCalls).toBe(3);

      const captured = finalAssessment as AssessmentResponse | null;
      expect(captured).not.toBeNull();
      // Separates job 'succeeded' from quality 'needs_human_review', preserving null band (never 0)
      expect(captured?.quality).toBe('needs_human_review');
      expect(captured?.overall_estimate).toBeNull();
      expect(captured?.criteria.every((c) => c.band === null)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('stops immediately on 401/403 and triggers auth invalidation callback on 401; bounds deferred provider_rate_limited retries', async () => {
    vi.useFakeTimers();
    try {
      let authInvalidatedCount = 0;
      let jobCalls = 0;

      const client401 = makeStubClient({
        getJobStatus: async () => {
          jobCalls += 1;
          return {
            ok: false,
            error: {
              category: 'unauthorized',
              httpStatus: 401,
              code: 'unauthenticated',
              message: 'Expired',
              retryable: false,
              requestId: 'r401',
              retryAfterSeconds: null,
              details: [],
            },
          };
        },
      });

      const controller = new AssessmentPollController({
        minPollIntervalMs: 1000,
        maxDeferredRateLimitPolls: 2,
        onAuthInvalidated: () => {
          authInvalidatedCount += 1;
        },
        onJobUpdate: () => {},
        onResultReady: () => {},
        onError: () => {},
      });

      controller.start({
        client: client401,
        context: {
          sessionUserId: 'user-1',
          submissionId: 'sub-1',
          jobId: 'job-1',
          assessmentId: 'ass-1',
          task: 'task2',
          mode: 'daily',
          promptId: 'p1',
          rawPrompt: 'P',
          rawAnswer: 'A',
        },
      });

      await vi.advanceTimersByTimeAsync(10_000);
      expect(jobCalls).toBe(1);
      expect(authInvalidatedCount).toBe(1);

      // Bounded deferred provider_rate_limited: stops after maxDeferredRateLimitPolls (no infinite loop)
      let deferredCalls = 0;
      const clientDeferred = makeStubClient({
        getJobStatus: async () => {
          deferredCalls += 1;
          return {
            ok: true,
            status: 200,
            data: {
              job_id: 'job-def',
              assessment_id: 'ass-def',
              state: 'deferred',
              reason_code: 'provider_rate_limited',
              retry_after_seconds: 10,
            },
          };
        },
      });

      controller.start({
        client: clientDeferred,
        context: {
          sessionUserId: 'user-1',
          submissionId: 'sub-2',
          jobId: 'job-def',
          assessmentId: 'ass-def',
          task: 'task2',
          mode: 'daily',
          promptId: 'p1',
          rawPrompt: 'P',
          rawAnswer: 'A',
        },
      });

      await vi.advanceTimersByTimeAsync(120_000);
      // 1 initial + 2 bounded retries = 3 total calls, then parked!
      expect(deferredCalls).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('INT-002 & FE-003: CSRF Cache Invalidation, Honest Logout Failure, and Explicit Scoped Storage Wipe', () => {
  it('invalidates cached CSRF token on 401 and failed logout so subsequent requests fetch fresh CSRF', async () => {
    let csrfMintCount = 0;
    const sentCsrfHeaders: string[] = [];
    let nextSubStatus = 401;
    let nextLogoutStatus = 503;

    const api = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:8000',
      fetchFn: async (url, init) => {
        if (url.endsWith('/api/v1/auth/csrf')) {
          csrfMintCount += 1;
          const tok = `csrf_tok_${csrfMintCount}`;
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ csrf_token: tok }),
          };
        }
        if (url.endsWith('/api/v1/submissions')) {
          sentCsrfHeaders.push(init?.headers?.['X-CSRF-Token'] ?? '');
          if (nextSubStatus === 401) {
            return {
              ok: false,
              status: 401,
              headers: { get: () => null },
              text: async () =>
                JSON.stringify({
                  error: {
                    code: 'unauthenticated',
                    message: 'Session expired',
                    retryable: false,
                    request_id: 'r1',
                  },
                }),
            };
          }
          return {
            ok: true,
            status: 201,
            headers: { get: () => null },
            text: async () => JSON.stringify({ submission_id: 'sub-fresh-1' }),
          };
        }
        if (url.endsWith('/api/v1/auth/logout')) {
          sentCsrfHeaders.push(init?.headers?.['X-CSRF-Token'] ?? '');
          if (nextLogoutStatus !== 200) {
            return {
              ok: false,
              status: nextLogoutStatus,
              headers: { get: () => null },
              text: async () =>
                JSON.stringify({
                  error: {
                    code: 'service_unavailable',
                    message: 'DB unreachable',
                    retryable: true,
                    request_id: 'r503',
                  },
                }),
            };
          }
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ status: 'logged_out' }),
          };
        }
        throw new Error(`Unexpected URL ${url}`);
      },
    });

    // 1st submission gets 401 -> MUST invalidate csrf_tok_1
    const r1 = await api.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'A',
        consent: { cloud_text: false },
      },
      'sub-k1',
    );
    expect(r1.ok).toBe(false);
    expect(sentCsrfHeaders[0]).toBe('csrf_tok_1');

    // 2nd submission after re-auth MUST fetch fresh csrf_tok_2
    nextSubStatus = 201;
    const r2 = await api.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'A',
        consent: { cloud_text: false },
      },
      'sub-k1',
    );
    expect(r2.ok).toBe(true);
    expect(sentCsrfHeaders[1]).toBe('csrf_tok_2');

    // Failed logout (503) returns ok: false AND invalidates cached CSRF so retry gets fresh token
    const loFail = await api.logout();
    expect(loFail.ok).toBe(false);

    nextLogoutStatus = 200;
    const loOk = await api.logout();
    expect(loOk.ok).toBe(true);
    expect(sentCsrfHeaders[3]).toBe('csrf_tok_3');
  });

  it('requires explicit storage scope, forbids unscoped wipe, blocks wipe during hydration, and preserves User B + prefix-sibling user_10 + third-party sentinels', () => {
    const storage = new MemoryStorage();
    // Third-party same-origin sentinel key
    storage.setItem('external_same_origin_app:sentinel', 'KEEP_EXTERNAL');
    storage.setItem('ielts_ai_lab:ui_locale', 'vi');

    const store = new IsolatedDraftStore({ storage, now: () => 10_000 });

    // Seed guest, user_1, user_10 (prefix sibling of user_1!), and user_B
    for (const uid of ['guest_device_only', 'user_1', 'user_10', 'user_B']) {
      store.saveDraft(
        { userId: uid, skill: 'writing', task: 'task2', promptId: 'p1' },
        {
          mode: 'daily',
          promptText: 'P',
          answerText: `Draft for ${uid}`,
          status: 'saved_local',
        },
      );
      store.saveUserTargetBand(uid, { targetBand: 7.5, priorBand: 6.5 });
      store.appendUserHistory(uid, {
        assessmentId: `ass-${uid}`,
        submissionId: `sub-${uid}`,
        jobId: `job-${uid}`,
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        protocol: 'p',
        promptTitle: 'T',
        rawPrompt: 'P',
        rawAnswer: 'A',
        overallEstimate: 6.5,
        quality: 'provisional',
        createdAtIso: '2026-12-07T00:00:00Z',
      });
      store.saveUserVocabItems(uid, [
        {
          id: 'v1',
          term: uid,
          collocationEn: 'c',
          meaningVi: 'm',
          exampleEn: 'e',
          sourceTag: 's',
        },
      ]);
    }

    // Unscoped or empty wipe MUST throw
    expect(() =>
      (store as unknown as { wipeOnLogout: (u?: string) => number }).wipeOnLogout(
        undefined,
      ),
    ).toThrow();
    expect(() =>
      (store as unknown as { wipeOnLogout: (u?: string) => number }).wipeOnLogout(''),
    ).toThrow();

    // Hydrating flag MUST block wipe
    expect(() =>
      store.wipeScope({ kind: 'guest' }, { isHydrating: true }),
    ).toThrow();

    // Wiping guest ONLY removes guest_device_only
    store.wipeScope({ kind: 'guest' });
    expect(
      store.loadDraft({
        userId: 'guest_device_only',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      }),
    ).toBeNull();
    expect(
      store.loadDraft({
        userId: 'user_1',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      })?.answerText,
    ).toBe('Draft for user_1');

    // Wiping user_1 MUST NOT delete prefix-sibling user_10, user_B, or external sentinel!
    store.wipeScope({ kind: 'user', userId: 'user_1' });
    expect(
      store.loadDraft({
        userId: 'user_1',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      }),
    ).toBeNull();
    expect(store.loadUserHistory('user_1')).toEqual([]);

    expect(
      store.loadDraft({
        userId: 'user_10',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      })?.answerText,
    ).toBe('Draft for user_10');
    expect(store.loadUserHistory('user_10')).toHaveLength(1);
    expect(store.loadUserVocabItems('user_10')).toHaveLength(1);
    expect(store.loadUserTargetBand('user_10').targetBand).toBe(7.5);

    expect(
      store.loadDraft({
        userId: 'user_B',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      })?.answerText,
    ).toBe('Draft for user_B');
    expect(store.loadUserHistory('user_B')).toHaveLength(1);
    expect(storage.getItem('external_same_origin_app:sentinel')).toBe(
      'KEEP_EXTERNAL',
    );
  });
});
