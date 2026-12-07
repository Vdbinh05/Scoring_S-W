import { describe, expect, it } from 'vitest';
import {
  createLiveSwApiClient,
  shouldAcceptUnauthorizedForEpoch,
  type UnauthorizedEventMeta,
} from '@/lib/api-client';
import { type ClassifiedApiError } from '@/lib/contracts';
import {
  DraftFileReadCoordinator,
  IdempotencyCoordinator,
  IsolatedDraftStore,
  MemoryStorage,
} from '@/lib/draft-idempotency';

function createDeferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('FE-04B-01: Monotonic Draft File-Read Generation Guard', () => {
  const scopeUserA = {
    userId: 'user-A',
    skill: 'writing' as const,
    task: 'task2',
    promptId: 'wt2-urban-transit-01',
  };

  const scopeUserB = {
    userId: 'user-B',
    skill: 'writing' as const,
    task: 'task2',
    promptId: 'wt2-urban-transit-01',
  };

  async function simulateGuardedFileUpload(params: {
    guard: DraftFileReadCoordinator;
    store: IsolatedDraftStore;
    getActiveScope: () => typeof scopeUserA;
    setEditorText: (val: string) => void;
    readBuffer: () => Promise<ArrayBuffer>;
  }): Promise<string | null> {
    const token = params.guard.beginRead(params.getActiveScope());
    const rawBuffer = await params.readBuffer();
    const currentScope = params.getActiveScope();
    if (!params.guard.isCurrent(token, currentScope)) {
      return null;
    }
    const decoded = new TextDecoder('utf-8').decode(rawBuffer);
    params.setEditorText(decoded);
    params.store.saveDraft(currentScope, {
      mode: 'daily',
      promptText: 'Prompt EN',
      answerText: decoded,
      status: decoded.length === 0 ? 'unsaved' : 'saved_local',
    });
    return decoded;
  }

  it('(a) blocks late arrayBuffer A after Clear Draft so editor and storage remain empty immediately and on reload', async () => {
    const storage = new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 10_000 });
    const guard = new DraftFileReadCoordinator();
    let editorText = 'Existing local draft';
    store.saveDraft(scopeUserA, {
      mode: 'daily',
      promptText: 'Prompt EN',
      answerText: editorText,
      status: 'saved_local',
    });

    const barrierA = createDeferred<ArrayBuffer>();
    const uploadAPromise = simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => scopeUserA,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: () => barrierA.promise,
    });

    // User clicks Clear Draft while file A arrayBuffer() is still pending
    guard.invalidate();
    editorText = '';
    store.saveDraft(scopeUserA, {
      mode: 'daily',
      promptText: 'Prompt EN',
      answerText: '',
      status: 'unsaved',
    });

    // Now late file A resolves
    barrierA.resolve(
      new TextEncoder().encode(
        'synthetic_input; not an accuracy measurement. Stale upload A.',
      ).buffer,
    );
    const applied = await uploadAPromise;

    expect(applied).toBeNull();
    expect(editorText).toBe('');
    expect(store.loadDraft(scopeUserA)?.answerText).toBe('');
  });

  it('(b) preserves newer file B when file B resolves before pending file A, and when A resolves afterwards', async () => {
    const storage = new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 20_000 });
    const guard = new DraftFileReadCoordinator();
    let editorText = '';

    const barrierA = createDeferred<ArrayBuffer>();
    const barrierB = createDeferred<ArrayBuffer>();

    const uploadA = simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => scopeUserA,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: () => barrierA.promise,
    });

    const uploadB = simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => scopeUserA,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: () => barrierB.promise,
    });

    const textB = 'synthetic_input; not an accuracy measurement. Newer upload B.';
    const textA = 'synthetic_input; not an accuracy measurement. Older upload A.';

    barrierB.resolve(new TextEncoder().encode(textB).buffer);
    expect(await uploadB).toBe(textB);
    expect(editorText).toBe(textB);

    barrierA.resolve(new TextEncoder().encode(textA).buffer);
    expect(await uploadA).toBeNull();
    expect(editorText).toBe(textB);
    expect(store.loadDraft(scopeUserA)?.answerText).toBe(textB);
  });

  it('(c) preserves CRLF, Vietnamese NFD combining marks, and emoji byte-for-byte on normal upload', async () => {
    const storage = new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 30_000 });
    const guard = new DraftFileReadCoordinator();
    let editorText = '';

    const verbatim =
      'synthetic_input; not an accuracy measurement\r\n' +
      'Vie\u0323\u0302t Nam 🌍🚀 ky\u0303 na\u0306ng\r\n' +
      'Final line 📊.';

    const applied = await simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => scopeUserA,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: async () => new TextEncoder().encode(verbatim).buffer,
    });

    expect(applied).toBe(verbatim);
    expect(editorText).toBe(verbatim);
    expect(store.loadDraft(scopeUserA)?.answerText).toBe(verbatim);
  });

  it('(d) blocks stale file read across account switch, component unmount, and StrictMode mount->unmount->mount', async () => {
    const storage = new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 40_000 });
    const guard = new DraftFileReadCoordinator();
    let activeScope = scopeUserA;
    let editorText = '';

    // 1. Account switch A -> B while file A is pending
    const barrierAccountSwitch = createDeferred<ArrayBuffer>();
    const pendingSwitchRead = simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => activeScope,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: () => barrierAccountSwitch.promise,
    });

    activeScope = scopeUserB;
    guard.invalidate();
    barrierAccountSwitch.resolve(
      new TextEncoder().encode('User A confidential file').buffer,
    );
    expect(await pendingSwitchRead).toBeNull();
    expect(editorText).toBe('');
    expect(store.loadDraft(scopeUserA)).toBeNull();
    expect(store.loadDraft(scopeUserB)).toBeNull();

    // 2. Unmount while pending (plus StrictMode remount afterwards)
    const barrierUnmount = createDeferred<ArrayBuffer>();
    guard.mount();
    const pendingUnmountRead = simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => activeScope,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: () => barrierUnmount.promise,
    });

    guard.unmount();
    barrierUnmount.resolve(
      new TextEncoder().encode('Leaked after unmount').buffer,
    );
    expect(await pendingUnmountRead).toBeNull();
    expect(editorText).toBe('');
    expect(store.loadDraft(scopeUserB)).toBeNull();

    // Remount allows fresh uploads cleanly
    guard.mount();
    const freshAfterRemount = await simulateGuardedFileUpload({
      guard,
      store,
      getActiveScope: () => activeScope,
      setEditorText: (v) => {
        editorText = v;
      },
      readBuffer: async () => new TextEncoder().encode('Fresh B upload').buffer,
    });
    expect(freshAfterRemount).toBe('Fresh B upload');
    expect(store.loadDraft(scopeUserB)?.answerText).toBe('Fresh B upload');
  });
});

