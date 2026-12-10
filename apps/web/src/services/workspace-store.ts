/**
 * Versioned owner-scoped durable persistence, active-session index, multi-tab conflict
 * detection, legacy FE-11B-01 draft compatibility bridge, local learning aids store,
 * and unified dirty-workspace protection registry.
 *
 * Remediates:
 * - V2-04: Unified workspace guard across all editors, custom forms, exams, and active captures.
 * - V2-05: Verified read-back durable save status; save_failed + .txt backup on storage error.
 * - V2-09 & V21-04: Disjoint namespaces for live/fixture, authenticated user_id, demo_sandbox_actor, and guest_device_only.
 * - V21-01: Active-session index restores Full Writing (both tasks, active tab, deadline) & Full Speaking across reload.
 * - V21-02: Intentional logout guard offers Save & Logout, Download .txt Backup, Discard, or Cancel.
 * - V21-03: 'conflict', 'saving', and 'save_failed' states are included in dirty workspace blocking rules.
 */

import type {
  CreateSpeakingSubmissionV2Request,
  CreateWritingSubmissionV2Request,
  CustomPracticeCreateSpeakingSubmissionV2Request,
  CustomPracticeCreateWritingSubmissionV2Request,
  GtLetterContextDTO,
  PracticeMode,
  SpeakingPart,
  StimulusKind,
  StimulusSource,
  WritingModule,
} from '@/contracts/v2/sw-api-v2.types';
import {
  DEFAULT_LOCAL_DAILY_GOALS,
  type LocalDailyGoalItem,
  type LocalMistakeNote,
  type LocalVocabNote,
  STARTER_MISTAKE_NOTES,
  STARTER_VOCAB_NOTES,
} from '@/domain/catalog-data';
import type { ResolvedApiMode, ResolvedApiVersion, ResolvedV2Profile } from '@/domain/env-config';
import { createStrongUuid, sha256Utf8Sync } from '@/services/security-utils';

export const DEMO_SANDBOX_ACTOR_ID = 'demo_sandbox_actor' as const;
export const GUEST_LOCAL_ACTOR_ID = 'guest_device_only' as const;
export const WORKSPACE_STORE_SCHEMA_VERSION = 3 as const;

export type PersistenceSaveStatus =
  | 'idle'
  | 'unsaved'
  | 'saving'
  | 'saved_locally'
  | 'save_failed'
  | 'conflict'
  | 'recovered';

export interface OwnerNamespaceContext {
  readonly apiMode: ResolvedApiMode;
  readonly actorId: string;
  readonly isDemoSandbox: boolean;
}

export function buildOwnerNamespace(ctx: OwnerNamespaceContext): string {
  const safeMode = ctx.apiMode === 'fixture' ? 'fixture' : 'live';
  const rawActor = ctx.isDemoSandbox
    ? DEMO_SANDBOX_ACTOR_ID
    : ctx.actorId.trim() || GUEST_LOCAL_ACTOR_ID;
  return `lumiband:v3:${safeMode}:${encodeURIComponent(rawActor)}`;
}

/**
 * Legacy FE-11B-01 draft key format preserved for backward-compatible Writing catalog resume.
 */
export function buildLegacyV1WritingDraftKey(
  actorId: string,
  task: 'task1' | 'task2',
  promptId: string,
): string {
  return `ielts_ai_lab:v1:draft:${encodeURIComponent(actorId)}:writing:${encodeURIComponent(task)}:${encodeURIComponent(promptId)}`;
}

export interface WritingSingleDraftRecord {
  readonly schemaVersion: 3;
  readonly kind: 'writing_single';
  readonly ownerNamespace: string;
  readonly sessionId: string;
  readonly task: 'task1' | 'task2';
  readonly module: WritingModule;
  readonly promptId: string;
  readonly promptTextSnapshot: string;
  readonly mode: PracticeMode;
  readonly essayText: string;
  readonly stimulusSource: StimulusSource;
  readonly stimulusKind: StimulusKind;
  readonly visualAssetId: string | null;
  readonly visualPreviewDataUrl: string | null;
  readonly visualPromptConfirmed: boolean;
  readonly gtLetterContext: GtLetterContextDTO | null;
  readonly elapsedSeconds: number;
  readonly revision: number;
  readonly lastWriterTabId: string;
  readonly updatedAtIso: string;
}

export interface WritingCustomDraftRecord {
  readonly schemaVersion: 3;
  readonly kind: 'writing_custom';
  readonly ownerNamespace: string;
  readonly sessionId: string;
  readonly customDraftSlot: string;
  readonly customQuestionId: string | null;
  readonly title: string;
  readonly task: 'task1' | 'task2';
  readonly module: WritingModule;
  readonly promptText: string;
  readonly essayText: string;
  readonly mode: PracticeMode;
  readonly stimulusSource: StimulusSource;
  readonly stimulusKind: StimulusKind;
  readonly visualAssetId: string | null;
  readonly visualPreviewDataUrl: string | null;
  readonly visualPromptConfirmed: boolean;
  readonly gtPurpose: string;
  readonly gtRegister: 'formal' | 'semi_formal' | 'informal';
  readonly gtBullets: ReadonlyArray<string>;
  readonly elapsedSeconds: number;
  readonly revision: number;
  readonly lastWriterTabId: string;
  readonly updatedAtIso: string;
}

export interface FullWritingSessionRecord {
  readonly schemaVersion: 3;
  readonly kind: 'writing_full_exam';
  readonly ownerNamespace: string;
  readonly sessionId: string;
  readonly module: WritingModule;
  readonly currentTask: 'task1' | 'task2';
  readonly practiceMode: PracticeMode;
  readonly task1PromptId: string;
  readonly task1PromptSnapshot: string;
  readonly task1Essay: string;
  readonly task1StimulusSource: StimulusSource;
  readonly task1VisualAssetId: string | null;
  readonly task2PromptId: string;
  readonly task2PromptSnapshot: string;
  readonly task2Essay: string;
  readonly deadlineAtMs: number | null;
  readonly elapsedSeconds: number;
  readonly activePipelineId: string | null;
  readonly revision: number;
  readonly lastWriterTabId: string;
  readonly updatedAtIso: string;
}

export interface SpeakingPartClipMeta {
  readonly part: SpeakingPart;
  readonly questionItemId: string | null;
  readonly questionTextSnapshot: string;
  readonly questionTextSha256: string;
  readonly localBlobId: string | null;
  readonly uploadedArtifactId: string | null;
  readonly mediaType: string;
  readonly byteLength: number;
  readonly durationMs: number | null;
  readonly sha256: string;
  readonly recordedAtIso: string;
}

