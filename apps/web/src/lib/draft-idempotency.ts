/**
 * Per-user, per-prompt isolated draft store, word counter, stable timer model,
 * and single-flight Idempotency-Key coordinator.
 */

import type { PracticeMode } from '@/lib/contracts';

export type DraftSaveStatus =
  | 'unsaved'
  | 'saved_local'
  | 'unsynced'
  | 'submitted';

export type DraftSkillKind = 'writing' | 'speaking';

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
  key(index: number): string | null;
  readonly length: number;
}

export class MemoryStorage implements StorageLike {
  private map = new Map<string, string>();
  get length(): number {
    return this.map.size;
  }
  getItem(key: string): string | null {
    return this.map.has(key) ? (this.map.get(key) ?? null) : null;
  }
  setItem(key: string, value: string): void {
    this.map.set(key, String(value));
  }
  removeItem(key: string): void {
    this.map.delete(key);
  }
  key(index: number): string | null {
    return Array.from(this.map.keys())[index] ?? null;
  }
}

export interface DraftScope {
  userId: string;
  skill: DraftSkillKind;
  task: string;
  promptId: string;
}

export interface PersistedDraftRecord {
  version: 1;
  userId: string;
  skill: DraftSkillKind;
  task: string;
  promptId: string;
  mode: PracticeMode;
  module?: 'academic' | 'general';
  promptText: string;
  answerText: string;
  status: DraftSaveStatus;
  startedAtMs: number;
  elapsedBeforePauseMs: number;
  updatedAtMs: number;
  expiresAtMs: number;
  submissionId: string | null;
  assessmentId: string | null;
  jobId: string | null;
}

export interface IdempotencyIntentRecord {
  userId: string;
  promptId: string;
  intentHash: string;
  submissionKey: string;
  assessmentKey: string;
  submissionId: string | null;
  assessmentId: string | null;
  jobId: string | null;
  createdAtMs: number;
  expiresAtMs: number;
}

export interface LocalHistorySummary {
  assessmentId: string;
  submissionId: string;
  jobId: string;
  skill: DraftSkillKind;
  task: string;
  mode: PracticeMode;
  protocol: string;
  promptTitle: string;
  rawPrompt: string;
  rawAnswer: string;
  overallEstimate: number | null;
  quality: string;
  createdAtIso: string;
}

const DRAFT_KEY_PREFIX = 'ielts_ai_lab:v1:draft:';
const IDEMP_KEY_PREFIX = 'ielts_ai_lab:v1:idemp:';
const USER_PREF_PREFIX = 'ielts_ai_lab:v1:userpref:';
const HISTORY_PREFIX = 'ielts_ai_lab:v1:history:';
const VOCAB_PREFIX = 'ielts_ai_lab:v1:vocab:';
const DEFAULT_TTL_MS = 12 * 60 * 60 * 1000;

const FORBIDDEN_SECRET_PATTERNS = [
  /api[_-]?key/i,
  /azure[_-]?key/i,
  /byok/i,
  /authorization/i,
  /bearer\s+[a-z0-9._-]+/i,
  /secret/i,
];