describe('FE-04B-03: Auth Session Epoch Isolation on Delayed 401 Responses', () => {
  it('ignores delayed 401 from Session A after logout A -> login B, preserving B session, CSRF token, and epoch check', async () => {
    const firstSubDeferred = createDeferred<{
      ok: boolean;
      status: number;
      headers: { get(name: string): string | null };
      text(): Promise<string>;
    }>();

    const unauthorizedEvents: Array<{
      error: ClassifiedApiError;
      meta: UnauthorizedEventMeta;
    }> = [];
    const observedSubCsrfHeaders: string[] = [];
    let csrfEndpointHits = 0;

    const client = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:18209',
      onUnauthorized: (error, meta) => {
        unauthorizedEvents.push({ error, meta });
      },
      fetchFn: async (url, init) => {
        if (url.endsWith('/api/v1/auth/me')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () =>
              JSON.stringify({
                user: {
                  user_id: '01939b10-4a00-7000-8000-000000000081',
                  email: 'user.a@example.invalid',
                  display_name: 'User A',
                  locale: 'vi',
                },
                csrf_token: 'csrf_session_A',
                expires_at: '2099-12-31T23:59:59Z',
              }),
          };
        }
        if (url.endsWith('/api/v1/auth/csrf')) {
          csrfEndpointHits += 1;
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () =>
              JSON.stringify({ csrf_token: `csrf_fetched_${csrfEndpointHits}` }),
          };
        }
        if (url.endsWith('/api/v1/auth/logout')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ status: 'logged_out' }),
          };
        }
        if (url.endsWith('/api/v1/auth/login')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () =>
              JSON.stringify({
                user: {
                  user_id: '01939b10-4a00-7000-8000-000000000082',
                  email: 'user.b@example.invalid',
                  display_name: 'User B',
                  locale: 'en',
                },
                csrf_token: 'csrf_session_B',
                expires_at: '2099-12-31T23:59:59Z',
              }),
          };
        }
        if (url.endsWith('/api/v1/submissions')) {
          const sentCsrf = init?.headers?.['X-CSRF-Token'] ?? '';
          observedSubCsrfHeaders.push(sentCsrf);
          if (observedSubCsrfHeaders.length === 1) {
            return firstSubDeferred.promise;
          }
          return {
            ok: true,
            status: 201,
            headers: { get: () => null },
            text: async () => JSON.stringify({ submission_id: 'sub-B-ok' }),
          };
        }
        throw new Error(`Unexpected URL: ${url}`);
      },
    });

    // Hydrate Session A
    const meA = await client.getCurrentSession();
    expect(meA.ok).toBe(true);
    const epochA = client.getAuthEpoch();

    // Dispatch Session A submission (held in flight)
    const pendingSubA = client.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'Prompt',
        answer: 'Session A draft',
        consent: { cloud_text: false },
      },
      'sub-key-A',
    );

    // Logout A -> Login B while A's submission is still pending
    const logoutRes = await client.logout();
    expect(logoutRes.ok).toBe(true);
    expect(client.getAuthEpoch()).toBeGreaterThan(epochA);

    const epochAfterLogout = client.getAuthEpoch();
    const loginBRes = await client.login({
      email: 'user.b@example.invalid',
      password: 'Password-B-12345!',
    });
    expect(loginBRes.ok).toBe(true);
    const epochB = client.getAuthEpoch();
    expect(epochB).toBeGreaterThan(epochAfterLogout);

    // Resolve delayed 401 from Session A
    firstSubDeferred.resolve({
      ok: false,
      status: 401,
      headers: { get: () => null },
      text: async () =>
        JSON.stringify({
          error: {
            code: 'unauthenticated',
            message: 'Session A expired',
            retryable: false,
            request_id: 'req_stale_401',
          },
        }),
    });

    const staleResA = await pendingSubA;
    expect(staleResA.ok).toBe(false);

    // MUST NOT invoke onUnauthorized for Session B!
    expect(unauthorizedEvents).toHaveLength(0);

    // Shared LabProvider guard helper MUST also reject stale epoch metadata
    expect(
      shouldAcceptUnauthorizedForEpoch({
        requestEpoch: epochA,
        providerSessionEpoch: epochB,
        clientAuthEpoch: client.getAuthEpoch(),
        hasActiveSession: true,
      }),
    ).toBe(false);

    // Session B's cached CSRF token ('csrf_session_B') MUST NOT have been wiped by A's late 401!
    const csrfHitsBeforeBPost = csrfEndpointHits;
    const subB = await client.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'Prompt',
        answer: 'Session B draft',
        consent: { cloud_text: false },
      },
      'sub-key-B',
    );
    expect(subB.ok).toBe(true);
    expect(csrfEndpointHits).toBe(csrfHitsBeforeBPost);
    expect(observedSubCsrfHeaders).toEqual(['csrf_session_A', 'csrf_session_B']);
  });

  it('increments epoch on same-user_id logout -> re-login and ignores old session 401, while firing onUnauthorized for current-epoch 401 control', async () => {
    const delayedOldSessionPost = createDeferred<{
      ok: boolean;
      status: number;
      headers: { get(name: string): string | null };
      text(): Promise<string>;
    }>();

    let loginCount = 0;
    let subCount = 0;
    let currentSessionShould401 = false;
    const unauthorizedEvents: UnauthorizedEventMeta[] = [];
    const observedSubCsrf: string[] = [];

    const sameUser = {
      user_id: '01939b10-4a00-7000-8000-000000000081',
      email: 'same.user@example.invalid',
      display_name: 'Same Learner',
      locale: 'vi' as const,
    };

    const client = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:18209',
      onUnauthorized: (_err, meta) => {
        unauthorizedEvents.push(meta);
      },
      fetchFn: async (url, init) => {
        if (url.endsWith('/api/v1/auth/csrf')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ csrf_token: 'csrf_boot' }),
          };
        }
        if (url.endsWith('/api/v1/auth/login')) {
          loginCount += 1;
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () =>
              JSON.stringify({
                user: sameUser,
                csrf_token: `csrf_same_user_session_${loginCount}`,
                expires_at: '2099-12-31T23:59:59Z',
              }),
          };
        }
        if (url.endsWith('/api/v1/auth/logout')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ status: 'logged_out' }),
          };
        }
        if (url.endsWith('/api/v1/submissions')) {
          subCount += 1;
          observedSubCsrf.push(init?.headers?.['X-CSRF-Token'] ?? '');
          if (subCount === 1) {
            return delayedOldSessionPost.promise;
          }
          if (currentSessionShould401) {
            return {
              ok: false,
              status: 401,
              headers: { get: () => null },
              text: async () =>
                JSON.stringify({
                  error: {
                    code: 'unauthenticated',
                    message: 'Current session expired',
                    retryable: false,
                    request_id: 'req_current_401',
                  },
                }),
            };
          }
          return {
            ok: true,
            status: 201,
            headers: { get: () => null },
            text: async () => JSON.stringify({ submission_id: 'sub-same-2' }),
          };
        }
        throw new Error(`Unexpected URL: ${url}`);
      },
    });

    // Session 1 login
    await client.login({ email: sameUser.email, password: 'Password-12345!' });
    const epochSession1 = client.getAuthEpoch();

    // Start delayed submission in Session 1
    const sub1Promise = client.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'Old session 1 text',
        consent: { cloud_text: false },
      },
      'sub-k1',
    );

    // Logout Session 1 and re-login as the EXACT SAME user_id into Session 2!
    await client.logout();
    await client.login({ email: sameUser.email, password: 'Password-12345!' });
    const epochSession2 = client.getAuthEpoch();
    expect(epochSession2).toBeGreaterThan(epochSession1);

    // Delayed 401 from Session 1 resolves AFTER Session 2 is active
    delayedOldSessionPost.resolve({
      ok: false,
      status: 401,
      headers: { get: () => null },
      text: async () =>
        JSON.stringify({
          error: {
            code: 'unauthenticated',
            message: 'Old session 1 expired',
            retryable: false,
            request_id: 'req_old_401',
          },
        }),
    });
    await sub1Promise;

    // Zero unauthorized events & Session 2's CSRF token remains intact!
    expect(unauthorizedEvents).toHaveLength(0);
    const sub2Ok = await client.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'New session 2 text',
        consent: { cloud_text: false },
      },
      'sub-k2',
    );
    expect(sub2Ok.ok).toBe(true);
    expect(observedSubCsrf).toEqual([
      'csrf_same_user_session_1',
      'csrf_same_user_session_2',
    ]);

    // CONTROL: A 401 dispatched in current active Session 2 MUST invoke onUnauthorized!
    currentSessionShould401 = true;
    const sub3Expired = await client.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'Control expiry text',
        consent: { cloud_text: false },
      },
      'sub-k3',
    );
    expect(sub3Expired.ok).toBe(false);
    expect(unauthorizedEvents).toHaveLength(1);
    expect(unauthorizedEvents[0]?.requestEpoch).toBe(epochSession2);
    expect(
      shouldAcceptUnauthorizedForEpoch({
        requestEpoch: unauthorizedEvents[0]!.requestEpoch,
        providerSessionEpoch: epochSession2,
        clientAuthEpoch: client.getAuthEpoch(),
        hasActiveSession: true,
      }),
    ).toBe(true);
  });
});