export interface FullSpeakingSessionRecord {
  readonly schemaVersion: 3;
  readonly kind: 'speaking_full_exam';
  readonly ownerNamespace: string;
  readonly sessionId: string;
  readonly currentPart: SpeakingPart;
  readonly part1TopicId: string;
  readonly part1PromptSnapshot: string;
  readonly part2TopicId: string;
  readonly part2PromptSnapshot: string;
  readonly part2PrepNotes: string;
  readonly part3TopicId: string;
  readonly part3PromptSnapshot: string;
  readonly clips: Partial<Record<SpeakingPart, SpeakingPartClipMeta>>;
  readonly deadlineAtMs: number | null;
  readonly activePipelineId: string | null;
  readonly revision: number;
  readonly lastWriterTabId: string;
  readonly updatedAtIso: string;
}

export interface SpeakingCustomDraftRecord {
  readonly schemaVersion: 3;
  readonly kind: 'speaking_custom';
  readonly ownerNamespace: string;
  readonly sessionId: string;
  readonly customQuestionId: string | null;
  readonly title: string;
  readonly part: SpeakingPart;
  readonly scope: 'single_question' | 'single_part';
  readonly questionItemId: string;
  readonly promptText: string;
  readonly cueTopic: string;
  readonly cueBullets: ReadonlyArray<string>;
  readonly topicContext: string;
  readonly prepNotes: string;
  readonly clip: SpeakingPartClipMeta | null;
  readonly revision: number;
  readonly lastWriterTabId: string;
  readonly updatedAtIso: string;
}

export type SubmissionRequest =
  | { readonly skill: 'writing'; readonly payload: CreateWritingSubmissionV2Request | CustomPracticeCreateWritingSubmissionV2Request }
  | { readonly skill: 'speaking'; readonly payload: CreateSpeakingSubmissionV2Request | CustomPracticeCreateSpeakingSubmissionV2Request };

export interface SubmissionIntent {
  readonly schemaVersion: 1;
  readonly scope: string;
  readonly sessionId: string;
  readonly apiVersion?: ResolvedApiVersion;
  readonly requests: ReadonlyArray<SubmissionRequest>;
}

export type PipelineReadResult =
  | { readonly ok: true; readonly records: ReadonlyArray<PersistedPipelineRecord> }
  | DurableWriteFailed;

export interface PersistedPipelineRecord {
  readonly intent?: SubmissionIntent;
  readonly intentSha256?: string;
  readonly pipelineId: string;
  readonly ownerNamespace: string;
  readonly apiProfile: ResolvedV2Profile;
  readonly kind:
    | 'writing_single'
    | 'writing_full_composite'
    | 'speaking_single'
    | 'speaking_full';
  readonly createdAtIso: string;
  readonly updatedAtIso: string;
  readonly titleSnapshot: string;
  readonly promptSnapshot: string;
  readonly answerOrTranscriptPreview: string;
  readonly wordCountSnapshot: number | null;
  readonly durationMsSnapshot: number | null;
  readonly modeSnapshot: PracticeMode;
  readonly moduleSnapshot: WritingModule | 'speaking';
  readonly taskSnapshot: string;
  readonly provenance: 'live_backend' | 'synthetic_demo_attempt';
  readonly steps: ReadonlyArray<{
    readonly stepKey: string;
    readonly submissionIdempotencyKey: string;
    readonly enqueueIdempotencyKey: string;
    readonly retryIdempotencyKey?: string | null;
    readonly submissionId: string | null;
    readonly assessmentId: string | null;
    readonly jobId: string | null;
    readonly jobState:
      | 'submitting'
      | 'queued'
      | 'processing'
      | 'succeeded'
      | 'deferred'
      | 'failed'
      | 'cancelled'
      | 'unknown_outcome'
      | 'rejected';
    readonly pipelineStage: string | null;
    readonly reasonCode: string | null;
    readonly errorMessageVi: string | null;
  }>;
  readonly compositeIdempotencyKey: string | null;
  readonly compositeId: string | null;
  readonly compositeState?: 'unknown_outcome' | 'rejected' | 'accepted' | 'unavailable';
  readonly terminalResultIds: ReadonlyArray<string>;
}

export function pipelineIdentitySha256(record: PersistedPipelineRecord): string {
  return sha256Utf8Sync(JSON.stringify({
    pipelineId: record.pipelineId,
    ownerNamespace: record.ownerNamespace,
    apiProfile: record.apiProfile,
    kind: record.kind,
    intent: record.intent,
    keys: record.steps.map((step) => [step.submissionIdempotencyKey, step.enqueueIdempotencyKey]),
    compositeKey: record.compositeIdempotencyKey,
  }));
}

export interface DurableWriteSuccess<T> {
  readonly ok: true;
  readonly status: 'saved_locally';
  readonly record: T;
}

export interface DurableWriteConflict<T> {
  readonly ok: false;
  readonly status: 'conflict';
  readonly remoteRecord: T;
  readonly messageVi: string;
}

export interface DurableWriteFailed {
  readonly ok: false;
  readonly status: 'save_failed';
  readonly errorCode: 'storage_unavailable' | 'quota_exceeded' | 'verify_mismatch';
  readonly messageVi: string;
}

export type DurableWriteResult<T> =
  | DurableWriteSuccess<T>
  | DurableWriteConflict<T>
  | DurableWriteFailed;

export interface ConflictNotificationPayload {
  readonly ownerNamespace: string;
  readonly storageKey: string;
  readonly revision: number;
  readonly writerTabId: string;
  readonly updatedAtIso: string;
}

let injectedStorageFailForTest = false;

export function setInjectedStorageFailureForTest(enabled: boolean): void {
  injectedStorageFailForTest = enabled;
}

