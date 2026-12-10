import { describe, expect, it, vi } from 'vitest';
import {
  IdempotencyCoordinator,
  IsolatedDraftStore,
  MemoryStorage,
  ScopedDraftAutosaveScheduler,
  canonicalJsonStringify,
} from '@/lib/draft-idempotency';
import { StatefulFixtureEngine } from '@/lib/fixture-engine';
import {
  reconcileTextareaEditPreservingCrlf,
  segmentSubmissionWithEvidence,
  spliceRawPastePreservingCrlf,
} from '@/lib/unicode-evidence';

describe('FE-001: Fail-Closed Per-User Cloud Consent Preference', () => {
  it('defaults fail-closed (false) before hydration, when unset, or when corrupted, and isolates User A vs User B vs Guest', () => {
    const storage = new MemoryStorage();
    const store = new IsolatedDraftStore({ storage, now: () => 20_000 });

    const guestScope = { kind: 'guest' as const };
    const userAScope = { kind: 'user' as const, userId: 'user_A' };
    const userBScope = { kind: 'user' as const, userId: 'user_B' };

    // Unset -> fail-closed false everywhere
    expect(store.loadCloudConsentPreference(guestScope)).toBe(false);
    expect(store.loadCloudConsentPreference(userAScope)).toBe(false);
    expect(store.loadCloudConsentPreference(userBScope)).toBe(false);

    // User A opts in (true), User B explicitly opts out (false)
    store.saveCloudConsentPreference(userAScope, true);
    store.saveCloudConsentPreference(userBScope, false);

    // Before hydration completes -> STILL fail-closed false even for User A!
    expect(
      store.loadCloudConsentPreference(userAScope, { isHydrating: true }),
    ).toBe(false);

    // After hydration -> User A is true, User B is false, Guest is false
    expect(store.loadCloudConsentPreference(userAScope)).toBe(true);
    expect(store.loadCloudConsentPreference(userBScope)).toBe(false);
    expect(store.loadCloudConsentPreference(guestScope)).toBe(false);

    // Routine logout wipe removes User A's PII drafts/history while retaining User A's non-PII consent choice
    store.saveDraft(
      { userId: 'user_A', skill: 'writing', task: 'task2', promptId: 'p1' },
      {
        mode: 'daily',
        promptText: 'P',
        answerText: 'Draft text',
        status: 'saved_local',
      },
    );
    store.wipeOnLogout('user_A');
    expect(
      store.loadDraft({
        userId: 'user_A',
        skill: 'writing',
        task: 'task2',
        promptId: 'p1',
      }),
    ).toBeNull();
    expect(store.loadCloudConsentPreference(userAScope)).toBe(true);
    expect(store.loadCloudConsentPreference(userBScope)).toBe(false);

    // Explicit local wipe with includeConsent resets User A back to fail-closed false without touching User B
    store.saveCloudConsentPreference(userBScope, true);
    store.wipeScope(userAScope, { includeConsent: true });
    expect(store.loadCloudConsentPreference(userAScope)).toBe(false);
    expect(store.loadCloudConsentPreference(userBScope)).toBe(true);

    // Corrupted JSON in storage fails closed to false
    storage.setItem('ielts_ai_lab:v1:consent:user:user_B', '{corrupted');
    expect(store.loadCloudConsentPreference(userBScope)).toBe(false);
  });
});

