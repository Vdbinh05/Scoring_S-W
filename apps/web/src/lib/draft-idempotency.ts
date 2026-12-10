/**
 * Per-user, per-prompt isolated draft store, word counter, stable timer model,
 * and single-flight Idempotency-Key coordinator.
 */

import {
  type CreateAssessmentRequest,
  type CreateDisputeRequest,
  type CreateSubmissionRequest,
  type PracticeMode,
  sanitizeSubmissionWirePayload,
  validateCreateDisputeRequest,
} from '@/lib/contracts';

export type DraftSaveStatus =
  | 'unsaved'
  | 'saved_local'
  | 'unsynced'
  | 'submitted';

export type DraftSkillKind = 'writing' | 'speaking';

export type ExplicitStorageScope =
  | { readonly kind: 'guest' }
  | { readonly kind: 'user'; readonly userId: string };

export const GUEST_STORAGE_ACTOR_ID = 'guest_device_only' as const;

export function resolveExplicitScopeActorId(scope: ExplicitStorageScope): string {
  if (!scope || (scope.kind !== 'guest' && scope.kind !== 'user')) {
    throw new Error('Explicit storage scope (guest or user:<id>) is required');
  }
  if (scope.kind === 'guest') {
    return GUEST_STORAGE_ACTOR_ID;
  }
  const trimmed = typeof scope.userId === 'string' ? scope.userId.trim() : '';
  if (trimmed.length === 0 || trimmed === GUEST_STORAGE_ACTOR_ID) {
    throw new Error(
      'Authenticated user storage scope requires a non-empty userId distinct from guest',
    );
  }
  return trimmed;
}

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
const CONSENT_PREFIX = 'ielts_ai_lab:v1:consent:';
const DEFAULT_TTL_MS = 12 * 60 * 60 * 1000;

const FORBIDDEN_SECRET_PATTERNS = [
  /api[_-]?key/i,
  /azure[_-]?key/i,
  /byok/i,
  /authorization/i,
  /bearer\s+[a-z0-9._-]+/i,
  /secret/i,
];