function isStorageFailureInjected(): boolean {
  if (injectedStorageFailForTest) return true;
  if (typeof window !== 'undefined'
    && (process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1')) {
    const w = window as unknown as { __LUMIBAND_INJECT_STORAGE_FAIL?: boolean };
    if (w.__LUMIBAND_INJECT_STORAGE_FAIL === true) {
      return true;
    }
  }
  return false;
}

let cachedTabId: string | null = null;
export function getCurrentBrowserTabId(): string {
  if (!cachedTabId) {
    cachedTabId = `tab_${createStrongUuid()}`;
  }
  return cachedTabId;
}

const BROADCAST_CHANNEL_NAME = 'lumiband_v3_workspace_sync';

export class LumiBandWorkspaceStore {
  private storageOverride: Storage | null;
  private channel: BroadcastChannel | null = null;
  private conflictListeners = new Set<(payload: ConflictNotificationPayload) => void>();

  constructor(storageOverride?: Storage | null) {
    this.storageOverride = storageOverride ?? null;
    if (typeof window !== 'undefined' && typeof BroadcastChannel !== 'undefined') {
      try {
        this.channel = new BroadcastChannel(BROADCAST_CHANNEL_NAME);
        this.channel.onmessage = (ev: MessageEvent<ConflictNotificationPayload>) => {
          const data = ev.data;
          if (
            data &&
            typeof data === 'object' &&
            data.writerTabId !== getCurrentBrowserTabId()
          ) {
            for (const fn of this.conflictListeners) {
              fn(data);
            }
          }
        };
      } catch {
        this.channel = null;
      }
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('storage', (ev: StorageEvent) => {
        if (!ev.key || !ev.newValue || !ev.key.startsWith('lumiband:v3:')) return;
        try {
          const parsed = JSON.parse(ev.newValue) as {
            ownerNamespace?: string;
            revision?: number;
            lastWriterTabId?: string;
            updatedAtIso?: string;
          };
          if (
            parsed &&
            typeof parsed.ownerNamespace === 'string' &&
            typeof parsed.revision === 'number' &&
            parsed.lastWriterTabId &&
            parsed.lastWriterTabId !== getCurrentBrowserTabId()
          ) {
            const payload: ConflictNotificationPayload = {
              ownerNamespace: parsed.ownerNamespace,
              storageKey: ev.key,
              revision: parsed.revision,
              writerTabId: parsed.lastWriterTabId,
              updatedAtIso: parsed.updatedAtIso ?? new Date().toISOString(),
            };
            for (const fn of this.conflictListeners) {
              fn(payload);
            }
          }
        } catch {
          // ignore unparseable foreign storage event
        }
      });
    }
  }

  onRemoteTabUpdate(listener: (payload: ConflictNotificationPayload) => void): () => void {
    this.conflictListeners.add(listener);
    return () => {
      this.conflictListeners.delete(listener);
    };
  }

  private getStorage(): Storage | null {
    if (this.storageOverride) return this.storageOverride;
    if (typeof window === 'undefined') return null;
    try {
      return window.localStorage;
    } catch {
      return null;
    }
  }

  private readJsonSafe<T>(
    key: string,
    expectedOwnerNamespace?: string,
  ): { ok: true; value: T | null } | { ok: false; corruptRaw: string } {
    const store = this.getStorage();
    if (!store) return { ok: true, value: null };
    let raw: string | null = null;
    try {
      raw = store.getItem(key);
    } catch {
      return { ok: true, value: null };
    }
    if (raw === null) return { ok: true, value: null };
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      if (
        expectedOwnerNamespace &&
        typeof parsed.ownerNamespace === 'string' &&
        parsed.ownerNamespace !== expectedOwnerNamespace
      ) {
        return { ok: true, value: null };
      }
      return { ok: true, value: parsed as unknown as T };
    } catch {
      // Quarantine corrupt record without silently deleting user bytes
      try {
        store.setItem(`${key}:corrupt_quarantine`, raw);
      } catch {
        // ignore quota during quarantine
      }
      return { ok: false, corruptRaw: raw };
    }
  }

  private writeVersionedRecord<
    T extends {
      readonly ownerNamespace: string;
      readonly revision: number;
      readonly lastWriterTabId: string;
      readonly updatedAtIso: string;
    },
  >(params: {
    key: string;
    nextRecord: T;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<T> {
    if (isStorageFailureInjected()) {
      return {
        ok: false,
        status: 'save_failed',
        errorCode: 'quota_exceeded',
        messageVi:
          'Không thể ghi bản nháp vào bộ nhớ trình duyệt (bộ nhớ đầy hoặc bị khóa). Vui lòng tải tệp sao lưu .txt về máy.',
      };
    }

    const store = this.getStorage();
    if (!store) {
      return {
        ok: false,
        status: 'save_failed',
        errorCode: 'storage_unavailable',
        messageVi:
          'Bộ nhớ cục bộ trên trình duyệt hiện không khả dụng. Bản nháp chỉ đang nằm tạm trên RAM; hãy tải bản sao lưu .txt trước khi rời trang.',
      };
    }

    const existing = this.readJsonSafe<T>(params.key, params.nextRecord.ownerNamespace);
    if (
      existing.ok &&
      existing.value &&
      !params.forceOverwriteConflict &&
      params.expectedBaseRevision !== null &&
      existing.value.revision > params.expectedBaseRevision &&
      existing.value.lastWriterTabId !== params.nextRecord.lastWriterTabId
    ) {
      return {
        ok: false,
        status: 'conflict',
        remoteRecord: existing.value,
        messageVi:
          'Một tab trình duyệt khác vừa lưu phiên bản mới hơn cho bài làm này. Hệ thống đã chặn ghi đè tự động để bạn chọn bản muốn giữ.',
      };
    }

    const serialized = JSON.stringify(params.nextRecord);
    try {
      store.setItem(params.key, serialized);
      const verifyBack = store.getItem(params.key);
      if (verifyBack !== serialized) {
        return {
          ok: false,
          status: 'save_failed',
          errorCode: 'verify_mismatch',
          messageVi:
            'Xác minh đọc lại bản nháp thất bại. Vui lòng tải tệp sao lưu .txt để tránh mất bài.',
        };
      }
    } catch {
      return {
        ok: false,
        status: 'save_failed',
        errorCode: 'quota_exceeded',
        messageVi:
          'Không thể lưu bản nháp do bộ nhớ trình duyệt đã đầy hoặc bị hạn chế. Bạn hãy tải ngay bản sao lưu .txt.',
      };
    }

    if (this.channel) {
      try {
        this.channel.postMessage({
          ownerNamespace: params.nextRecord.ownerNamespace,
          storageKey: params.key,
          revision: params.nextRecord.revision,
          writerTabId: params.nextRecord.lastWriterTabId,
          updatedAtIso: params.nextRecord.updatedAtIso,
        } satisfies ConflictNotificationPayload);
      } catch {
        // ignore closed channel
      }
    }

    return {
      ok: true,
      status: 'saved_locally',
      record: params.nextRecord,
    };
  }

  /* ------------------------------------------------------------------------
     1. Single Writing Catalog Drafts (+ Legacy FE-11B-01 Sync Bridge)
     ------------------------------------------------------------------------ */

  buildWritingSingleKey(
    ownerNamespace: string,
    task: 'task1' | 'task2',
    promptId: string,
  ): string {
    return `${ownerNamespace}:draft:writing_single:${encodeURIComponent(task)}:${encodeURIComponent(promptId)}`;
  }

  loadWritingSingleDraft(params: {
    ownerNamespace: string;
    legacyActorId: string | null;
    task: 'task1' | 'task2';
    promptId: string;
  }): WritingSingleDraftRecord | null {
    const key = this.buildWritingSingleKey(
      params.ownerNamespace,
      params.task,
      params.promptId,
    );
    const v3Read = this.readJsonSafe<WritingSingleDraftRecord>(
      key,
      params.ownerNamespace,
    );
    if (v3Read.ok && v3Read.value && v3Read.value.kind === 'writing_single') {
      return v3Read.value;
    }

    // Legacy FE-11B-01 fallback migration (never crosses accounts; only exact legacyActorId)
    if (params.legacyActorId) {
      const legacyKey = buildLegacyV1WritingDraftKey(
        params.legacyActorId,
        params.task,
        params.promptId,
      );
      const legacyRead = this.readJsonSafe<{
        actorId?: string;
        task?: string;
        module?: string;
        promptId?: string;
        mode?: string;
        text?: string;
        updatedAt?: string;
      }>(legacyKey);
      if (
        legacyRead.ok &&
        legacyRead.value &&
        legacyRead.value.actorId === params.legacyActorId &&
        typeof legacyRead.value.text === 'string' &&
        legacyRead.value.text.length > 0
      ) {
        const mappedModule: WritingModule =
          legacyRead.value.module === 'general' ||
          legacyRead.value.module === 'general_training'
            ? 'general_training'
            : 'academic';
        const mappedMode: PracticeMode =
          legacyRead.value.mode === 'advanced' || legacyRead.value.mode === 'mock'
            ? legacyRead.value.mode
            : 'daily';
        return {
          schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
          kind: 'writing_single',
          ownerNamespace: params.ownerNamespace,
          sessionId: createStrongUuid(),
          task: params.task,
          module: mappedModule,
          promptId: params.promptId,
          promptTextSnapshot: '',
          mode: mappedMode,
          essayText: legacyRead.value.text,
          stimulusSource: 'none',
          stimulusKind: 'bar_chart',
          visualAssetId: null,
          visualPreviewDataUrl: null,
          visualPromptConfirmed: false,
          gtLetterContext: null,
          elapsedSeconds: 0,
          revision: 1,
          lastWriterTabId: getCurrentBrowserTabId(),
          updatedAtIso: legacyRead.value.updatedAt ?? new Date().toISOString(),
        };
      }
    }

    return null;
  }

  saveWritingSingleDraft(params: {
    ownerNamespace: string;
    legacyActorId: string | null;
    draft: Omit<
      WritingSingleDraftRecord,
      'schemaVersion' | 'kind' | 'revision' | 'lastWriterTabId' | 'updatedAtIso'
    >;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<WritingSingleDraftRecord> {
    const key = this.buildWritingSingleKey(
      params.ownerNamespace,
      params.draft.task,
      params.draft.promptId,
    );
    const existing = this.readJsonSafe<WritingSingleDraftRecord>(
      key,
      params.ownerNamespace,
    );
    const nextRevision = Math.max(
      (params.expectedBaseRevision ?? 0) + 1,
      existing.ok && existing.value && params.forceOverwriteConflict
        ? existing.value.revision + 1
        : (params.expectedBaseRevision ?? 0) + 1,
    );
    const nowIso = new Date().toISOString();
    const record: WritingSingleDraftRecord = {
      ...params.draft,
      schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
      kind: 'writing_single',
      revision: nextRevision,
      lastWriterTabId: getCurrentBrowserTabId(),
      updatedAtIso: nowIso,
    };

    const res = this.writeVersionedRecord({
      key,
      nextRecord: record,
      expectedBaseRevision: params.expectedBaseRevision,
      forceOverwriteConflict: params.forceOverwriteConflict,
    });

    if (res.ok) {
      this.upsertWritingDraftIndex(params.ownerNamespace, record);
      if (params.legacyActorId) {
        const legacyKey = buildLegacyV1WritingDraftKey(
          params.legacyActorId,
          record.task,
          record.promptId,
        );
        const store = this.getStorage();
        if (store) {
          try {
            if (record.essayText.length === 0) {
              store.removeItem(legacyKey);
            } else {
              store.setItem(
                legacyKey,
                JSON.stringify({
                  version: 1,
                  actorId: params.legacyActorId,
                  skill: 'writing',
                  task: record.task,
                  module: record.module === 'general_training' ? 'general' : 'academic',
                  promptId: record.promptId,
                  mode: record.mode,
                  text: record.essayText,
                  updatedAt: nowIso,
                }),
              );
            }
          } catch {
            // primary V3 store already verified
          }
        }
      }
    }

    return res;
  }

  clearWritingSingleDraft(params: {
    ownerNamespace: string;
    legacyActorId: string | null;
    task: 'task1' | 'task2';
    promptId: string;
  }): void {
    const store = this.getStorage();
    if (!store) return;
    const key = this.buildWritingSingleKey(
      params.ownerNamespace,
      params.task,
      params.promptId,
    );
    try {
      store.removeItem(key);
      if (params.legacyActorId) {
        store.removeItem(
          buildLegacyV1WritingDraftKey(
            params.legacyActorId,
            params.task,
            params.promptId,
          ),
        );
      }
      this.removeWritingDraftFromIndex(
        params.ownerNamespace,
        params.task,
        params.promptId,
      );
    } catch {
      // ignore
    }
  }

  listActiveWritingDraftSummaries(params: {
    ownerNamespace: string;
    legacyActorId: string | null;
  }): ReadonlyArray<{
    readonly task: 'task1' | 'task2';
    readonly module: 'academic' | 'general';
    readonly promptId: string;
    readonly mode: PracticeMode;
    readonly textPreview: string;
    readonly updatedAtIso: string;
  }> {
    const store = this.getStorage();
    if (!store) return [];
    const map = new Map<
      string,
      {
        task: 'task1' | 'task2';
        module: 'academic' | 'general';
        promptId: string;
        mode: PracticeMode;
        textPreview: string;
        updatedAtIso: string;
      }
    >();

    const indexKey = `${params.ownerNamespace}:index:writing_single`;
    const idxRead = this.readJsonSafe<
      Array<{
        task: 'task1' | 'task2';
        module: WritingModule;
        promptId: string;
        mode: PracticeMode;
        textPreview: string;
        updatedAtIso: string;
      }>
    >(indexKey);
    if (idxRead.ok && Array.isArray(idxRead.value)) {
      for (const item of idxRead.value) {
        if (item.textPreview.trim().length > 0) {
          map.set(`${item.task}:${item.promptId}`, {
            task: item.task,
            module: item.module === 'general_training' ? 'general' : 'academic',
            promptId: item.promptId,
            mode: item.mode,
            textPreview: item.textPreview,
            updatedAtIso: item.updatedAtIso,
          });
        }
      }
    }

    // Also discover legacy pre-seeded FE-11B-01 keys for this exact actorId
    if (params.legacyActorId) {
      const prefix = `ielts_ai_lab:v1:draft:${encodeURIComponent(params.legacyActorId)}:writing:`;
      try {
        for (let i = 0; i < store.length; i += 1) {
          const k = store.key(i);
          if (!k || !k.startsWith(prefix)) continue;
          const raw = store.getItem(k);
          if (!raw) continue;
          const parsed = JSON.parse(raw) as {
            actorId?: string;
            task?: string;
            module?: string;
            promptId?: string;
            mode?: string;
            text?: string;
            updatedAt?: string;
          };
          if (
            parsed.actorId === params.legacyActorId &&
            (parsed.task === 'task1' || parsed.task === 'task2') &&
            typeof parsed.promptId === 'string' &&
            typeof parsed.text === 'string' &&
            parsed.text.trim().length > 0
          ) {
            const compositeKey = `${parsed.task}:${parsed.promptId}`;
            if (!map.has(compositeKey)) {
              map.set(compositeKey, {
                task: parsed.task,
                module: parsed.module === 'general' ? 'general' : 'academic',
                promptId: parsed.promptId,
                mode:
                  parsed.mode === 'advanced' || parsed.mode === 'mock'
                    ? parsed.mode
                    : 'daily',
                textPreview: parsed.text.slice(0, 140),
                updatedAtIso: parsed.updatedAt ?? new Date().toISOString(),
              });
            }
          }
        }
      } catch {
        // ignore storage iteration failure
      }
    }

    return Array.from(map.values()).sort((a, b) =>
      b.updatedAtIso.localeCompare(a.updatedAtIso),
    );
  }

  private upsertWritingDraftIndex(
    ownerNamespace: string,
    record: WritingSingleDraftRecord,
  ): void {
    const store = this.getStorage();
    if (!store) return;
    const indexKey = `${ownerNamespace}:index:writing_single`;
    const cur = this.readJsonSafe<
      Array<{
        task: 'task1' | 'task2';
        module: WritingModule;
        promptId: string;
        mode: PracticeMode;
        textPreview: string;
        updatedAtIso: string;
      }>
    >(indexKey);
    const list = cur.ok && Array.isArray(cur.value) ? [...cur.value] : [];
    const filtered = list.filter(
      (item) => !(item.task === record.task && item.promptId === record.promptId),
    );
    if (record.essayText.trim().length > 0) {
      filtered.unshift({
        task: record.task,
        module: record.module,
        promptId: record.promptId,
        mode: record.mode,
        textPreview: record.essayText.slice(0, 140),
        updatedAtIso: record.updatedAtIso,
      });
    }
    try {
      store.setItem(indexKey, JSON.stringify(filtered));
    } catch {
      // ignore index failure
    }
  }

  private removeWritingDraftFromIndex(
    ownerNamespace: string,
    task: 'task1' | 'task2',
    promptId: string,
  ): void {
    const store = this.getStorage();
    if (!store) return;
    const indexKey = `${ownerNamespace}:index:writing_single`;
    const cur = this.readJsonSafe<
      Array<{
        task: 'task1' | 'task2';
        promptId: string;
      }>
    >(indexKey);
    if (!cur.ok || !Array.isArray(cur.value)) return;
    const filtered = cur.value.filter(
      (item) => !(item.task === task && item.promptId === promptId),
    );
    try {
      store.setItem(indexKey, JSON.stringify(filtered));
    } catch {
      // ignore
    }
  }

  /* ------------------------------------------------------------------------
     2. Custom Writing Drafts (Durable + Multi-Tab Conflict Protected)
     ------------------------------------------------------------------------ */

  buildWritingCustomKey(ownerNamespace: string, slot: string): string {
    return `${ownerNamespace}:draft:writing_custom:${encodeURIComponent(slot)}`;
  }

  loadWritingCustomDraft(
    ownerNamespace: string,
    slot = 'primary',
  ): WritingCustomDraftRecord | null {
    const key = this.buildWritingCustomKey(ownerNamespace, slot);
    const res = this.readJsonSafe<WritingCustomDraftRecord>(key, ownerNamespace);
    return res.ok && res.value && res.value.kind === 'writing_custom'
      ? res.value
      : null;
  }

  saveWritingCustomDraft(params: {
    ownerNamespace: string;
    slot?: string;
    draft: Omit<
      WritingCustomDraftRecord,
      'schemaVersion' | 'kind' | 'revision' | 'lastWriterTabId' | 'updatedAtIso'
    >;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<WritingCustomDraftRecord> {
    const slot = params.slot ?? 'primary';
    const key = this.buildWritingCustomKey(params.ownerNamespace, slot);
    const existing = this.readJsonSafe<WritingCustomDraftRecord>(
      key,
      params.ownerNamespace,
    );
    const nextRevision = Math.max(
      (params.expectedBaseRevision ?? 0) + 1,
      existing.ok && existing.value && params.forceOverwriteConflict
        ? existing.value.revision + 1
        : (params.expectedBaseRevision ?? 0) + 1,
    );
    const record: WritingCustomDraftRecord = {
      ...params.draft,
      schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
      kind: 'writing_custom',
      revision: nextRevision,
      lastWriterTabId: getCurrentBrowserTabId(),
      updatedAtIso: new Date().toISOString(),
    };
    return this.writeVersionedRecord({
      key,
      nextRecord: record,
      expectedBaseRevision: params.expectedBaseRevision,
      forceOverwriteConflict: params.forceOverwriteConflict,
    });
  }

  /* ------------------------------------------------------------------------
     3. Active-Session Index for Full Writing Exam (Remediates V21-01!)
     ------------------------------------------------------------------------ */

  private saveActiveSessionPointer<T extends { sessionId: string; updatedAtIso: string }>(
    key: string, result: DurableWriteResult<T>,
  ): DurableWriteResult<T> {
    if (!result.ok) return result;
    const storage = this.getStorage();
    if (!storage) return this.pipelineStorageError('storage_unavailable');
    const pointer = JSON.stringify({ sessionId: result.record.sessionId, updatedAtIso: result.record.updatedAtIso });
    try {
      storage.setItem(key, pointer);
      return storage.getItem(key) === pointer ? result : this.pipelineStorageError('verify_mismatch');
    } catch (error) {
      return this.pipelineStorageError(error instanceof Error && error.name === 'QuotaExceededError'
        ? 'quota_exceeded' : 'storage_unavailable');
    }
  }

  private buildFullWritingActiveKey(ownerNamespace: string): string {
    return `${ownerNamespace}:active_session:writing_full_exam`;
  }

  loadActiveFullWritingSession(
    ownerNamespace: string,
  ): FullWritingSessionRecord | null {
    const ptrKey = this.buildFullWritingActiveKey(ownerNamespace);
    const ptr = this.readJsonSafe<{ sessionId: string }>(ptrKey);
    if (!ptr.ok || !ptr.value || typeof ptr.value.sessionId !== 'string') {
      return null;
    }
    const sessionKey = `${ownerNamespace}:session:writing_full:${ptr.value.sessionId}`;
    const rec = this.readJsonSafe<FullWritingSessionRecord>(
      sessionKey,
      ownerNamespace,
    );
    return rec.ok && rec.value && rec.value.kind === 'writing_full_exam'
      ? rec.value
      : null;
  }

  saveFullWritingSession(params: {
    ownerNamespace: string;
    session: Omit<
      FullWritingSessionRecord,
      'schemaVersion' | 'kind' | 'revision' | 'lastWriterTabId' | 'updatedAtIso'
    >;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<FullWritingSessionRecord> {
    const active = this.loadActiveFullWritingSession(params.ownerNamespace);
    if (active && active.sessionId !== params.session.sessionId) {
      return { ok: false, status: 'conflict', remoteRecord: active,
        messageVi: 'Một thẻ khác đang mở phiên luyện trên thiết bị này. Hãy kiểm tra phiên đó trước khi lưu.' };
    }
    const sessionKey = `${params.ownerNamespace}:session:writing_full:${params.session.sessionId}`;
    const existing = this.readJsonSafe<FullWritingSessionRecord>(
      sessionKey,
      params.ownerNamespace,
    );
    const nextRevision = Math.max(
      (params.expectedBaseRevision ?? 0) + 1,
      existing.ok && existing.value && params.forceOverwriteConflict
        ? existing.value.revision + 1
        : (params.expectedBaseRevision ?? 0) + 1,
    );
    const record: FullWritingSessionRecord = {
      ...params.session,
      schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
      kind: 'writing_full_exam',
      revision: nextRevision,
      lastWriterTabId: getCurrentBrowserTabId(),
      updatedAtIso: new Date().toISOString(),
    };
    const res = this.writeVersionedRecord({
      key: sessionKey,
      nextRecord: record,
      expectedBaseRevision: params.expectedBaseRevision,
      forceOverwriteConflict: params.forceOverwriteConflict,
    });
    return this.saveActiveSessionPointer(
      this.buildFullWritingActiveKey(params.ownerNamespace), res,
    );
  }

  resetActiveFullWritingSession(ownerNamespace: string): void {
    const store = this.getStorage();
    if (!store) return;
    const current = this.loadActiveFullWritingSession(ownerNamespace);
    try {
      store.removeItem(this.buildFullWritingActiveKey(ownerNamespace));
      if (current) {
        store.removeItem(
          `${ownerNamespace}:session:writing_full:${current.sessionId}`,
        );
      }
    } catch {
      // ignore
    }
  }

  /* ------------------------------------------------------------------------
     4. Active-Session Index for Full Speaking & Custom Speaking
     ------------------------------------------------------------------------ */

  private buildFullSpeakingActiveKey(ownerNamespace: string): string {
    return `${ownerNamespace}:active_session:speaking_full_exam`;
  }

  loadActiveFullSpeakingSession(
    ownerNamespace: string,
  ): FullSpeakingSessionRecord | null {
    const ptr = this.readJsonSafe<{ sessionId: string }>(
      this.buildFullSpeakingActiveKey(ownerNamespace),
    );
    if (!ptr.ok || !ptr.value?.sessionId) return null;
    const rec = this.readJsonSafe<FullSpeakingSessionRecord>(
      `${ownerNamespace}:session:speaking_full:${ptr.value.sessionId}`,
      ownerNamespace,
    );
    return rec.ok && rec.value && rec.value.kind === 'speaking_full_exam'
      ? rec.value
      : null;
  }

  saveFullSpeakingSession(params: {
    ownerNamespace: string;
    session: Omit<
      FullSpeakingSessionRecord,
      'schemaVersion' | 'kind' | 'revision' | 'lastWriterTabId' | 'updatedAtIso'
    >;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<FullSpeakingSessionRecord> {
    const active = this.loadActiveFullSpeakingSession(params.ownerNamespace);
    if (active && active.sessionId !== params.session.sessionId) {
      return { ok: false, status: 'conflict', remoteRecord: active,
        messageVi: 'Một thẻ khác đang mở phiên luyện trên thiết bị này. Hãy kiểm tra phiên đó trước khi lưu.' };
    }
    const sessionKey = `${params.ownerNamespace}:session:speaking_full:${params.session.sessionId}`;
    const existing = this.readJsonSafe<FullSpeakingSessionRecord>(
      sessionKey,
      params.ownerNamespace,
    );
    const nextRevision = Math.max(
      (params.expectedBaseRevision ?? 0) + 1,
      existing.ok && existing.value && params.forceOverwriteConflict
        ? existing.value.revision + 1
        : (params.expectedBaseRevision ?? 0) + 1,
    );
    const record: FullSpeakingSessionRecord = {
      ...params.session,
      schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
      kind: 'speaking_full_exam',
      revision: nextRevision,
      lastWriterTabId: getCurrentBrowserTabId(),
      updatedAtIso: new Date().toISOString(),
    };
    const res = this.writeVersionedRecord({
      key: sessionKey,
      nextRecord: record,
      expectedBaseRevision: params.expectedBaseRevision,
      forceOverwriteConflict: params.forceOverwriteConflict,
    });
    return this.saveActiveSessionPointer(
      this.buildFullSpeakingActiveKey(params.ownerNamespace), res,
    );
  }

  resetActiveFullSpeakingSession(ownerNamespace: string): void {
    const store = this.getStorage();
    if (!store) return;
    const current = this.loadActiveFullSpeakingSession(ownerNamespace);
    try {
      store.removeItem(this.buildFullSpeakingActiveKey(ownerNamespace));
      if (current) {
        store.removeItem(
          `${ownerNamespace}:session:speaking_full:${current.sessionId}`,
        );
      }
    } catch {
      // ignore
    }
  }

  loadSpeakingCustomDraft(ownerNamespace: string): SpeakingCustomDraftRecord | null {
    const res = this.readJsonSafe<SpeakingCustomDraftRecord>(
      `${ownerNamespace}:draft:speaking_custom:primary`,
      ownerNamespace,
    );
    return res.ok && res.value && res.value.kind === 'speaking_custom'
      ? res.value
      : null;
  }

  saveSpeakingCustomDraft(params: {
    ownerNamespace: string;
    draft: Omit<
      SpeakingCustomDraftRecord,
      'schemaVersion' | 'kind' | 'revision' | 'lastWriterTabId' | 'updatedAtIso'
    >;
    expectedBaseRevision: number | null;
    forceOverwriteConflict?: boolean;
  }): DurableWriteResult<SpeakingCustomDraftRecord> {
    const key = `${params.ownerNamespace}:draft:speaking_custom:primary`;
    const existing = this.readJsonSafe<SpeakingCustomDraftRecord>(
      key,
      params.ownerNamespace,
    );
    const nextRevision = Math.max(
      (params.expectedBaseRevision ?? 0) + 1,
      existing.ok && existing.value && params.forceOverwriteConflict
        ? existing.value.revision + 1
        : (params.expectedBaseRevision ?? 0) + 1,
    );
    const record: SpeakingCustomDraftRecord = {
      ...params.draft,
      schemaVersion: WORKSPACE_STORE_SCHEMA_VERSION,
      kind: 'speaking_custom',
      revision: nextRevision,
      lastWriterTabId: getCurrentBrowserTabId(),
      updatedAtIso: new Date().toISOString(),
    };
    return this.writeVersionedRecord({
      key,
      nextRecord: record,
      expectedBaseRevision: params.expectedBaseRevision,
      forceOverwriteConflict: params.forceOverwriteConflict,
    });
  }

  /* ------------------------------------------------------------------------
     5. Persisted Pending/Completed Job Pipelines (Reload Recovery)
     ------------------------------------------------------------------------ */

  private pipelinePrefix(ownerNamespace: string): string {
    return ownerNamespace + ':pipelines:v4:';
  }

  private pipelineStorageError(errorCode: DurableWriteFailed['errorCode']): DurableWriteFailed {
    return {
      ok: false,
      status: 'save_failed',
      errorCode,
      messageVi: 'Chưa xác minh được lượt nộp trong bộ nhớ trình duyệt. Hãy giữ trang này mở và sao lưu bài làm của bạn.',
    };
  }

  private isPipelineRecord(value: unknown, ownerNamespace: string): value is PersistedPipelineRecord {
    if (!value || typeof value !== 'object') return false;
    const record = value as Partial<PersistedPipelineRecord>;
    return record.ownerNamespace === ownerNamespace
      && typeof record.pipelineId === 'string'
      && typeof record.createdAtIso === 'string'
      && typeof record.updatedAtIso === 'string'
      && (record.apiProfile === 'legacy-c21' || record.apiProfile === 'custom-practice-v1')
      && Array.isArray(record.terminalResultIds)
      && Array.isArray(record.steps) && record.steps.length > 0
      && record.steps.every((step) => step
        && typeof step.submissionIdempotencyKey === 'string'
        && typeof step.enqueueIdempotencyKey === 'string')
      && (!record.intent || (
        record.intent.schemaVersion === 1
        && typeof record.intent.scope === 'string'
        && typeof record.intent.sessionId === 'string'
        && Array.isArray(record.intent.requests)
        && record.intent.requests.length === record.steps.length
        && record.intent.requests.every((request) => request && request.payload
          && (request.skill === 'writing' || request.skill === 'speaking'))
        && record.intentSha256 === pipelineIdentitySha256(record as PersistedPipelineRecord)
      ));
  }

  readPipelines(ownerNamespace: string): PipelineReadResult {
    const storage = this.getStorage();
    if (!storage) return this.pipelineStorageError('storage_unavailable');
    const prefix = this.pipelinePrefix(ownerNamespace);
    const records = new Map<string, PersistedPipelineRecord>();
    try {
      const legacy = JSON.parse(storage.getItem(ownerNamespace + ':pipelines:v3') ?? '[]') as unknown;
      if (!Array.isArray(legacy)) return this.pipelineStorageError('verify_mismatch');
      for (const record of legacy) {
        if (!this.isPipelineRecord(record, ownerNamespace)) return this.pipelineStorageError('verify_mismatch');
        records.set(record.pipelineId, record);
      }
      for (let i = 0; i < storage.length; i++) {
        const key = storage.key(i);
        if (!key?.startsWith(prefix)) continue;
        const record: unknown = JSON.parse(storage.getItem(key) ?? 'null');
        if (!this.isPipelineRecord(record, ownerNamespace) || key !== prefix + record.pipelineId) {
          return this.pipelineStorageError('verify_mismatch');
        }
        records.set(record.pipelineId, record);
      }
    } catch (error) {
      return this.pipelineStorageError(error instanceof SyntaxError ? 'verify_mismatch' : 'storage_unavailable');
    }
    return { ok: true, records: [...records.values()].sort((a, b) => b.updatedAtIso.localeCompare(a.updatedAtIso)) };
  }

  listPipelines(ownerNamespace: string): ReadonlyArray<PersistedPipelineRecord> {
    const result = this.readPipelines(ownerNamespace);
    return result.ok ? result.records : [];
  }

  upsertPipeline(record: PersistedPipelineRecord): DurableWriteResult<PersistedPipelineRecord> {
    const storage = this.getStorage();
    if (!storage) return this.pipelineStorageError('storage_unavailable');
    if (isStorageFailureInjected()) return this.pipelineStorageError('quota_exceeded');
    const key = this.pipelinePrefix(record.ownerNamespace) + record.pipelineId;
    try {
      const previousRaw = storage.getItem(key);
      const previous: unknown = previousRaw === null ? null : JSON.parse(previousRaw);
      if (previousRaw !== null && (!this.isPipelineRecord(previous, record.ownerNamespace)
        || previous.intentSha256 !== record.intentSha256
        || previous.apiProfile !== record.apiProfile
        || previous.compositeIdempotencyKey !== record.compositeIdempotencyKey
        || previous.steps.length !== record.steps.length
        || previous.steps.some((step, index) => (
          step.submissionIdempotencyKey !== record.steps[index].submissionIdempotencyKey
          || step.enqueueIdempotencyKey !== record.steps[index].enqueueIdempotencyKey
        )))) {
        return this.pipelineStorageError('verify_mismatch');
      }
      if (!this.isPipelineRecord(record, record.ownerNamespace)) return this.pipelineStorageError('verify_mismatch');
      const serialized = JSON.stringify(record);
      storage.setItem(key, serialized);
      if (storage.getItem(key) !== serialized) return this.pipelineStorageError('verify_mismatch');
    } catch (error) {
      return this.pipelineStorageError(
        error instanceof SyntaxError ? 'verify_mismatch'
          : error instanceof Error && error.name === 'QuotaExceededError' ? 'quota_exceeded'
            : 'storage_unavailable',
      );
    }
    // Each record owns a key. Account-data cleanup owns deletion; submission does not evict records.
    return { ok: true, status: 'saved_locally', record };
  }

  /* ------------------------------------------------------------------------
     6. Owner-Scoped Local Learning Aids ("Lưu trên thiết bị này")
     ------------------------------------------------------------------------ */

  loadOnboardingGoal(ownerNamespace: string): {
    readonly targetBand: number;
    readonly preferredStudio: 'speaking' | 'writing';
    readonly completed: boolean;
  } {
    const res = this.readJsonSafe<{
      targetBand?: number;
      preferredStudio?: 'speaking' | 'writing';
      completed?: boolean;
    }>(`${ownerNamespace}:learning:onboarding`);
    if (res.ok && res.value) {
      return {
        targetBand:
          typeof res.value.targetBand === 'number' ? res.value.targetBand : 7.0,
        preferredStudio:
          res.value.preferredStudio === 'writing' ? 'writing' : 'speaking',
        completed: Boolean(res.value.completed),
      };
    }
    return { targetBand: 7.0, preferredStudio: 'speaking', completed: false };
  }

  saveOnboardingGoal(
    ownerNamespace: string,
    goal: {
      targetBand: number;
      preferredStudio: 'speaking' | 'writing';
      completed: boolean;
    },
  ): void {
    const store = this.getStorage();
    if (!store) return;
    try {
      store.setItem(`${ownerNamespace}:learning:onboarding`, JSON.stringify(goal));
    } catch {
      // ignore
    }
  }

  loadDailyGoals(
    ownerNamespace: string,
  ): ReadonlyArray<LocalDailyGoalItem> {
    const res = this.readJsonSafe<LocalDailyGoalItem[]>(
      `${ownerNamespace}:learning:daily_goals`,
    );
    return res.ok && Array.isArray(res.value) && res.value.length > 0
      ? res.value
      : DEFAULT_LOCAL_DAILY_GOALS;
  }

  saveDailyGoals(
    ownerNamespace: string,
    goals: ReadonlyArray<LocalDailyGoalItem>,
  ): void {
    const store = this.getStorage();
    if (!store) return;
    try {
      store.setItem(`${ownerNamespace}:learning:daily_goals`, JSON.stringify(goals));
    } catch {
      // ignore
    }
  }

  loadMistakeNotes(
    ownerNamespace: string,
    includeStarterSamplesInDemo: boolean,
  ): ReadonlyArray<LocalMistakeNote> {
    const res = this.readJsonSafe<LocalMistakeNote[]>(
      `${ownerNamespace}:learning:mistakes`,
    );
    if (res.ok && Array.isArray(res.value)) {
      return res.value;
    }
    return includeStarterSamplesInDemo ? STARTER_MISTAKE_NOTES : [];
  }

  saveMistakeNotes(
    ownerNamespace: string,
    notes: ReadonlyArray<LocalMistakeNote>,
  ): void {
    const store = this.getStorage();
    if (!store) return;
    try {
      store.setItem(`${ownerNamespace}:learning:mistakes`, JSON.stringify(notes));
    } catch {
      // ignore
    }
  }

  loadVocabNotes(
    ownerNamespace: string,
    includeStarterSamplesInDemo: boolean,
  ): ReadonlyArray<LocalVocabNote> {
    const res = this.readJsonSafe<LocalVocabNote[]>(
      `${ownerNamespace}:learning:vocab`,
    );
    if (res.ok && Array.isArray(res.value)) {
      return res.value;
    }
    return includeStarterSamplesInDemo ? STARTER_VOCAB_NOTES : [];
  }

  saveVocabNotes(
    ownerNamespace: string,
    notes: ReadonlyArray<LocalVocabNote>,
  ): void {
    const store = this.getStorage();
    if (!store) return;
    try {
      store.setItem(`${ownerNamespace}:learning:vocab`, JSON.stringify(notes));
    } catch {
      // ignore
    }
  }

  purgeOwnerLocalData(ownerNamespace: string, legacyActorId: string | null): number {
    const store = this.getStorage();
    if (!store) return 0;
    const keysToRemove: string[] = [];
    const legacyPrefix = legacyActorId
      ? `ielts_ai_lab:v1:draft:${encodeURIComponent(legacyActorId)}:`
      : null;
    try {
      for (let i = 0; i < store.length; i += 1) {
        const k = store.key(i);
        if (!k) continue;
        if (
          k.startsWith(`${ownerNamespace}:`) ||
          (legacyPrefix !== null && k.startsWith(legacyPrefix))
        ) {
          keysToRemove.push(k);
        }
      }
      for (const k of keysToRemove) {
        store.removeItem(k);
      }
    } catch {
      // ignore
    }
    return keysToRemove.length;
  }
}

/* ==========================================================================
   Unified Dirty-Workspace Protection Registry (Remediates V2-04, V21-02, V21-03)
   ========================================================================== */

export interface RegisteredWorkspaceEntry {
  readonly workspaceId: string;
  readonly ownerNamespace: string;
  readonly titleVi: string;
  readonly persistenceStatus: PersistenceSaveStatus;
  readonly hasActiveRecording: boolean;
  readonly hasPendingUpload: boolean;
  readonly flushSave: () => Promise<{ readonly ok: boolean }>;
  readonly exportBackupAudio?: () => { readonly fileName: string; readonly blob: Blob } | undefined;
  readonly exportBackupTxt: () => {
    readonly fileName: string;
    readonly content: string;
  };
}

export function doesWorkspaceBlockNavigation(
  entry: Pick<
    RegisteredWorkspaceEntry,
    'persistenceStatus' | 'hasActiveRecording' | 'hasPendingUpload'
  >,
): boolean {
  if (entry.hasActiveRecording || entry.hasPendingUpload) {
    return true;
  }
  return (
    entry.persistenceStatus === 'unsaved' ||
    entry.persistenceStatus === 'saving' ||
    entry.persistenceStatus === 'save_failed' ||
    entry.persistenceStatus === 'conflict'
  );
}

export class DirtyWorkspaceRegistry {
  private entries = new Map<string, RegisteredWorkspaceEntry>();
  private listeners = new Set<() => void>();

  upsert(entry: RegisteredWorkspaceEntry): void {
    this.entries.set(entry.workspaceId, entry);
    this.emit();
  }

  unregister(workspaceId: string): void {
    if (this.entries.delete(workspaceId)) {
      this.emit();
    }
  }

  clearOwner(ownerNamespace: string): void {
    let changed = false;
    for (const [id, entry] of this.entries.entries()) {
      if (entry.ownerNamespace === ownerNamespace) {
        this.entries.delete(id);
        changed = true;
      }
    }
    if (changed) this.emit();
  }

  getBlockingWorkspaces(
    ownerNamespace?: string,
  ): ReadonlyArray<RegisteredWorkspaceEntry> {
    const out: RegisteredWorkspaceEntry[] = [];
    for (const entry of this.entries.values()) {
      if (ownerNamespace && entry.ownerNamespace !== ownerNamespace) continue;
      if (doesWorkspaceBlockNavigation(entry)) {
        out.push(entry);
      }
    }
    return out;
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private emit(): void {
    for (const fn of this.listeners) {
      fn();
    }
  }
}

export function buildSafeTxtBackupFilename(prefix: string): string {
  const safe = prefix
    .replace(/[^A-Za-z0-9_-]+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 48);
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  return `${safe || 'lumiband-backup'}-${stamp}.txt`;
}

export function triggerTxtBackupDownload(fileName: string, content: string): void {
  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = url;
    a.download = buildSafeTxtBackupFilename(fileName.replace(/\.txt$/i, ''));
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  } finally {
    setTimeout(() => {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // ignore
      }
    }, 500);
  }
}