describe('FE-005: Empty Draft Deletion Persistence, Stale Debounce Cancellation, and Raw CRLF + Unicode Reconciliation', () => {
  it('persists empty cleared drafts across reload and cancels stale debounced callbacks on clear, unmount, and account switch', () => {
    vi.useFakeTimers();
    try {
      const storage = new MemoryStorage();
      const store = new IsolatedDraftStore({ storage, now: () => 30_000 });
      const scheduler = new ScopedDraftAutosaveScheduler({
        store,
        debounceMs: 300,
      });

      const scopeA = {
        userId: 'user_A',
        skill: 'writing' as const,
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      };
      const scopeOtherPrompt = {
        userId: 'user_A',
        skill: 'writing' as const,
        task: 'task2',
        promptId: 'wt2-remote-work-02',
      };

      // Save another prompt's draft to ensure clearing p1 NEVER deletes p2
      store.saveDraft(scopeOtherPrompt, {
        mode: 'daily',
        promptText: 'Prompt 2',
        answerText: 'Keep other prompt draft intact.',
        status: 'saved_local',
      });

      // Save initial draft on p1
      store.saveDraft(scopeA, {
        mode: 'daily',
        promptText: 'Prompt 1',
        answerText: 'Initial persisted essay.',
        status: 'saved_local',
      });
      expect(store.listActiveDraftsForUser('user_A')).toHaveLength(2);

      // User types more (debounced save scheduled for t+300ms)...
      scheduler.scheduleSave(scopeA, {
        mode: 'daily',
        promptText: 'Prompt 1',
        answerText: 'Initial persisted essay plus extra words before clear',
        status: 'saved_local',
      });

      // ...then BEFORE 300ms elapses, user deletes all text via keyboard!
      scheduler.saveImmediate(scopeA, {
        mode: 'daily',
        promptText: 'Prompt 1',
        answerText: '',
        status: 'unsaved',
      });

      // Advance past debounce window -> stale debounced callback MUST NOT resurrect deleted text!
      vi.advanceTimersByTime(1000);

      const reloaded = store.loadDraft(scopeA);
      expect(reloaded?.answerText ?? '').toBe('');
      // Active non-empty draft list for Overview excludes empty cleared draft, keeping other prompt intact
      const activeList = store.listActiveDraftsForUser('user_A');
      expect(activeList).toHaveLength(1);
      expect(activeList[0]?.promptId).toBe('wt2-remote-work-02');

      // Schedule another edit, then simulate unmount / account switch cancellation before debounce fires
      scheduler.scheduleSave(scopeA, {
        mode: 'daily',
        promptText: 'Prompt 1',
        answerText: 'Ghost edit before unmount/logout',
        status: 'saved_local',
      });
      scheduler.cancelAll();
      vi.advanceTimersByTime(1000);

      expect(store.loadDraft(scopeA)?.answerText ?? '').toBe('');
    } finally {
      vi.useRealTimers();
    }
  });

  it('preserves untouched raw CRLF, Vietnamese NFD combining marks, and non-BMP emojis across edits and mid-text pastes', () => {
    const rawLoaded =
      'synthetic_input; not an accuracy measurement\r\n' +
      'In Vie\u0323\u0302t Nam 🌍, public transport improves mobility.\r\n' +
      'Reliable transit lowers household expenses 📊.';

    // Browser <textarea> normalizes CRLF -> LF in DOM value when user edits "improves" -> "greatly improves"
    const browserNormalizedAfterEdit = rawLoaded
      .replace(/\r\n/g, '\n')
      .replace('improves mobility.', 'greatly improves mobility.');

    const reconciled = reconcileTextareaEditPreservingCrlf(
      rawLoaded,
      browserNormalizedAfterEdit,
    );

    expect(reconciled).toBe(
      'synthetic_input; not an accuracy measurement\r\n' +
        'In Vie\u0323\u0302t Nam 🌍, public transport greatly improves mobility.\r\n' +
        'Reliable transit lowers household expenses 📊.',
    );

    // Appending at end also keeps all prior CRLF intact
    const domAppended =
      reconciled.replace(/\r\n/g, '\n') + ' Conclusion sentence.';
    const reconciledAppended = reconcileTextareaEditPreservingCrlf(
      reconciled,
      domAppended,
    );
    expect(reconciledAppended.match(/\r\n/g)?.length).toBe(2);
    expect(reconciledAppended.endsWith('Conclusion sentence.')).toBe(true);

    // Pasting CRLF snippet into middle of non-empty text preserves CRLF in BOTH existing and pasted text
    const domView = reconciledAppended.replace(/\r\n/g, '\n');
    const insertAtDomIdx = domView.indexOf('Reliable transit');
    const pastedSnippet = 'Extra clause 🚀.\r\n';
    const afterPaste = spliceRawPastePreservingCrlf(
      reconciledAppended,
      insertAtDomIdx,
      insertAtDomIdx,
      pastedSnippet,
    );
    expect(afterPaste.match(/\r\n/g)?.length).toBe(3);
    expect(afterPaste).toContain('improves mobility.\r\nExtra clause 🚀.\r\nReliable transit');

    // Verify 0-based Unicode code-point quote slicing & <mark> segmentation remains 100% exact
    const cps = Array.from(afterPaste);
    const targetQuote = 'Vie\u0323\u0302t Nam 🌍';
    const targetCps = Array.from(targetQuote);
    let startCp = -1;
    for (let i = 0; i <= cps.length - targetCps.length; i++) {
      if (cps.slice(i, i + targetCps.length).join('') === targetQuote) {
        startCp = i;
        break;
      }
    }
    expect(startCp).toBeGreaterThan(0);
    const endCp = startCp + targetCps.length;

    const seg = segmentSubmissionWithEvidence(afterPaste, [
      {
        id: 'ev-lr-1',
        criterion: 'LR',
        quote: targetQuote,
        start: startCp,
        end: endCp,
      },
    ]);
    expect(seg.failures).toHaveLength(0);
    expect(seg.validSpans).toHaveLength(1);
    expect(seg.segments.map((s) => s.text).join('')).toBe(afterPaste);

    // Deleting everything returns ''
    expect(reconcileTextareaEditPreservingCrlf(afterPaste, '')).toBe('');
  });
});

