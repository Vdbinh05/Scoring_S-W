import { describe, expect, it } from 'vitest';
import { type PracticeMode } from '@/lib/contracts';
import {
  type DraftScope,
  GUEST_STORAGE_ACTOR_ID,
  IsolatedDraftStore,
  MemoryStorage,
} from '@/lib/draft-idempotency';
import { SYNTHETIC_QUESTION_BANK } from '@/lib/i18n';
import {
  buildWritingPracticeHref,
  findWritingBankPrompt,
  pickDefaultWritingPrompt,
  resolveActiveNavHref,
  resolveWritingDestination,
  sanitizeWritingPracticeMode,
  type WritingDestinationError,
  type WritingModuleKind,
  type WritingTaskKind,
} from '@/lib/nav-utils';

describe('FE-11B-01: buildWritingPracticeHref & Authoritative Prompt Metadata', () => {
  it('builds full task/module/prompt/mode resume URLs for Task 2 and Task 1 prompts', () => {
    expect(
      buildWritingPracticeHref({
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
        module: 'academic',
        mode: 'advanced',
      }),
    ).toBe(
      '/writing/task2?task=task2&module=academic&prompt=wt2-urban-transit-01&mode=advanced',
    );

    expect(
      buildWritingPracticeHref({
        task: 'task2',
        promptId: 'wt2-remote-work-02',
        module: 'general',
        mode: 'daily',
      }),
    ).toBe(
      '/writing/task2?task=task2&module=general&prompt=wt2-remote-work-02&mode=daily',
    );

    expect(
      buildWritingPracticeHref({
        task: 'task1',
        promptId: 'wt1-municipal-water-01',
        module: 'academic',
        mode: 'daily',
      }),
    ).toBe(
      '/writing?task=task1&module=academic&prompt=wt1-municipal-water-01&mode=daily',
    );

    expect(
      buildWritingPracticeHref({
        task: 'task1',
        promptId: 'wt1-community-letter-02',
        module: 'general',
        mode: 'mock',
      }),
    ).toBe(
      '/writing?task=task1&module=general&prompt=wt1-community-letter-02&mode=mock',
    );
  });

  it('uses authoritative bankPrompt.module and bankPrompt.task for legacy drafts saved with mismatched module metadata', () => {
    // Legacy draft saved on /writing/task2 before moduleKind sync had module='academic' on a General Task 2 prompt
    const legacyRemoteHref = buildWritingPracticeHref({
      task: 'task2',
      promptId: 'wt2-remote-work-02',
      module: 'academic',
      mode: 'advanced',
    });
    expect(legacyRemoteHref).toBe(
      '/writing/task2?task=task2&module=general&prompt=wt2-remote-work-02&mode=advanced',
    );

    const parsed = new URL(legacyRemoteHref, 'http://127.0.0.1');
    const resolved = resolveWritingDestination({
      fixedTask: 'task2',
      search: parsed.search,
    });
    expect(resolved).toEqual({
      ok: true,
      task: 'task2',
      module: 'general',
      promptId: 'wt2-remote-work-02',
      modeOverride: 'advanced',
    });
  });

  it('sanitizes missing or obsolete draft mode values to daily, preserves unknown promptId verbatim for fail-closed handling, and keeps history links backward-compatible', () => {
    expect(sanitizeWritingPracticeMode(undefined)).toBe('daily');
    expect(sanitizeWritingPracticeMode('legacy_v0_mode')).toBe('daily');
    expect(sanitizeWritingPracticeMode('mock')).toBe('mock');

    expect(
      buildWritingPracticeHref({
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
        mode: 'obsolete_mode',
      }),
    ).toBe(
      '/writing/task2?task=task2&module=academic&prompt=wt2-urban-transit-01&mode=daily',
    );

    const corruptedDraftHref = buildWritingPracticeHref({
      task: 'task2',
      promptId: 'deleted-legacy-prompt-99',
      module: 'academic',
      mode: 'daily',
    });
    expect(corruptedDraftHref).toBe(
      '/writing/task2?task=task2&module=academic&prompt=deleted-legacy-prompt-99&mode=daily',
    );
    const corruptedUrl = new URL(corruptedDraftHref, 'http://127.0.0.1');
    expect(
      resolveWritingDestination({
        fixedTask: 'task2',
        search: corruptedUrl.search,
      }).ok,
    ).toBe(false);

    // Overview History 'Practice again' (where promptId is omitted) stays backward-compatible
    expect(buildWritingPracticeHref({ task: 'task2' })).toBe('/writing/task2');
    expect(buildWritingPracticeHref({ task: 'task1' })).toBe('/writing');
    expect(resolveActiveNavHref('/writing/task2', ['/', '/writing/task2', '/writing'])).toBe(
      '/writing/task2',
    );
  });
});

