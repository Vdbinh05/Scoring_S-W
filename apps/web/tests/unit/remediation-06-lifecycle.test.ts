import { describe, expect, it } from 'vitest';
import {
  type CurrentDeskSubmitState,
  DraftFileReadCoordinator,
  type DraftScope,
  GUEST_STORAGE_ACTOR_ID,
  IdempotencyCoordinator,
  IsolatedDraftStore,
  MemoryStorage,
  type SubmitOperationIdentity,
  isSubmitOperationActive,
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

type SimulatedFileOutcome =
  | {
      readonly status: 'loaded';
      readonly text: string;
      readonly startedAtRevision: number;
      readonly committedRevision: number;
    }
  | { readonly status: 'invalidated' }
  | { readonly status: 'failed' };

/**
 * Deterministic lifecycle harness exercising the exact operation-identity,
 * file-read token, hydration gate, and single-flight primitives used by WritingDesk.tsx.
 */
function createDeskLifecycleHarness(initial?: {
  userId?: string;
  authEpoch?: number;
  hydrating?: boolean;
}) {
  const storage = new MemoryStorage();
  const store = new IsolatedDraftStore({ storage, now: () => 100_000 });
  const idempotency = new IdempotencyCoordinator({ storage, now: () => 100_000 });
  const fileCoordinator = new DraftFileReadCoordinator();

  let mounted = true;
  let isSessionHydrating = initial?.hydrating ?? false;
  let authEpoch = initial?.authEpoch ?? 1;
  let sessionResetEpoch = 0;
  let cancelEpoch = 0;
  let draftRevision = 0;
  let submitGeneration = 0;
  let activeScope: DraftScope = {
    userId: initial?.userId ?? '01939b10-4a00-7000-8000-000000000071',
    skill: 'writing',
    task: 'task2',
    promptId: 'wt2-urban-transit-01',
  };

  let answerText = '';
  let rawFileError: string | null = null;
  let pendingFilePromise: Promise<SimulatedFileOutcome> | null = null;
  const dispatchedSubmissions: Array<{
    key: string;
    answer: string;
    userId: string;
  }> = [];
  const dispatchedAssessments: string[] = [];

  const getSubmitState = (): CurrentDeskSubmitState => ({
    mounted,
    isSessionHydrating,
    cancelEpoch,
    draftRevision,
    sessionResetEpoch,
    authEpoch,
    scope: activeScope,
    dispatchGeneration: submitGeneration,
  });

  const cancelInFlight = () => {
    cancelEpoch += 1;
    submitGeneration += 1;
  };

  const setEditorDraft = (next: string) => {
    if (!mounted || isSessionHydrating) return;
    draftRevision += 1;
    fileCoordinator.invalidate();
    pendingFilePromise = null;
    rawFileError = null;
    cancelInFlight();
    answerText = next;
    store.saveDraft(activeScope, {
      mode: 'daily',
      promptText: 'Synthetic prompt',
      answerText: next,
      status: next.length === 0 ? 'unsaved' : 'saved_local',
    });
  };

  const clearDraft = () => {
    if (!mounted || isSessionHydrating) return;
    draftRevision += 1;
    fileCoordinator.invalidate();
    pendingFilePromise = null;
    rawFileError = null;
    cancelInFlight();
    answerText = '';
    store.saveDraft(activeScope, {
      mode: 'daily',
      promptText: 'Synthetic prompt',
      answerText: '',
      status: 'unsaved',
    });
  };

  const beginTxtFileLoad = (readBuffer: () => Promise<ArrayBuffer>) => {
    if (!mounted || isSessionHydrating) {
      return Promise.resolve({ status: 'invalidated' as const });
    }
    rawFileError = null;
    const startedAtRevision = ++draftRevision;
    const token = fileCoordinator.beginRead(activeScope, authEpoch);
    cancelInFlight();

    const p = (async (): Promise<SimulatedFileOutcome> => {
      let buf: ArrayBuffer;
      try {
        buf = await readBuffer();
      } catch {
        if (
          !mounted ||
          isSessionHydrating ||
          !fileCoordinator.isCurrent(token, activeScope, authEpoch)
        ) {
          return { status: 'invalidated' };
        }
        fileCoordinator.invalidate();
        draftRevision += 1;
        rawFileError = 'Could not read the selected .txt file.';
        return { status: 'failed' };
      }

      if (
        !mounted ||
        isSessionHydrating ||
        !fileCoordinator.isCurrent(token, activeScope, authEpoch)
      ) {
        return { status: 'invalidated' };
      }

      fileCoordinator.invalidate();
      const decoded = new TextDecoder('utf-8').decode(buf);
      const committedRevision = ++draftRevision;
      answerText = decoded;
      store.saveDraft(activeScope, {
        mode: 'daily',
        promptText: 'Synthetic prompt',
        answerText: decoded,
        status: decoded.length === 0 ? 'unsaved' : 'saved_local',
      });
      return {
        status: 'loaded',
        text: decoded,
        startedAtRevision,
        committedRevision,
      };
    })();

    pendingFilePromise = p;
    void p.finally(() => {
      if (pendingFilePromise === p) {
        pendingFilePromise = null;
      }
    });
    return p;
  };

  const submitEssay = async (hooks?: {
    beforeCreateSubmission?: () => void;
    onCreateSubmission?: () => Promise<string>;
    beforeCreateAssessment?: () => void;
  }) => {
    if (!mounted || isSessionHydrating) return;

    const capturedCancelEpoch = cancelEpoch;
    const capturedInitialRevision = draftRevision;
    const capturedResetEpoch = sessionResetEpoch;
    const capturedAuthEpoch = authEpoch;
    const submitScope: DraftScope = { ...activeScope };

    let expectedDraftRevision = capturedInitialRevision;
    let resolvedAnswer = answerText;

    if (pendingFilePromise !== null) {
      const outcome = await pendingFilePromise;
      if (
        outcome.status !== 'loaded' ||
        outcome.startedAtRevision !== capturedInitialRevision
      ) {
        return;
      }
      expectedDraftRevision = outcome.committedRevision;
      const postFileIdentity: SubmitOperationIdentity = {
        cancelEpoch: capturedCancelEpoch,
        expectedDraftRevision,
        sessionResetEpoch: capturedResetEpoch,
        authEpoch: capturedAuthEpoch,
        scope: submitScope,
      };
      if (!isSubmitOperationActive(postFileIdentity, getSubmitState())) {
        return;
      }
      resolvedAnswer = outcome.text;
    }

    const preDispatchIdentity: SubmitOperationIdentity = {
      cancelEpoch: capturedCancelEpoch,
      expectedDraftRevision,
      sessionResetEpoch: capturedResetEpoch,
      authEpoch: capturedAuthEpoch,
      scope: submitScope,
    };
    if (!isSubmitOperationActive(preDispatchIdentity, getSubmitState())) {
      return;
    }
    if (resolvedAnswer.trim().length === 0) return;

    const wireReq = {
      skill: 'writing' as const,
      task: 'task2' as const,
      mode: 'daily' as const,
      prompt: 'Synthetic prompt',
      answer: resolvedAnswer,
      consent: { cloud_text: false },
      provider_id: 'deterministic-synthetic-stub',
      locale: 'vi' as const,
    };

    const intent = idempotency.getOrMintSubmissionIntent(submitScope, wireReq);
    if (idempotency.isInFlight(submitScope, intent.intentHash)) {
      return;
    }

    const mySubmitGen = ++submitGeneration;
    const dispatchedIdentity: SubmitOperationIdentity = {
      ...preDispatchIdentity,
      dispatchGeneration: mySubmitGen,
    };
    const isActive = () =>
      isSubmitOperationActive(dispatchedIdentity, getSubmitState());

    await idempotency.runSingleFlight(
      submitScope,
      async () => {
        hooks?.beforeCreateSubmission?.();
        if (!isActive()) return;

        dispatchedSubmissions.push({
          key: intent.submissionKey,
          answer: resolvedAnswer,
          userId: submitScope.userId,
        });
        const subId = hooks?.onCreateSubmission
          ? await hooks.onCreateSubmission()
          : `sub-${dispatchedSubmissions.length}`;
        if (!isActive()) return;

        idempotency.recordSubmissionAccepted(
          submitScope,
          subId,
          intent.intentHash,
        );

        hooks?.beforeCreateAssessment?.();
        if (!isActive()) return;
        dispatchedAssessments.push(subId);
      },
      intent.intentHash,
    );
  };

  return {
    store,
    idempotency,
    fileCoordinator,
    dispatchedSubmissions,
    dispatchedAssessments,
    getAnswerText: () => answerText,
    getRawFileError: () => rawFileError,
    getActiveScope: () => activeScope,
    setEditorDraft,
    clearDraft,
    beginTxtFileLoad,
    submitEssay,
    completeHydrationForUser: (userId: string, nextEpoch?: number) => {
      if (nextEpoch !== undefined) authEpoch = nextEpoch;
      activeScope = { ...activeScope, userId };
      isSessionHydrating = false;
      cancelEpoch += 1;
      draftRevision += 1;
      fileCoordinator.invalidate();
      pendingFilePromise = null;
      const saved = store.loadDraft(activeScope);
      answerText = saved?.answerText ?? '';
    },
    switchSession: (nextUserId: string, nextEpoch: number) => {
      sessionResetEpoch += 1;
      authEpoch = nextEpoch;
      cancelInFlight();
      draftRevision += 1;
      fileCoordinator.invalidate();
      pendingFilePromise = null;
      activeScope = { ...activeScope, userId: nextUserId };
      answerText = store.loadDraft(activeScope)?.answerText ?? '';
    },
    switchPrompt: (nextPromptId: string) => {
      cancelInFlight();
      draftRevision += 1;
      fileCoordinator.invalidate();
      pendingFilePromise = null;
      activeScope = { ...activeScope, promptId: nextPromptId };
      answerText = store.loadDraft(activeScope)?.answerText ?? '';
    },
    unmountDesk: () => {
      mounted = false;
      fileCoordinator.unmount();
      pendingFilePromise = null;
      sessionResetEpoch += 1;
      cancelInFlight();
      draftRevision += 1;
    },
  };
}

describe('FE-06-01 (P1): Clear Draft & Lifecycle Mutations Invalidate Pre-Dispatch Submit Intent', () => {
  it('dispatches 0 POSTs when Clear Draft occurs while Submit awaits a held .txt read, then submits subsequent Draft B cleanly once', async () => {
    const desk = createDeskLifecycleHarness();
    const draftA =
      'synthetic_input; not an accuracy measurement\r\nDraft A before Clear Draft.';
    const heldFileText =
      'synthetic_input; not an accuracy measurement\r\nHeld replacement file body.';
    const draftB =
      'synthetic_input; not an accuracy measurement\r\nFresh Draft B after Clear Draft.';

    desk.setEditorDraft(draftA);

    const fileBarrier = createDeferred<ArrayBuffer>();
    const fileLoadPromise = desk.beginTxtFileLoad(() => fileBarrier.promise);

    // Submit starts while .txt read is paused at barrier
    const submitAttemptA = desk.submitEssay();

    // Learner clicks Clear Draft BEFORE file read completes
    desk.clearDraft();
    expect(desk.getAnswerText()).toBe('');

    // Release file read barrier
    fileBarrier.resolve(new TextEncoder().encode(heldFileText).buffer);
    await fileLoadPromise;
    await submitAttemptA;

    // REQUIRED GREEN: 0 POSTs for canceled intent, editor & storage remain empty
    expect(desk.dispatchedSubmissions).toHaveLength(0);
    expect(desk.dispatchedAssessments).toHaveLength(0);
    expect(desk.getAnswerText()).toBe('');
    expect(desk.store.loadDraft(desk.getActiveScope())?.answerText).toBe('');

    // Positive control: valid new Draft B after Clear submits once with fresh payload & key
    desk.setEditorDraft(draftB);
    await desk.submitEssay();

    expect(desk.dispatchedSubmissions).toHaveLength(1);
    expect(desk.dispatchedSubmissions[0]?.answer).toBe(draftB);
    expect(desk.dispatchedAssessments).toEqual(['sub-1']);
  });

  it('aborts with 0 POSTs even if Clear Draft, prompt switch, account switch, or unmount fires right after file read resolves before createSubmission, and prevents createAssessment if cleared mid-POST', async () => {
    const desk = createDeskLifecycleHarness();
    const fileText =
      'synthetic_input; not an accuracy measurement\r\nLoaded text cancelled right before network dispatch.';

    const barrier1 = createDeferred<ArrayBuffer>();
    void desk.beginTxtFileLoad(() => barrier1.promise);
    const canceledJustBeforeSub = desk.submitEssay({
      beforeCreateSubmission: () => {
        desk.clearDraft();
      },
    });
    barrier1.resolve(new TextEncoder().encode(fileText).buffer);
    await canceledJustBeforeSub;

    expect(desk.dispatchedSubmissions).toHaveLength(0);
    expect(desk.dispatchedAssessments).toHaveLength(0);

    // Mid-flight cancellation: createSubmission already sent, Clear Draft happens before createAssessment
    desk.setEditorDraft(
      'synthetic_input; not an accuracy measurement\r\nAlready-sent submission cancelled before assessment.',
    );
    const subHttpBarrier = createDeferred<string>();
    const midFlightPromise = desk.submitEssay({
      onCreateSubmission: () => subHttpBarrier.promise,
    });

    expect(desk.dispatchedSubmissions).toHaveLength(1);
    desk.clearDraft();
    subHttpBarrier.resolve('sub-already-in-wire');
    await midFlightPromise;

    // Never dispatches second-leg createAssessment after Clear Draft!
    expect(desk.dispatchedAssessments).toHaveLength(0);
    expect(desk.getAnswerText()).toBe('');
  });

  it('aborts awaiting submit with 0 POSTs and preserves existing Draft A intact when file.arrayBuffer() rejects', async () => {
    const desk = createDeskLifecycleHarness();
    const draftA =
      'synthetic_input; not an accuracy measurement\r\nKeep Draft A safe when file read throws.';
    desk.setEditorDraft(draftA);

    const failingBarrier = createDeferred<ArrayBuffer>();
    const readPromise = desk.beginTxtFileLoad(() => failingBarrier.promise);
    const awaitingSubmit = desk.submitEssay();

    failingBarrier.reject(new Error('NotReadableError: disk read failed'));
    const outcome = await readPromise;
    await awaitingSubmit;

    expect(outcome.status).toBe('failed');
    expect(desk.dispatchedSubmissions).toHaveLength(0);
    expect(desk.getRawFileError()).toContain('Could not read');
    // Existing Draft A remains untouched in editor and storage
    expect(desk.getAnswerText()).toBe(draftA);
    expect(desk.store.loadDraft(desk.getActiveScope())?.answerText).toBe(draftA);
  });

  it('preserves concurrent double-click idempotent deduplication without self-cancellation and submits valid held .txt when not cleared', async () => {
    const desk = createDeskLifecycleHarness();
    const exactUnicodeCrlf =
      'synthetic_input; not an accuracy measurement\r\nVie\u0323\u0302t Nam 🌍🚀 valid upload.';

    const fileBarrier = createDeferred<ArrayBuffer>();
    void desk.beginTxtFileLoad(() => fileBarrier.promise);

    // Concurrent double-submit while file read is pending, WITHOUT Clear Draft
    const twinSubmits = Promise.all([desk.submitEssay(), desk.submitEssay()]);
    fileBarrier.resolve(new TextEncoder().encode(exactUnicodeCrlf).buffer);
    await twinSubmits;

    expect(desk.dispatchedSubmissions).toHaveLength(1);
    expect(desk.dispatchedSubmissions[0]?.answer).toBe(exactUnicodeCrlf);
    expect(desk.dispatchedAssessments).toEqual(['sub-1']);
  });
});

describe('FE-06-02 (P2): Fail-Closed Hydration Lock & Auth-Epoch Bound File-Read Isolation', () => {
  it('blocks premature file reads and edits while hydrating with zero guest-to-user migration, then delivers post-hydration .txt strictly to authenticated user scope', async () => {
    const userA = '01939b10-4a00-7000-8000-000000000071';
    const desk = createDeskLifecycleHarness({
      userId: GUEST_STORAGE_ACTOR_ID,
      authEpoch: 0,
      hydrating: true,
    });

    // Premature edit & file upload attempt during session hydration MUST fail closed
    desk.setEditorDraft(
      'synthetic_input; not an accuracy measurement\r\nUnowned pre-hydration text.',
    );
    const prematureOutcome = await desk.beginTxtFileLoad(
      async () =>
        new TextEncoder().encode(
          'synthetic_input; not an accuracy measurement\r\nPremature upload.',
        ).buffer,
    );

    expect(prematureOutcome.status).toBe('invalidated');
    expect(desk.getAnswerText()).toBe('');
    expect(
      desk.store.loadDraft({
        userId: GUEST_STORAGE_ACTOR_ID,
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      }),
    ).toBeNull();

    // Resolve hydration to authenticated User A -> zero guest-to-user draft migration!
    desk.completeHydrationForUser(userA, 1);
    expect(desk.getAnswerText()).toBe('');
    expect(desk.store.loadDraft(desk.getActiveScope())).toBeNull();

    // Post-hydration valid .txt upload delivers exact CRLF + Unicode to User A with zero guest leak
    const validUpload =
      'synthetic_input; not an accuracy measurement\r\nVie\u0323\u0302t Nam 🌍 post-hydration essay.';
    const postOutcome = await desk.beginTxtFileLoad(
      async () => new TextEncoder().encode(validUpload).buffer,
    );

    expect(postOutcome.status).toBe('loaded');
    expect(desk.getAnswerText()).toBe(validUpload);
    expect(desk.store.loadDraft(desk.getActiveScope())?.answerText).toBe(
      validUpload,
    );
    expect(
      desk.store.loadDraft({
        userId: GUEST_STORAGE_ACTOR_ID,
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      }),
    ).toBeNull();
  });

  it('invalidates in-flight DraftFileReadCoordinator tokens across both A->B account switch and same-user_id new-authEpoch re-login', async () => {
    const coordinator = new DraftFileReadCoordinator();
    const scopeUserA: DraftScope = {
      userId: 'user-same-id',
      skill: 'writing',
      task: 'task2',
      promptId: 'wt2-urban-transit-01',
    };

    // Token minted in User A's Session 1 (authEpoch = 1)
    const tokenEpoch1 = coordinator.beginRead(scopeUserA, 1);
    expect(coordinator.isCurrent(tokenEpoch1, scopeUserA, 1)).toBe(true);

    // Same user_id logs out and logs back in (authEpoch advances to 2) without changing userId!
    expect(coordinator.isCurrent(tokenEpoch1, scopeUserA, 2)).toBe(false);

    // Fresh read in Session 2 (authEpoch = 2) succeeds for Session 2 only
    const tokenEpoch2 = coordinator.beginRead(scopeUserA, 2);
    expect(coordinator.isCurrent(tokenEpoch2, scopeUserA, 2)).toBe(true);
    expect(
      coordinator.isCurrent(
        tokenEpoch2,
        { ...scopeUserA, userId: 'user-other-B' },
        2,
      ),
    ).toBe(false);
  });
});