describe('INT-003: Full-Payload Canonical Idempotency Across Submissions, Assessments, and Disputes', () => {
  it('reuses Idempotency-Key on identical wire payload and rotates cleanly on ANY field mutation (locale, consent, reported_band, evidence_id, submission_id)', async () => {
    const storage = new MemoryStorage();
    const idemp = new IdempotencyCoordinator({ storage, now: () => 50_000 });
    const scope = {
      userId: '01939b10-4a00-7000-8000-000000000001',
      skill: 'writing' as const,
      task: 'task2',
      promptId: 'wt2-urban-transit-01',
    };

    expect(canonicalJsonStringify({ b: 1, a: { y: true, x: null } })).toBe(
      canonicalJsonStringify({ a: { x: null, y: true }, b: 1 }),
    );

    const baseSub = {
      skill: 'writing' as const,
      task: 'task2' as const,
      mode: 'daily' as const,
      prompt: 'Prompt EN',
      answer: 'Answer with Vie\u0323\u0302t Nam 🌍\r\nLine 2.',
      consent: { cloud_text: false },
      provider_id: 'deterministic-synthetic-stub',
      locale: 'vi' as const,
    };

    const intent1 = idemp.getOrMintSubmissionIntent(scope, baseSub);
    const intent1Replay = idemp.getOrMintSubmissionIntent(scope, { ...baseSub });
    expect(intent1Replay.submissionKey).toBe(intent1.submissionKey);

    // Mutating locale ('vi' -> 'en') MUST rotate key!
    const intentLocaleChanged = idemp.getOrMintSubmissionIntent(scope, {
      ...baseSub,
      locale: 'en',
    });
    expect(intentLocaleChanged.submissionKey).not.toBe(intent1.submissionKey);
    expect(intentLocaleChanged.submissionId).toBeNull();

    // Mutating consent.cloud_text (false -> true) MUST rotate key!
    const intentConsentChanged = idemp.getOrMintSubmissionIntent(scope, {
      ...baseSub,
      consent: { cloud_text: true },
    });
    expect(intentConsentChanged.submissionKey).not.toBe(intent1.submissionKey);
    expect(intentConsentChanged.submissionKey).not.toBe(
      intentLocaleChanged.submissionKey,
    );

    // Assessment key binds strictly to submission_id
    const assKey1 = idemp.getOrMintAssessmentKey(scope.userId, {
      submission_id: 'sub-001',
    });
    expect(
      idemp.getOrMintAssessmentKey(scope.userId, { submission_id: 'sub-001' }),
    ).toBe(assKey1);
    const assKey2 = idemp.getOrMintAssessmentKey(scope.userId, {
      submission_id: 'sub-002',
    });
    expect(assKey2).not.toBe(assKey1);

    // Dispute key includes ALL wire fields (criterion, reason, description, evidence_id, reference_kind, reported_band)
    const dspBase = {
      criterion: 'TR' as const,
      reason: 'prior_band_higher',
      description: 'Detailed dispute note for calibration audit.',
      evidence_id: 'ev-tr-1',
      reference_kind: 'self_report' as const,
      reported_band: 7.0 as const,
    };
    const dspKey1 = idemp.getOrMintDisputeKey({
      userId: scope.userId,
      assessmentId: 'ass-100',
      payload: dspBase,
    });
    expect(
      idemp.getOrMintDisputeKey({
        userId: scope.userId,
        assessmentId: 'ass-100',
        payload: { ...dspBase },
      }),
    ).toBe(dspKey1);

    // Mutating reported_band (7.0 -> 7.5) MUST rotate dispute key!
    const dspKeyBandMutated = idemp.getOrMintDisputeKey({
      userId: scope.userId,
      assessmentId: 'ass-100',
      payload: { ...dspBase, reported_band: 7.5 },
    });
    expect(dspKeyBandMutated).not.toBe(dspKey1);

    // Mutating evidence_id ('ev-tr-1' -> 'ev-tr-2' or null) MUST rotate dispute key!
    const dspKeyEvMutated = idemp.getOrMintDisputeKey({
      userId: scope.userId,
      assessmentId: 'ass-100',
      payload: { ...dspBase, evidence_id: 'ev-tr-2' },
    });
    expect(dspKeyEvMutated).not.toBe(dspKey1);
    expect(dspKeyEvMutated).not.toBe(dspKeyBandMutated);

    // Verify against StatefulFixtureEngine: reusing old key with mutated locale or reported_band returns 409 idempotency_conflict,
    // whereas using rotated key succeeds without 409!
    const engine = new StatefulFixtureEngine();
    const client = engine.createClient();

    const subA = await client.createSubmission(baseSub, intent1.submissionKey);
    expect(subA.ok).toBe(true);

    // Reusing old key with mutated locale -> 409 idempotency_conflict
    const subConflict = await client.createSubmission(
      { ...baseSub, locale: 'en' },
      intent1.submissionKey,
    );
    expect(subConflict.ok).toBe(false);
    if (!subConflict.ok) {
      expect(subConflict.error.httpStatus).toBe(409);
      expect(subConflict.error.code).toBe('idempotency_conflict');
    }

    // Using rotated key from getOrMintSubmissionIntent -> 201!
    const subRotated = await client.createSubmission(
      { ...baseSub, locale: 'en' },
      intentLocaleChanged.submissionKey,
    );
    expect(subRotated.ok).toBe(true);
  });
});