describe('FE-11B-01: resolveWritingDestination Validation Matrix', () => {
  it('resolves bare /writing, bare /writing/task2, Mock preflight query, and debug query params cleanly', () => {
    expect(resolveWritingDestination({ search: '' })).toEqual({
      ok: true,
      task: 'task2',
      module: 'academic',
      promptId: 'wt2-urban-transit-01',
      modeOverride: null,
    });

    expect(
      resolveWritingDestination({ fixedTask: 'task2', search: '' }),
    ).toEqual({
      ok: true,
      task: 'task2',
      module: 'academic',
      promptId: 'wt2-urban-transit-01',
      modeOverride: null,
    });

    expect(
      resolveWritingDestination({
        fixedTask: 'task2',
        search: '?mode=mock',
      }),
    ).toEqual({
      ok: true,
      task: 'task2',
      module: 'academic',
      promptId: 'wt2-urban-transit-01',
      modeOverride: 'mock',
    });

    expect(
      resolveWritingDestination({
        fixedTask: 'task2',
        search: '?fixture_scenario=overall_null&mode=obsolete_v0',
      }),
    ).toEqual({
      ok: true,
      task: 'task2',
      module: 'academic',
      promptId: 'wt2-urban-transit-01',
      modeOverride: null,
    });

    expect(
      resolveWritingDestination({
        fixedTask: 'task2',
        search: '?module=general',
      }),
    ).toEqual({
      ok: true,
      task: 'task2',
      module: 'general',
      promptId: 'wt2-remote-work-02',
      modeOverride: null,
    });

    expect(
      resolveWritingDestination({
        search: '?task=task1&module=general',
      }),
    ).toEqual({
      ok: true,
      task: 'task1',
      module: 'general',
      promptId: 'wt1-community-letter-02',
      modeOverride: null,
    });

    // Prompt-only deep links derive authoritative task and module from bank item
    expect(
      resolveWritingDestination({
        search: '?prompt=wt1-community-letter-02',
      }),
    ).toEqual({
      ok: true,
      task: 'task1',
      module: 'general',
      promptId: 'wt1-community-letter-02',
      modeOverride: null,
    });
  });

  it('round-trips every Writing bank item across all valid practice modes', () => {
    const writingItems = SYNTHETIC_QUESTION_BANK.filter(
      (p) => p.skill === 'writing',
    );
    expect(writingItems.length).toBeGreaterThanOrEqual(4);

    for (const item of writingItems) {
      for (const mode of ['daily', 'advanced', 'mock'] as const) {
        const href = buildWritingPracticeHref({
          task: item.task,
          promptId: item.id,
          module: item.module,
          mode,
        });
        const parsed = new URL(href, 'http://127.0.0.1');
        const fixedTask =
          parsed.pathname === '/writing/task2' ? 'task2' : undefined;
        const res = resolveWritingDestination({
          fixedTask,
          search: parsed.search,
        });
        expect(res).toEqual({
          ok: true,
          task: item.task,
          module: item.module,
          promptId: item.id,
          modeOverride: mode,
        });
      }
    }
  });

  it('rejects empty, unknown, non-writing, duplicate, route-conflicting, and inconsistent task/module/prompt URLs with zero em-dashes', () => {
    const invalidCases: Array<{
      label: string;
      fixedTask?: 'task2';
      search: string;
      expectedCode: WritingDestinationError['code'];
    }> = [
      {
        label: 'nonexistent prompt on /writing/task2',
        fixedTask: 'task2',
        search: '?prompt=nonexistent-prompt-999',
        expectedCode: 'unknown_prompt',
      },
      {
        label: 'Speaking prompt ID passed to Writing route',
        search: '?prompt=spk-p1-daily-routines-01',
        expectedCode: 'unknown_prompt',
      },
      {
        label: 'empty prompt parameter (?prompt=)',
        fixedTask: 'task2',
        search: '?prompt=',
        expectedCode: 'invalid_prompt',
      },
      {
        label: 'empty task parameter (?task=)',
        search: '?task=',
        expectedCode: 'invalid_task',
      },
      {
        label: 'bogus task parameter (?task=bogus)',
        search: '?task=bogus',
        expectedCode: 'invalid_task',
      },
      {
        label: 'empty module parameter (?module=)',
        search: '?module=',
        expectedCode: 'invalid_module',
      },
      {
        label: 'bogus module parameter (?module=bogus)',
        search: '?module=bogus',
        expectedCode: 'invalid_module',
      },
      {
        label: 'task=task1 on fixed /writing/task2 route',
        fixedTask: 'task2',
        search: '?task=task1',
        expectedCode: 'route_task_mismatch',
      },
      {
        label: 'Task 1 prompt on fixed /writing/task2 route without task=',
        fixedTask: 'task2',
        search: '?prompt=wt1-municipal-water-01',
        expectedCode: 'route_prompt_task_mismatch',
      },
      {
        label: 'task=task1 paired with a Task 2 prompt',
        search: '?task=task1&prompt=wt2-remote-work-02',
        expectedCode: 'task_prompt_mismatch',
      },
      {
        label: 'module=academic paired with a General Task 1 prompt',
        search: '?task=task1&module=academic&prompt=wt1-community-letter-02',
        expectedCode: 'module_prompt_mismatch',
      },
      {
        label: 'module=academic paired with General Task 2 prompt on /writing/task2',
        fixedTask: 'task2',
        search: '?module=academic&prompt=wt2-remote-work-02',
        expectedCode: 'module_prompt_mismatch',
      },
      {
        label: 'duplicate prompt query parameters',
        fixedTask: 'task2',
        search:
          '?prompt=wt2-urban-transit-01&prompt=wt2-remote-work-02',
        expectedCode: 'duplicate_param',
      },
      {
        label: 'conflicting prompt and promptId parameters',
        fixedTask: 'task2',
        search:
          '?prompt=wt2-urban-transit-01&promptId=wt2-remote-work-02',
        expectedCode: 'conflicting_prompt_param',
      },
      {
        label: 'conflicting duplicate mode parameters',
        fixedTask: 'task2',
        search: '?mode=daily&mode=mock',
        expectedCode: 'conflicting_mode_param',
      },
    ];

    for (const tc of invalidCases) {
      const res = resolveWritingDestination({
        fixedTask: tc.fixedTask,
        search: tc.search,
      });
      expect(res.ok, tc.label).toBe(false);
      if (!res.ok) {
        expect(res.code, tc.label).toBe(tc.expectedCode);
        expect(res.messageVi.includes('\u2014'), tc.label).toBe(false);
        expect(res.messageEn.includes('\u2014'), tc.label).toBe(false);
        expect(res.fallback, tc.label).toEqual({
          task: 'task2',
          module: 'academic',
          promptId: 'wt2-urban-transit-01',
        });
      }
    }
  });
});