describe('FE-04B-02: Per-Intent Submission Single-Flight & Idempotency Isolation', () => {
  const scope = {
    userId: '01939b10-4a00-7000-8000-000000000081',
    skill: 'writing' as const,
    task: 'task2',
    promptId: 'wt2-urban-transit-01',
  };

  it('deduplicates concurrent clicks on identical intent A, permits distinct edited intent B with fresh key, and prevents late A 201 from overwriting B intent record', async () => {
    const storage = new MemoryStorage();
    const idemp = new IdempotencyCoordinator({ storage, now: () => 60_000 });

    const reqA = {
      skill: 'writing' as const,
      task: 'task2' as const,
      mode: 'daily' as const,
      prompt: 'Prompt EN',
      answer: 'synthetic_input; not an accuracy measurement. First draft A.',
      consent: { cloud_text: false },
      provider_id: 'deterministic-synthetic-stub',
      locale: 'vi' as const,
    };
    const reqB = {
      ...reqA,
      answer: 'synthetic_input; not an accuracy measurement. Edited draft B.',
    };

    const intentA = idemp.getOrMintSubmissionIntent(scope, reqA);
    const barrierA = createDeferred<string>();
    let runsA = 0;

    // Start intent A flight
    const flightA1 = idemp.runSingleFlight(
      scope,
      async () => {
        runsA += 1;
        return barrierA.promise;
      },
      intentA.intentHash,
    );

    expect(idemp.isInFlight(scope, intentA.intentHash)).toBe(true);

    // Duplicate concurrent click for identical intent A deduplicates onto flightA1
    const flightA2 = idemp.runSingleFlight(
      scope,
      async () => {
        runsA += 1;
        return 'duplicate-should-not-run';
      },
      intentA.intentHash,
    );
    expect(runsA).toBe(1);

    // User edits draft to B while A is still pending -> B has distinct intentHash & fresh Idempotency-Key
    const intentB = idemp.getOrMintSubmissionIntent(scope, reqB);
    expect(intentB.intentHash).not.toBe(intentA.intentHash);
    expect(intentB.submissionKey).not.toBe(intentA.submissionKey);
    expect(idemp.isInFlight(scope, intentB.intentHash)).toBe(false);

    // Submitting B while A is pending runs cleanly without being swallowed by A's flight lock!
    let runsB = 0;
    const resultB = await idemp.runSingleFlight(
      scope,
      async () => {
        runsB += 1;
        return 'sub-B-201';
      },
      intentB.intentHash,
    );
    expect(runsB).toBe(1);
    expect(resultB).toBe('sub-B-201');

    // Now late A finishes 201 and tries to record submission_id 'sub-A-stale' with A's intentHash -> MUST NOT overwrite B!
    idemp.recordSubmissionAccepted(scope, 'sub-A-stale', intentA.intentHash);
    idemp.recordAssessmentAccepted(
      scope,
      { assessmentId: 'ass-A-stale', jobId: 'job-A-stale' },
      intentA.intentHash,
    );

    // Retrying identical B payload keeps B's exact submissionKey and has null submissionId (never bound to 'sub-A-stale'!)
    const intentBRetry = idemp.getOrMintSubmissionIntent(scope, reqB);
    expect(intentBRetry.submissionKey).toBe(intentB.submissionKey);
    expect(intentBRetry.submissionId).toBeNull();

    // Recording B's own submission_id with B's intentHash succeeds
    idemp.recordSubmissionAccepted(scope, 'sub-B-201', intentB.intentHash);
    expect(idemp.getOrMintSubmissionIntent(scope, reqB).submissionId).toBe(
      'sub-B-201',
    );

    barrierA.resolve('sub-A-done');
    expect(await flightA1).toBe('sub-A-done');
    expect(await flightA2).toBe('sub-A-done');
  });
});