export function computeIntentFingerprint(parts: {
  userId: string;
  skill: DraftSkillKind;
  task: string;
  mode: PracticeMode;
  prompt: string;
  answer: string;
  providerId?: string | null;
}): string {
  const payload = JSON.stringify([
    parts.userId,
    parts.skill,
    parts.task,
    parts.mode,
    parts.prompt,
    parts.answer,
    parts.providerId ?? '',
  ]);
  let h1 = 0xdeadbeef ^ payload.length;
  let h2 = 0x41c6ce57 ^ payload.length;
  for (let i = 0; i < payload.length; i++) {
    const ch = payload.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 =
    Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^
    Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 =
    Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^
    Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (
    (h2 >>> 0).toString(16).padStart(8, '0') +
    (h1 >>> 0).toString(16).padStart(8, '0')
  );
}

export function countWritingWords(text: string): number {
  if (!text) return 0;
  const tokens = text.trim().split(/\s+/u);
  let count = 0;
  for (const token of tokens) {
    if (token.length > 0 && /[\p{L}\p{N}]/u.test(token)) {
      count += 1;
    }
  }
  return count;
}

export function computeStableElapsedSeconds(
  startedAtMs: number | null,
  elapsedBeforePauseMs: number,
  nowMs: number,
  isRunning: boolean,
): number {
  const activeDelta =
    isRunning && startedAtMs !== null ? Math.max(0, nowMs - startedAtMs) : 0;
  return Math.floor((Math.max(0, elapsedBeforePauseMs) + activeDelta) / 1000);
}

export function formatMinutesSeconds(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function assertSafeUserId(userId: string): void {
  if (typeof userId !== 'string' || userId.trim().length === 0) {
    throw new Error('User-scoped storage operation requires a non-empty userId');
  }
}

function assertZeroSecretsInMetadata(extraKeys?: Record<string, unknown>): void {
  if (!extraKeys) return;
  for (const key of Object.keys(extraKeys)) {
    if (FORBIDDEN_SECRET_PATTERNS.some((re) => re.test(key))) {
      throw new Error(
        `Security policy violation: forbidden secret property '${key}' cannot be written to browser storage`,
      );
    }
  }
}

function buildDraftStorageKey(scope: DraftScope): string {
  assertSafeUserId(scope.userId);
  return `${DRAFT_KEY_PREFIX}${encodeURIComponent(scope.userId)}:${encodeURIComponent(scope.skill)}:${encodeURIComponent(scope.task)}:${encodeURIComponent(scope.promptId)}`;
}

function buildIdempStorageKey(scope: DraftScope): string {
  assertSafeUserId(scope.userId);
  return `${IDEMP_KEY_PREFIX}${encodeURIComponent(scope.userId)}:${encodeURIComponent(scope.skill)}:${encodeURIComponent(scope.task)}:${encodeURIComponent(scope.promptId)}`;
}

export class IsolatedDraftStore {
  private readonly storage: StorageLike;
  private readonly ttlMs: number;
  private readonly now: () => number;

  constructor(options: {
    storage: StorageLike;
    ttlMs?: number;
    now?: () => number;
  }) {
    this.storage = options.storage;
    this.ttlMs = options.ttlMs ?? DEFAULT_TTL_MS;
    this.now = options.now ?? (() => Date.now());
  }

  saveDraft(
    scope: DraftScope,
    input: {
      mode: PracticeMode;
      module?: 'academic' | 'general';
      promptText: string;
      answerText: string;
      status: DraftSaveStatus;
      startedAtMs?: number;
      elapsedBeforePauseMs?: number;
      submissionId?: string | null;
      assessmentId?: string | null;
      jobId?: string | null;
      extraCheck?: Record<string, unknown>;
    },
  ): PersistedDraftRecord {
    assertZeroSecretsInMetadata(input.extraCheck);
    const key = buildDraftStorageKey(scope);
    const nowMs = this.now();
    const existing = this.loadDraft(scope);

    const record: PersistedDraftRecord = {
      version: 1,
      userId: scope.userId,
      skill: scope.skill,
      task: scope.task,
      promptId: scope.promptId,
      mode: input.mode,
      module: input.module ?? existing?.module ?? 'academic',
      promptText: input.promptText,
      answerText: input.answerText,
      status: input.status,
      startedAtMs: input.startedAtMs ?? existing?.startedAtMs ?? nowMs,
      elapsedBeforePauseMs:
        input.elapsedBeforePauseMs ?? existing?.elapsedBeforePauseMs ?? 0,
      updatedAtMs: nowMs,
      expiresAtMs: nowMs + this.ttlMs,
      submissionId:
        input.submissionId !== undefined
          ? input.submissionId
          : (existing?.submissionId ?? null),
      assessmentId:
        input.assessmentId !== undefined
          ? input.assessmentId
          : (existing?.assessmentId ?? null),
      jobId: input.jobId !== undefined ? input.jobId : (existing?.jobId ?? null),
    };

    this.storage.setItem(key, JSON.stringify(record));
    return record;
  }

  loadDraft(scope: DraftScope): PersistedDraftRecord | null {
    const key = buildDraftStorageKey(scope);
    const raw = this.storage.getItem(key);
    if (!raw) return null;

    try {
      const parsed = JSON.parse(raw) as PersistedDraftRecord;
      if (
        !parsed ||
        parsed.version !== 1 ||
        parsed.userId !== scope.userId ||
        parsed.promptId !== scope.promptId
      ) {
        this.storage.removeItem(key);
        return null;
      }
      if (this.now() >= parsed.expiresAtMs) {
        this.storage.removeItem(key);
        return null;
      }
      return parsed;
    } catch {
      this.storage.removeItem(key);
      return null;
    }
  }

  listActiveDraftsForUser(userId: string): PersistedDraftRecord[] {
    assertSafeUserId(userId);
    const prefix = `${DRAFT_KEY_PREFIX}${encodeURIComponent(userId)}:`;
    const nowMs = this.now();
    const records: PersistedDraftRecord[] = [];
    for (let i = 0; i < this.storage.length; i++) {
      const k = this.storage.key(i);
      if (!k || !k.startsWith(prefix)) continue;
      const raw = this.storage.getItem(k);
      if (!raw) continue;
      try {
        const parsed = JSON.parse(raw) as PersistedDraftRecord;
        if (parsed && parsed.userId === userId && nowMs < parsed.expiresAtMs) {
          records.push(parsed);
        }
      } catch {
        // ignore invalid
      }
    }
    return records.sort((a, b) => b.updatedAtMs - a.updatedAtMs);
  }

  markUnsyncedOnRetryableFailure(scope: DraftScope): PersistedDraftRecord | null {
    const existing = this.loadDraft(scope);
    if (!existing) return null;
    return this.saveDraft(scope, {
      mode: existing.mode,
      module: existing.module,
      promptText: existing.promptText,
      answerText: existing.answerText,
      status: 'unsynced',
      startedAtMs: existing.startedAtMs,
      elapsedBeforePauseMs: existing.elapsedBeforePauseMs,
      submissionId: existing.submissionId,
      assessmentId: existing.assessmentId,
      jobId: existing.jobId,
    });
  }

  markSubmitted(
    scope: DraftScope,
    ids: { submissionId: string; assessmentId: string; jobId: string },
  ): PersistedDraftRecord | null {
    const existing = this.loadDraft(scope);
    if (!existing) return null;
    return this.saveDraft(scope, {
      mode: existing.mode,
      module: existing.module,
      promptText: existing.promptText,
      answerText: existing.answerText,
      status: 'submitted',
      startedAtMs: existing.startedAtMs,
      elapsedBeforePauseMs: existing.elapsedBeforePauseMs,
      submissionId: ids.submissionId,
      assessmentId: ids.assessmentId,
      jobId: ids.jobId,
    });
  }

  saveUserTargetBand(
    userId: string,
    prefs: { targetBand: number | null; priorBand: number | null },
  ): void {
    assertSafeUserId(userId);
    const key = `${USER_PREF_PREFIX}${encodeURIComponent(userId)}`;
    this.storage.setItem(key, JSON.stringify(prefs));
  }

  loadUserTargetBand(userId: string): {
    targetBand: number | null;
    priorBand: number | null;
  } {
    assertSafeUserId(userId);
    const key = `${USER_PREF_PREFIX}${encodeURIComponent(userId)}`;
    const raw = this.storage.getItem(key);
    if (!raw) return { targetBand: null, priorBand: null };
    try {
      const parsed = JSON.parse(raw) as {
        targetBand?: number | null;
        priorBand?: number | null;
      };
      return {
        targetBand: typeof parsed.targetBand === 'number' ? parsed.targetBand : null,
        priorBand: typeof parsed.priorBand === 'number' ? parsed.priorBand : null,
      };
    } catch {
      return { targetBand: null, priorBand: null };
    }
  }

  appendUserHistory(userId: string, item: LocalHistorySummary): void {
    assertSafeUserId(userId);
    const key = `${HISTORY_PREFIX}${encodeURIComponent(userId)}`;
    const list = this.loadUserHistory(userId);
    const filtered = list.filter((x) => x.assessmentId !== item.assessmentId);
    filtered.unshift(item);
    this.storage.setItem(key, JSON.stringify(filtered.slice(0, 50)));
  }

  loadUserHistory(userId: string): LocalHistorySummary[] {
    assertSafeUserId(userId);
    const key = `${HISTORY_PREFIX}${encodeURIComponent(userId)}`;
    const raw = this.storage.getItem(key);
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? (parsed as LocalHistorySummary[]) : [];
    } catch {
      return [];
    }
  }

  saveUserVocabItems(
    userId: string,
    items: readonly {
      id: string;
      term: string;
      collocationEn: string;
      meaningVi: string;
      exampleEn: string;
      sourceTag: string;
    }[],
  ): void {
    assertSafeUserId(userId);
    const key = `${VOCAB_PREFIX}${encodeURIComponent(userId)}`;
    this.storage.setItem(key, JSON.stringify(items));
  }

  loadUserVocabItems(userId: string): {
    id: string;
    term: string;
    collocationEn: string;
    meaningVi: string;
    exampleEn: string;
    sourceTag: string;
  }[] {
    assertSafeUserId(userId);
    const key = `${VOCAB_PREFIX}${encodeURIComponent(userId)}`;
    const raw = this.storage.getItem(key);
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  wipeOnLogout(userId?: string): number {
    const keysToDelete: string[] = [];
    const prefixes = userId
      ? [
          `${DRAFT_KEY_PREFIX}${encodeURIComponent(userId)}:`,
          `${IDEMP_KEY_PREFIX}${encodeURIComponent(userId)}:`,
          `${IDEMP_KEY_PREFIX}dispute:${encodeURIComponent(userId)}:`,
          `${USER_PREF_PREFIX}${encodeURIComponent(userId)}`,
          `${HISTORY_PREFIX}${encodeURIComponent(userId)}`,
          `${VOCAB_PREFIX}${encodeURIComponent(userId)}`,
        ]
      : [
          DRAFT_KEY_PREFIX,
          IDEMP_KEY_PREFIX,
          USER_PREF_PREFIX,
          HISTORY_PREFIX,
          VOCAB_PREFIX,
        ];

    for (let i = 0; i < this.storage.length; i++) {
      const k = this.storage.key(i);
      if (!k) continue;
      if (prefixes.some((p) => k.startsWith(p))) {
        keysToDelete.push(k);
      }
    }
    for (const k of keysToDelete) {
      this.storage.removeItem(k);
    }
    return keysToDelete.length;
  }
}

export class IdempotencyCoordinator {
  private readonly storage: StorageLike;
  private readonly ttlMs: number;
  private readonly now: () => number;
  private readonly makeUuid: () => string;
  private readonly inFlightByScope = new Map<string, Promise<unknown>>();

  constructor(options: {
    storage: StorageLike;
    ttlMs?: number;
    now?: () => number;
    makeUuid?: () => string;
  }) {
    this.storage = options.storage;
    this.ttlMs = options.ttlMs ?? DEFAULT_TTL_MS;
    this.now = options.now ?? (() => Date.now());
    this.makeUuid = options.makeUuid ?? (() => crypto.randomUUID());
  }

  getOrMintIntent(
    scope: DraftScope,
    payload: {
      mode: PracticeMode;
      prompt: string;
      answer: string;
      providerId?: string | null;
    },
  ): IdempotencyIntentRecord {
    const storageKey = buildIdempStorageKey(scope);
    const nowMs = this.now();
    const intentHash = computeIntentFingerprint({
      userId: scope.userId,
      skill: scope.skill,
      task: scope.task,
      mode: payload.mode,
      prompt: payload.prompt,
      answer: payload.answer,
      providerId: payload.providerId,
    });

    const raw = this.storage.getItem(storageKey);
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as IdempotencyIntentRecord;
        if (
          parsed &&
          parsed.userId === scope.userId &&
          parsed.promptId === scope.promptId &&
          parsed.intentHash === intentHash &&
          nowMs < parsed.expiresAtMs
        ) {
          return parsed;
        }
      } catch {
        // mint fresh below
      }
    }

    const fresh: IdempotencyIntentRecord = {
      userId: scope.userId,
      promptId: scope.promptId,
      intentHash,
      submissionKey: `sub-${this.makeUuid()}`,
      assessmentKey: `ass-${this.makeUuid()}`,
      submissionId: null,
      assessmentId: null,
      jobId: null,
      createdAtMs: nowMs,
      expiresAtMs: nowMs + this.ttlMs,
    };
    this.storage.setItem(storageKey, JSON.stringify(fresh));
    return fresh;
  }

  invalidateIntent(scope: DraftScope): void {
    const storageKey = buildIdempStorageKey(scope);
    this.storage.removeItem(storageKey);
  }

  recordSubmissionAccepted(scope: DraftScope, submissionId: string): void {
    const storageKey = buildIdempStorageKey(scope);
    const raw = this.storage.getItem(storageKey);
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as IdempotencyIntentRecord;
      if (parsed.userId !== scope.userId) return;
      parsed.submissionId = submissionId;
      this.storage.setItem(storageKey, JSON.stringify(parsed));
    } catch {
      // ignore
    }
  }

  recordAssessmentAccepted(
    scope: DraftScope,
    ids: { assessmentId: string; jobId: string },
  ): void {
    const storageKey = buildIdempStorageKey(scope);
    const raw = this.storage.getItem(storageKey);
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as IdempotencyIntentRecord;
      if (parsed.userId !== scope.userId) return;
      parsed.assessmentId = ids.assessmentId;
      parsed.jobId = ids.jobId;
      this.storage.setItem(storageKey, JSON.stringify(parsed));
    } catch {
      // ignore
    }
  }

  getOrMintDisputeKey(params: {
    userId: string;
    assessmentId: string;
    criterion?: string | null;
    referenceKind: string;
    reason: string;
    description: string;
  }): string {
    assertSafeUserId(params.userId);
    const hash = computeIntentFingerprint({
      userId: params.userId,
      skill: 'writing',
      task: params.assessmentId,
      mode: 'daily',
      prompt: `${params.criterion ?? 'all'}:${params.referenceKind}:${params.reason}`,
      answer: params.description,
    });
    const storageKey = `${IDEMP_KEY_PREFIX}dispute:${encodeURIComponent(params.userId)}:${encodeURIComponent(params.assessmentId)}:${hash}`;
    const existing = this.storage.getItem(storageKey);
    if (existing) return existing;
    const key = `dsp-${this.makeUuid()}`;
    this.storage.setItem(storageKey, key);
    return key;
  }

  async runSingleFlight<T>(scope: DraftScope, fn: () => Promise<T>): Promise<T> {
    const lockKey = buildIdempStorageKey(scope);
    const active = this.inFlightByScope.get(lockKey);
    if (active) {
      return active as Promise<T>;
    }
    const promise = (async () => {
      try {
        return await fn();
      } finally {
        this.inFlightByScope.delete(lockKey);
      }
    })();
    this.inFlightByScope.set(lockKey, promise);
    return promise;
  }
}