export function canonicalJsonStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJsonStringify(item)).join(',')}]`;
  }
  const record = value as Record<string, unknown>;
  const sortedKeys = Object.keys(record)
    .filter((k) => record[k] !== undefined)
    .sort();
  const pairs = sortedKeys.map(
    (k) => `${JSON.stringify(k)}:${canonicalJsonStringify(record[k])}`,
  );
  return `{${pairs.join(',')}}`;
}

export function hashCanonicalPayload(serialized: string): string {
  let h1 = 0xdeadbeef ^ serialized.length;
  let h2 = 0x41c6ce57 ^ serialized.length;
  for (let i = 0; i < serialized.length; i++) {
    const ch = serialized.charCodeAt(i);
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

export function computeIntentFingerprint(parts: {
  userId: string;
  skill: DraftSkillKind;
  task: string;
  mode: PracticeMode;
  prompt: string;
  answer: string;
  providerId?: string | null;
  cloudTextConsent?: boolean;
  locale?: string | null;
}): string {
  const payload = canonicalJsonStringify({
    userId: parts.userId,
    skill: parts.skill,
    task: parts.task,
    mode: parts.mode,
    prompt: parts.prompt,
    answer: parts.answer,
    providerId: parts.providerId ?? null,
    ...(parts.cloudTextConsent !== undefined
      ? { cloudTextConsent: Boolean(parts.cloudTextConsent) }
      : {}),
    ...(parts.locale !== undefined ? { locale: parts.locale } : {}),
  });
  return hashCanonicalPayload(payload);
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

    const isExplicitEmptyClear =
      input.answerText.length === 0 && input.status === 'unsaved';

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
          : isExplicitEmptyClear
            ? null
            : (existing?.submissionId ?? null),
      assessmentId:
        input.assessmentId !== undefined
          ? input.assessmentId
          : isExplicitEmptyClear
            ? null
            : (existing?.assessmentId ?? null),
      jobId:
        input.jobId !== undefined
          ? input.jobId
          : isExplicitEmptyClear
            ? null
            : (existing?.jobId ?? null),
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
        if (
          parsed &&
          parsed.userId === userId &&
          nowMs < parsed.expiresAtMs &&
          typeof parsed.answerText === 'string' &&
          parsed.answerText.length > 0
        ) {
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

  private buildConsentStorageKey(scope: ExplicitStorageScope): {
    storageKey: string;
    scopeTag: string;
  } {
    const actorId = resolveExplicitScopeActorId(scope);
    if (scope.kind === 'guest') {
      return {
        storageKey: `${CONSENT_PREFIX}${GUEST_STORAGE_ACTOR_ID}`,
        scopeTag: 'guest',
      };
    }
    return {
      storageKey: `${CONSENT_PREFIX}user:${encodeURIComponent(actorId)}`,
      scopeTag: `user:${actorId}`,
    };
  }

  saveCloudConsentPreference(
    scope: ExplicitStorageScope,
    allowed: boolean,
    options?: { isHydrating?: boolean },
  ): void {
    if (options?.isHydrating) {
      throw new Error(
        'Cannot persist cloud consent preference while authentication session is hydrating',
      );
    }
    const { storageKey, scopeTag } = this.buildConsentStorageKey(scope);
    this.storage.setItem(
      storageKey,
      JSON.stringify({
        version: 1,
        scopeTag,
        allowed: Boolean(allowed),
        updatedAtMs: this.now(),
      }),
    );
  }

  /**
   * Fail-closed per-user consent reader (FE-001):
   * Always returns false while hydrating, when unset, or when corrupted.
   */
  loadCloudConsentPreference(
    scope: ExplicitStorageScope,
    options?: { isHydrating?: boolean },
  ): boolean {
    if (options?.isHydrating) {
      return false;
    }
    const { storageKey, scopeTag } = this.buildConsentStorageKey(scope);
    const raw = this.storage.getItem(storageKey);
    if (!raw) return false;
    try {
      const parsed = JSON.parse(raw) as {
        version?: number;
        scopeTag?: string;
        allowed?: unknown;
      };
      if (
        !parsed ||
        parsed.version !== 1 ||
        parsed.scopeTag !== scopeTag ||
        typeof parsed.allowed !== 'boolean'
      ) {
        return false;
      }
      return parsed.allowed;
    } catch {
      return false;
    }
  }

  wipeScope(
    scope: ExplicitStorageScope,
    options?: { isHydrating?: boolean; includeConsent?: boolean },
  ): number {
    if (options?.isHydrating) {
      throw new Error(
        'Local storage wipe is disabled while authentication session is hydrating',
      );
    }
    const actorId = resolveExplicitScopeActorId(scope);
    const enc = encodeURIComponent(actorId);
    const colonPrefixes = [
      `${DRAFT_KEY_PREFIX}${enc}:`,
      `${IDEMP_KEY_PREFIX}${enc}:`,
      `${IDEMP_KEY_PREFIX}dispute:${enc}:`,
    ];
    const exactKeys = new Set<string>([
      `${USER_PREF_PREFIX}${enc}`,
      `${HISTORY_PREFIX}${enc}`,
      `${VOCAB_PREFIX}${enc}`,
    ]);
    if (options?.includeConsent) {
      exactKeys.add(
        scope.kind === 'guest'
          ? `${CONSENT_PREFIX}${GUEST_STORAGE_ACTOR_ID}`
          : `${CONSENT_PREFIX}user:${enc}`,
      );
    }

    const keysToDelete: string[] = [];
    for (let i = 0; i < this.storage.length; i++) {
      const k = this.storage.key(i);
      if (!k) continue;
      if (exactKeys.has(k) || colonPrefixes.some((p) => k.startsWith(p))) {
        keysToDelete.push(k);
      }
    }
    for (const k of keysToDelete) {
      this.storage.removeItem(k);
    }
    return keysToDelete.length;
  }

  wipeOnLogout(scopeOrUserId: ExplicitStorageScope | string): number {
    if (typeof scopeOrUserId === 'string') {
      const trimmed = scopeOrUserId.trim();
      if (trimmed.length === 0) {
        throw new Error(
          'Explicit storage scope is required for wipeOnLogout; unscoped wipe is forbidden',
        );
      }
      const resolvedScope: ExplicitStorageScope =
        trimmed === GUEST_STORAGE_ACTOR_ID
          ? { kind: 'guest' }
          : { kind: 'user', userId: trimmed };
      return this.wipeScope(resolvedScope, { includeConsent: false });
    }
    return this.wipeScope(scopeOrUserId, { includeConsent: false });
  }
}

export class ScopedDraftAutosaveScheduler {
  private readonly store: IsolatedDraftStore;
  private readonly debounceMs: number;
  private pendingTimer: ReturnType<typeof setTimeout> | null = null;
  private generation = 0;

  constructor(options: { store: IsolatedDraftStore; debounceMs?: number }) {
    this.store = options.store;
    this.debounceMs = Math.max(0, options.debounceMs ?? 250);
  }

  cancelAll(): void {
    this.generation += 1;
    if (this.pendingTimer !== null) {
      clearTimeout(this.pendingTimer);
      this.pendingTimer = null;
    }
  }

  scheduleSave(
    scope: DraftScope,
    input: Parameters<IsolatedDraftStore['saveDraft']>[1],
  ): void {
    this.cancelAll();
    const gen = this.generation;
    const frozenScope: DraftScope = { ...scope };
    const frozenInput = { ...input };
    this.pendingTimer = setTimeout(() => {
      if (gen !== this.generation) return;
      this.pendingTimer = null;
      this.store.saveDraft(frozenScope, frozenInput);
    }, this.debounceMs);
  }

  saveImmediate(
    scope: DraftScope,
    input: Parameters<IsolatedDraftStore['saveDraft']>[1],
  ): PersistedDraftRecord {
    this.cancelAll();
    return this.store.saveDraft(scope, input);
  }
}

export interface DraftFileReadToken {
  readonly generation: number;
  readonly scope: DraftScope;
  readonly authEpoch: number;
}

export class DraftFileReadCoordinator {
  private generation = 0;
  private mounted = true;

  mount(): void {
    this.mounted = true;
  }

  unmount(): void {
    this.mounted = false;
    this.generation += 1;
  }

  invalidate(): number {
    this.generation += 1;
    return this.generation;
  }

  beginRead(scope: DraftScope, authEpoch = 0): DraftFileReadToken {
    this.generation += 1;
    return {
      generation: this.generation,
      scope: { ...scope },
      authEpoch,
    };
  }

  isCurrent(
    token: DraftFileReadToken,
    activeScope: DraftScope,
    activeAuthEpoch = 0,
  ): boolean {
    return (
      this.mounted &&
      token.generation === this.generation &&
      token.authEpoch === activeAuthEpoch &&
      token.scope.userId === activeScope.userId &&
      token.scope.skill === activeScope.skill &&
      token.scope.task === activeScope.task &&
      token.scope.promptId === activeScope.promptId
    );
  }
}

export interface SubmitOperationIdentity {
  readonly cancelEpoch: number;
  readonly expectedDraftRevision: number;
  readonly sessionResetEpoch: number;
  readonly authEpoch: number;
  readonly scope: DraftScope;
  readonly dispatchGeneration?: number;
}

export interface CurrentDeskSubmitState {
  readonly mounted: boolean;
  readonly isSessionHydrating: boolean;
  readonly cancelEpoch: number;
  readonly draftRevision: number;
  readonly sessionResetEpoch: number;
  readonly authEpoch: number;
  readonly scope: DraftScope;
  readonly dispatchGeneration: number;
}

export function isSubmitOperationActive(
  op: SubmitOperationIdentity,
  current: CurrentDeskSubmitState,
): boolean {
  if (
    !current.mounted ||
    current.isSessionHydrating ||
    op.cancelEpoch !== current.cancelEpoch ||
    op.expectedDraftRevision !== current.draftRevision ||
    op.sessionResetEpoch !== current.sessionResetEpoch ||
    op.authEpoch !== current.authEpoch ||
    op.scope.userId !== current.scope.userId ||
    op.scope.skill !== current.scope.skill ||
    op.scope.task !== current.scope.task ||
    op.scope.promptId !== current.scope.promptId
  ) {
    return false;
  }
  if (
    op.dispatchGeneration !== undefined &&
    op.dispatchGeneration !== current.dispatchGeneration
  ) {
    return false;
  }
  return true;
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

  getOrMintSubmissionIntent(
    scope: DraftScope,
    wireRequest: CreateSubmissionRequest,
  ): IdempotencyIntentRecord {
    const storageKey = buildIdempStorageKey(scope);
    const nowMs = this.now();
    const sanitized = sanitizeSubmissionWirePayload(wireRequest);
    const intentHash = hashCanonicalPayload(
      canonicalJsonStringify({
        userId: scope.userId,
        route: 'POST:/api/v1/submissions',
        wire: sanitized,
      }),
    );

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

  getOrMintAssessmentKey(
    userId: string,
    wireRequest: CreateAssessmentRequest,
  ): string {
    assertSafeUserId(userId);
    const hash = hashCanonicalPayload(
      canonicalJsonStringify({
        userId,
        route: 'POST:/api/v1/assessments',
        wire: { submission_id: wireRequest.submission_id },
      }),
    );
    const storageKey = `${IDEMP_KEY_PREFIX}${encodeURIComponent(userId)}:assessment:${hash}`;
    const existing = this.storage.getItem(storageKey);
    if (existing) return existing;
    const key = `ass-${this.makeUuid()}`;
    this.storage.setItem(storageKey, key);
    return key;
  }

  getOrMintIntent(
    scope: DraftScope,
    payload: {
      mode: PracticeMode;
      prompt: string;
      answer: string;
      providerId?: string | null;
      cloudTextConsent?: boolean;
      locale?: 'vi' | 'en' | null;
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
      cloudTextConsent: payload.cloudTextConsent,
      locale: payload.locale,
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

  recordSubmissionAccepted(
    scope: DraftScope,
    submissionId: string,
    expectedIntentHash?: string,
  ): void {
    const storageKey = buildIdempStorageKey(scope);
    const raw = this.storage.getItem(storageKey);
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as IdempotencyIntentRecord;
      if (parsed.userId !== scope.userId) return;
      if (
        expectedIntentHash !== undefined &&
        parsed.intentHash !== expectedIntentHash
      ) {
        return;
      }
      parsed.submissionId = submissionId;
      this.storage.setItem(storageKey, JSON.stringify(parsed));
    } catch {
      // ignore
    }
  }

  recordAssessmentAccepted(
    scope: DraftScope,
    ids: { assessmentId: string; jobId: string },
    expectedIntentHash?: string,
  ): void {
    const storageKey = buildIdempStorageKey(scope);
    const raw = this.storage.getItem(storageKey);
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as IdempotencyIntentRecord;
      if (parsed.userId !== scope.userId) return;
      if (
        expectedIntentHash !== undefined &&
        parsed.intentHash !== expectedIntentHash
      ) {
        return;
      }
      parsed.assessmentId = ids.assessmentId;
      parsed.jobId = ids.jobId;
      this.storage.setItem(storageKey, JSON.stringify(parsed));
    } catch {
      // ignore
    }
  }

  getOrMintDisputeKey(
    params:
      | {
          userId: string;
          assessmentId: string;
          payload: CreateDisputeRequest;
        }
      | {
          userId: string;
          assessmentId: string;
          criterion?: string | null;
          referenceKind: string;
          reason: string;
          description: string;
          evidenceId?: string | null;
          reportedBand?: number | null;
        },
  ): string {
    assertSafeUserId(params.userId);
    let canonicalWire: Record<string, unknown>;
    if ('payload' in params) {
      const checked = validateCreateDisputeRequest(params.payload);
      const clean = checked.ok ? checked.data : params.payload;
      canonicalWire = {
        assessment_id: params.assessmentId,
        criterion: clean.criterion ?? null,
        reason: clean.reason,
        description: clean.description,
        evidence_id: clean.evidence_id ?? null,
        reference_kind: clean.reference_kind,
        ...(clean.reported_band !== undefined
          ? { reported_band: clean.reported_band }
          : {}),
      };
    } else {
      canonicalWire = {
        assessment_id: params.assessmentId,
        criterion: params.criterion ?? null,
        reason: params.reason.trim(),
        description: params.description.trim(),
        evidence_id: params.evidenceId ?? null,
        reference_kind: params.referenceKind,
        ...(params.reportedBand !== undefined
          ? { reported_band: params.reportedBand }
          : {}),
      };
    }
    const hash = hashCanonicalPayload(
      canonicalJsonStringify({
        userId: params.userId,
        route: `POST:/api/v1/assessments/${params.assessmentId}/disputes`,
        wire: canonicalWire,
      }),
    );
    const storageKey = `${IDEMP_KEY_PREFIX}dispute:${encodeURIComponent(params.userId)}:${encodeURIComponent(params.assessmentId)}:${hash}`;
    const existing = this.storage.getItem(storageKey);
    if (existing) return existing;
    const key = `dsp-${this.makeUuid()}`;
    this.storage.setItem(storageKey, key);
    return key;
  }

  private buildFlightLockKey(scope: DraftScope, intentKey?: string): string {
    const baseKey = buildIdempStorageKey(scope);
    return intentKey ? `${baseKey}:${intentKey}` : baseKey;
  }

  isInFlight(scope: DraftScope, intentKey?: string): boolean {
    return this.inFlightByScope.has(this.buildFlightLockKey(scope, intentKey));
  }

  async runSingleFlight<T>(
    scope: DraftScope,
    fn: () => Promise<T>,
    intentKey?: string,
  ): Promise<T> {
    const lockKey = this.buildFlightLockKey(scope, intentKey);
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