describe('FE-11B-01: Strict 6-Step Validation-Before-Hydration & Scope-Nulling Lifecycle', () => {
  function createResumeDeskHarness(options?: {
    fixedTask?: 'task2';
    initialUserId?: string;
    initialSessionLoading?: boolean;
    storage?: MemoryStorage;
  }) {
    const storage = options?.storage ?? new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 200_000 });
    const loadedScopes: DraftScope[] = [];
    const savedKeys: string[] = [];

    const origSetItem = storage.setItem.bind(storage);
    storage.setItem = (k: string, v: string) => {
      savedKeys.push(k);
      origSetItem(k, v);
    };

    const origLoadDraft = store.loadDraft.bind(store);
    store.loadDraft = (scope: DraftScope) => {
      loadedScopes.push({ ...scope });
      return origLoadDraft(scope);
    };

    let status: 'pending' | 'valid' | 'invalid' = 'pending';
    let error: WritingDestinationError | null = null;
    let sessionLoading = options?.initialSessionLoading ?? false;
    let activeUserId = options?.initialUserId ?? 'user-A';
    let authEpoch = 1;
    let hydratedActorKey: string | null = null;
    let lastHydratedScopeKey = '';
    let taskKind: WritingTaskKind = options?.fixedTask ?? 'task2';
    let moduleKind: WritingModuleKind = 'academic';
    let selectedPromptId: string | null = null;
    let mode: PracticeMode = 'daily';
    let promptText = '';
    let answerText = '';
    let pendingUrlOverride: { hasOverride: boolean; mode: PracticeMode | null } =
      { hasOverride: false, mode: null };

    const getValidScope = (): DraftScope | null =>
      status === 'valid' && selectedPromptId !== null
        ? {
            userId: activeUserId,
            skill: 'writing',
            task: taskKind,
            promptId: selectedPromptId,
          }
        : null;

    const isSessionHydrating = () =>
      status === 'pending' ||
      sessionLoading ||
      hydratedActorKey !== `${activeUserId}::${authEpoch}`;

    const runHydrationEffect = () => {
      if (status === 'pending') {
        return;
      }
      const actorKey = `${activeUserId}::${authEpoch}`;
      const validScope = getValidScope();
      if (status === 'invalid' || !validScope) {
        lastHydratedScopeKey = '';
        promptText = '';
        answerText = '';
        if (!sessionLoading) {
          hydratedActorKey = actorKey;
        }
        return;
      }
      if (sessionLoading) {
        if (pendingUrlOverride.hasOverride && pendingUrlOverride.mode) {
          mode = pendingUrlOverride.mode;
        }
        return;
      }
      hydratedActorKey = actorKey;
      const scopeKey = `${validScope.userId}::${validScope.task}::${validScope.promptId}::${authEpoch}`;
      if (lastHydratedScopeKey === scopeKey) {
        return;
      }
      lastHydratedScopeKey = scopeKey;
      const consumed = pendingUrlOverride;
      pendingUrlOverride = { hasOverride: false, mode: null };

      const saved = store.loadDraft(validScope);
      if (saved) {
        promptText = saved.promptText;
        answerText = saved.answerText;
        mode =
          consumed.hasOverride && consumed.mode !== null
            ? consumed.mode
            : sanitizeWritingPracticeMode(saved.mode, 'daily');
        return;
      }
      promptText = findWritingBankPrompt(validScope.promptId)?.promptEn ?? '';
      answerText = '';
      if (consumed.hasOverride) {
        mode = consumed.mode ?? 'daily';
      }
    };

    return {
      store,
      storage,
      loadedScopes,
      savedKeys,
      getState: () => ({
        status,
        error,
        isSessionHydrating: isSessionHydrating(),
        isEditingLocked: isSessionHydrating() || status === 'invalid',
        taskKind,
        moduleKind,
        selectedPromptId,
        mode,
        promptText,
        answerText,
      }),
      runMountRenderBeforeUrlObserver: () => {
        runHydrationEffect();
      },
      applyUrlSearch: (rawSearch: string) => {
        lastHydratedScopeKey = '';
        const res = resolveWritingDestination({
          fixedTask: options?.fixedTask,
          search: rawSearch,
        });
        if (!res.ok) {
          status = 'invalid';
          error = res;
          selectedPromptId = null;
          pendingUrlOverride = { hasOverride: false, mode: null };
          runHydrationEffect();
          return;
        }
        status = 'valid';
        error = null;
        taskKind = res.task;
        moduleKind = res.module;
        selectedPromptId = res.promptId;
        pendingUrlOverride = { hasOverride: true, mode: res.modeOverride };
        runHydrationEffect();
      },
      settleSession: (userId: string, nextEpoch = authEpoch) => {
        activeUserId = userId;
        authEpoch = nextEpoch;
        sessionLoading = false;
        runHydrationEffect();
      },
      typeInEditor: (nextAnswer: string) => {
        const scope = getValidScope();
        if (!scope || isSessionHydrating() || status !== 'valid') return;
        answerText = nextAnswer;
        const persistedModule =
          findWritingBankPrompt(scope.promptId)?.module ?? moduleKind;
        store.saveDraft(scope, {
          mode,
          module: persistedModule,
          promptText,
          answerText: nextAnswer,
          status: nextAnswer.length === 0 ? 'unsaved' : 'saved_local',
        });
      },
      selectModeInDesk: (nextMode: PracticeMode) => {
        const scope = getValidScope();
        if (!scope || isSessionHydrating() || status !== 'valid') return;
        mode = nextMode;
        const persistedModule =
          findWritingBankPrompt(scope.promptId)?.module ?? moduleKind;
        store.saveDraft(scope, {
          mode: nextMode,
          module: persistedModule,
          promptText,
          answerText,
          status: answerText.length === 0 ? 'unsaved' : 'saved_local',
        });
      },
      selectPromptInDesk: (nextPromptId: string) => {
        if (isSessionHydrating()) return;
        const picked = findWritingBankPrompt(nextPromptId);
        if (!picked) return;
        if (options?.fixedTask === 'task2' && picked.task !== 'task2') return;
        if (status === 'invalid') {
          lastHydratedScopeKey = '';
          status = 'valid';
          error = null;
        }
        pendingUrlOverride = { hasOverride: false, mode: null };
        taskKind = options?.fixedTask ?? picked.task;
        moduleKind = picked.module;
        selectedPromptId = picked.id;
        runHydrationEffect();
      },
      simulateUnauthorized401: () => {
        const scope = getValidScope();
        if (status === 'valid' && scope && scope.userId !== GUEST_STORAGE_ACTOR_ID) {
          store.markUnsyncedOnRetryableFailure(scope);
        }
      },
      resetToValidDefaultDestination: () => {
        if (isSessionHydrating()) return;
        const nextTask: WritingTaskKind = options?.fixedTask ?? 'task2';
        const nextModule: WritingModuleKind = 'academic';
        const fallback = pickDefaultWritingPrompt(nextTask, nextModule);
        status = 'valid';
        error = null;
        lastHydratedScopeKey = '';
        pendingUrlOverride = { hasOverride: true, mode: null };
        taskKind = nextTask;
        moduleKind = nextModule;
        selectedPromptId = fallback.id;
        runHydrationEffect();
      },
    };
  }

  it('never loads or writes default wt2-urban-transit-01 on SPA entry when sessionLoading is already false, and hydrates non-default or Task 1 destination directly', () => {
    const sharedStorage = new MemoryStorage();
    const seedStore = new IsolatedDraftStore({
      storage: sharedStorage,
      now: () => 200_000,
    });
    seedStore.saveDraft(
      {
        userId: 'user-A',
        skill: 'writing',
        task: 'task1',
        promptId: 'wt1-community-letter-02',
      },
      {
        mode: 'advanced',
        module: 'general',
        promptText: 'Prompt letter',
        answerText: 'synthetic_input; not an accuracy measurement. Task 1 General draft.',
        status: 'saved_local',
      },
    );

    const desk = createResumeDeskHarness({
      initialUserId: 'user-A',
      initialSessionLoading: false,
      storage: sharedStorage,
    });

    // Render #1 before <Suspense> URL observer runs: status='pending' blocks hydration!
    desk.runMountRenderBeforeUrlObserver();
    expect(desk.loadedScopes).toEqual([]);
    expect(desk.savedKeys).toEqual([]);
    expect(desk.getState().isEditingLocked).toBe(true);

    // URL observer commits Task 1 General URL -> hydrates ONLY wt1-community-letter-02
    desk.applyUrlSearch(
      '?task=task1&module=general&prompt=wt1-community-letter-02&mode=advanced',
    );
    expect(desk.loadedScopes).toEqual([
      {
        userId: 'user-A',
        skill: 'writing',
        task: 'task1',
        promptId: 'wt1-community-letter-02',
      },
    ]);
    expect(desk.savedKeys).toEqual([]);
    expect(desk.getState()).toMatchObject({
      status: 'valid',
      isSessionHydrating: false,
      isEditingLocked: false,
      taskKind: 'task1',
      moduleKind: 'general',
      selectedPromptId: 'wt1-community-letter-02',
      mode: 'advanced',
      answerText:
        'synthetic_input; not an accuracy measurement. Task 1 General draft.',
    });
  });

  it('protects saved default draft from loads, edits, mode writes, and 401 mutations while invalid-destination-alert is active, and recovers cleanly on reset or valid prompt selection', () => {
    const sharedStorage = new MemoryStorage();
    const seedStore = new IsolatedDraftStore({
      storage: sharedStorage,
      now: () => 200_000,
    });
    seedStore.saveDraft(
      {
        userId: 'user-A',
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      },
      {
        mode: 'daily',
        module: 'academic',
        promptText: 'Urban prompt',
        answerText: 'PROTECTED_DEFAULT_DRAFT',
        status: 'saved_local',
      },
    );

    const desk = createResumeDeskHarness({
      fixedTask: 'task2',
      initialUserId: 'user-A',
      initialSessionLoading: false,
      storage: sharedStorage,
    });

    desk.applyUrlSearch('?prompt=nonexistent-prompt-999');
    expect(desk.getState()).toMatchObject({
      status: 'invalid',
      isSessionHydrating: false,
      isEditingLocked: true,
      selectedPromptId: null,
      answerText: '',
    });
    expect(desk.loadedScopes).toEqual([]);

    // Attempted edits, mode clicks, and 401 unauthorized events while invalid MUST NOT touch PROTECTED_DEFAULT_DRAFT
    desk.typeInEditor('OVERWRITE_ATTEMPT');
    desk.selectModeInDesk('mock');
    desk.simulateUnauthorized401();
    expect(desk.savedKeys).toEqual([]);
    expect(
      seedStore.loadDraft({
        userId: 'user-A',
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      })?.answerText,
    ).toBe('PROTECTED_DEFAULT_DRAFT');
    expect(
      seedStore.loadDraft({
        userId: 'user-A',
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      })?.status,
    ).toBe('saved_local');

    // Recovery via reset-valid-destination-button restores PROTECTED_DEFAULT_DRAFT intact
    desk.resetToValidDefaultDestination();
    expect(desk.getState()).toMatchObject({
      status: 'valid',
      isEditingLocked: false,
      selectedPromptId: 'wt2-urban-transit-01',
      answerText: 'PROTECTED_DEFAULT_DRAFT',
    });

    // Navigate to another invalid URL on /writing/task2, then recover by selecting wt2-remote-work-02 directly
    desk.applyUrlSearch('?module=academic&prompt=wt2-remote-work-02');
    expect(desk.getState().status).toBe('invalid');
    expect(desk.getState().answerText).toBe('');

    desk.selectPromptInDesk('wt2-remote-work-02');
    expect(desk.getState()).toMatchObject({
      status: 'valid',
      isEditingLocked: false,
      taskKind: 'task2',
      moduleKind: 'general',
      selectedPromptId: 'wt2-remote-work-02',
      answerText: '',
    });
  });

  it('consumes URL modeOverride once after delayed session hydration, preserves in-desk Mock selection across empty prompts, and isolates User A vs User B resume URLs', () => {
    const sharedStorage = new MemoryStorage();
    const seedStore = new IsolatedDraftStore({
      storage: sharedStorage,
      now: () => 200_000,
    });
    seedStore.saveDraft(
      {
        userId: 'user-A',
        skill: 'writing',
        task: 'task2',
        promptId: 'wt2-remote-work-02',
      },
      {
        mode: 'daily',
        module: 'general',
        promptText: 'Remote prompt',
        answerText: 'synthetic_input; not an accuracy measurement. User A private draft.',
        status: 'saved_local',
      },
    );

    // Delayed /api/v1/auth/me (sessionLoading=true initially): pendingUrlOverride must survive until session settles
    const deskA = createResumeDeskHarness({
      fixedTask: 'task2',
      initialUserId: GUEST_STORAGE_ACTOR_ID,
      initialSessionLoading: true,
      storage: sharedStorage,
    });
    deskA.applyUrlSearch(
      '?task=task2&module=general&prompt=wt2-remote-work-02&mode=advanced',
    );
    expect(deskA.getState().isSessionHydrating).toBe(true);
    expect(deskA.getState().answerText).toBe('');

    deskA.settleSession('user-A', 1);
    expect(deskA.getState()).toMatchObject({
      status: 'valid',
      isSessionHydrating: false,
      selectedPromptId: 'wt2-remote-work-02',
      mode: 'advanced',
      answerText:
        'synthetic_input; not an accuracy measurement. User A private draft.',
    });

    // User A switches mode in-desk to 'mock', then switches in-desk to empty wt2-urban-transit-01 -> keeps 'mock'
    deskA.selectModeInDesk('mock');
    deskA.selectPromptInDesk('wt2-urban-transit-01');
    expect(deskA.getState()).toMatchObject({
      selectedPromptId: 'wt2-urban-transit-01',
      moduleKind: 'academic',
      mode: 'mock',
      answerText: '',
    });

    // User B opening User A's exact resume URL gets empty editor ('') with zero cross-user leak
    const deskB = createResumeDeskHarness({
      fixedTask: 'task2',
      initialUserId: 'user-B',
      initialSessionLoading: false,
      storage: sharedStorage,
    });
    deskB.applyUrlSearch(
      '?task=task2&module=general&prompt=wt2-remote-work-02&mode=daily',
    );
    expect(deskB.getState()).toMatchObject({
      status: 'valid',
      selectedPromptId: 'wt2-remote-work-02',
      answerText: '',
    });
  });
});
