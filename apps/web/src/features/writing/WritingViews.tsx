'use client';

import { eligibleProgress } from '@/services/progress-history';
import { WritingSaveRecoveryActions } from '@/components/lumiband/WritingSaveRecoveryActions';
import { PendingSubmissionList } from '@/components/lumiband/PendingSubmissionList';
import { uploadWritingVisual } from '@/services/durable-upload';
import { useRouter, useSearchParams } from 'next/navigation';
import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AtelierDialog } from '@/components/lumiband/AtelierDialog';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import {
  CatalogTask1VisualStimulus,
  MimiMascot,
} from '@/components/lumiband/MimiMascot';
import { WorkbenchShell } from '@/components/lumiband/WorkbenchShell';
import type {
  CriterionCode,
  CustomPracticeAssessmentHistoryItemV2,
  CustomPracticeAssessmentV2Response,
  CustomPracticeQuestionBankItemV2,
  CustomPracticeSubmissionSnapshotV2Response,
  DisputeReferenceKind,
  PracticeMode,
  StimulusKind,
  StimulusSource,
  TextEvidenceV2,
  VisualAssetV2Response,
  WritingCompositeV2Response,
  WritingModule,
} from '@/contracts/v2/sw-api-v2.types';
import {
  type CatalogWritingItem,
  findWritingCatalogById,
  LUMIBAND_WRITING_CATALOG,
} from '@/domain/catalog-data';
import { countWritingWords } from '@/lib/draft-idempotency';
import {
  buildWritingPracticeHref,
  pickDefaultWritingPrompt,
  resolveWritingDestination,
} from '@/lib/nav-utils';
import {
  reconcileTextareaEditPreservingCrlf,
  segmentSubmissionWithEvidence,
  spliceRawPastePreservingCrlf,
} from '@/lib/unicode-evidence';
import { probeAndValidateVisualImage } from '@/services/media-and-timers';
import {
  createStrongUuid,
  sanitizeSafeMediaOrLinkUrl,
} from '@/services/security-utils';
import {
  buildSafeTxtBackupFilename,
  type FullWritingSessionRecord,
  type PersistenceSaveStatus,
  triggerTxtBackupDownload,
  type WritingCustomDraftRecord,
  type WritingSingleDraftRecord,
} from '@/services/workspace-store';

function localizeLimitationVi(lim: {
  code: string;
  message: string;
  message_vi?: string | null;
}): string {
  if (lim.code === 'task1_visual_context_missing') {
    return 'Chưa xác minh được đủ dữ kiện từ hình của đề. Tiêu chí TA và điểm tổng của bài này vẫn ở trạng thái Chưa chấm.';
  }
  if (lim.message_vi && lim.message_vi.trim()) return lim.message_vi;
  if (lim.code === 'missing_visual_stimulus') {
    return 'Bài Academic Task 1 nộp không kèm biểu đồ đối chiếu nên tiêu chí TA và điểm tổng được giữ Chưa chấm.';
  }
  if (
    lim.code.includes('visual_unverified') ||
    lim.code.includes('unverified_incomplete')
  ) {
    return 'Bài này chưa đủ căn cứ chấm biểu đồ tự động nên TA và điểm tổng được giữ Chưa chấm; các tiêu chí CC, LR, GRA vẫn giữ nguyên.';
  }
  if (lim.code === 'synthetic_demo_attempt') {
    return 'Kết quả mô phỏng cục bộ (Chế độ Demo), tách biệt khỏi thống kê học viên thật.';
  }
  return lim.message;
}

/* ==========================================================================
   1. Writing Studio Overview (/writing when bare URL; forwards /writing?... to Editor)
   ========================================================================== */

export function WritingOverviewOrLegacyEditorRoute() {
  const searchParams = useSearchParams();
  const hasLegacyEditorQuery =
    searchParams.has('task') ||
    searchParams.has('module') ||
    searchParams.has('prompt') ||
    searchParams.has('promptId') ||
    searchParams.has('mode');

  if (hasLegacyEditorQuery) {
    return <WritingSplitEditorView />;
  }
  return <WritingDashboardView />;
}

export function WritingDashboardView() {
  const {
    adapter,
    authState,
    targetBand,
    openIllustrativeSample,
  } = useLumiBand();
  const [historyItems, setHistoryItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const res = await adapter.listAssessments({
        skill: 'writing',
        limit: 20,
      });
      if (!cancelled && res.ok) {
        setHistoryItems(res.data.items);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  const isDemo =
    authState === 'demo_sandbox' || adapter.adapterKind === 'fixture';
  const latestRealScored = eligibleProgress(historyItems, 'writing', !isDemo)[0];

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-lg view-enter">
        <section className="studio-portal portal-writing">
          <div className="stack-md">
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-writing">
                <LumiIcon name="pen" size="sm" />
                <span>WRITING STUDIO</span>
              </span>
              <span className="badge badge-neutral">
                Academic · General Training · Đề tự tạo
              </span>
            </div>

            <h1>Bàn Viết Luận Học Thuật &amp; Thư General Training</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Bố cục hai khung đối xứng yên tĩnh, tự động thu gọn thanh bên trên
              laptop nhỏ, lưu nháp bền vững theo tài khoản và đối chiếu bản sửa
              bài v1 sang v2.
            </p>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <GuardedLink
                href="/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01"
                className="btn btn-writing"
              >
                <LumiIcon name="pen" size="sm" />
                <span>Mở bàn viết Task 2</span>
              </GuardedLink>
              <GuardedLink
                href="/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar"
                className="btn btn-secondary"
              >
                Academic Task 1 (Biểu đồ)
              </GuardedLink>
              <GuardedLink
                href="/writing/editor?task=task1&module=general&prompt=wt1-community-letter-02"
                className="btn btn-secondary"
              >
                General Task 1 (Thư)
              </GuardedLink>
              <GuardedLink href="/writing/custom" className="btn btn-secondary">
                + Tự nhập đề mới
              </GuardedLink>
              <GuardedLink href="/writing/mock" className="btn btn-ghost">
                <LumiIcon name="clock" size="sm" />
                <span>Phòng luyện 60 phút</span>
              </GuardedLink>
            </div>
          </div>

          <div className="card">
            <div className="flex-between">
              <div>
                <span className="field-hint">
                  Điểm Writing gần nhất (Bài xác thực)
                </span>
                <div
                  className="mono"
                  style={{
                    fontSize: '2.05rem',
                    fontWeight: 800,
                    color: 'var(--writing-ink)',
                  }}
                >
                  {latestRealScored &&
                  latestRealScored.overall_estimate !== null
                    ? latestRealScored.overall_estimate.toFixed(1)
                    : 'Chưa có'}{' '}
                  <small
                    style={{ fontSize: '0.86rem', color: 'var(--ink-muted)' }}
                  >
                    / Mục tiêu {targetBand.toFixed(1)}
                  </small>
                </div>
              </div>
              <MimiMascot pose="writing" size="md" />
            </div>

            <p className="field-hint" style={{ marginTop: 8 }}>
              {historyItems.length === 0
                ? 'Chưa có bài viết nào được nộp trong tài khoản này. Mọi bài nộp sẽ giữ nguyên văn bản gốc bất biến.'
                : `Đã ghi nhận ${historyItems.length} bài nộp Writing trong Nhật ký.`}
            </p>

            <div
              className="flex-between"
              style={{
                marginTop: 12,
                paddingTop: 10,
                borderTop: '1px solid var(--border-subtle)',
                fontSize: '0.84rem',
              }}
            >
              <GuardedLink href="/writing/history">
                Nhật ký bài đã chấm ({historyItems.length})
              </GuardedLink>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => openIllustrativeSample('writing')}
              >
                Xem báo cáo mẫu minh họa
              </button>
            </div>
          </div>
        </section>

        <div className="flex-between">
          <h2>Đề viết tiêu biểu theo dạng bài</h2>
          <GuardedLink
            href="/writing/tasks"
            className="btn btn-secondary btn-sm"
          >
            <span>Xem toàn bộ kho đề Writing</span>
            <LumiIcon name="arrowRight" size="sm" />
          </GuardedLink>
        </div>

        <div className="grid-3">
          {LUMIBAND_WRITING_CATALOG.slice(0, 3).map((item) => (
            <div key={item.id} className="card card-interactive stack-md">
              <div className="flex-between">
                <span className="badge badge-writing">{item.categoryLabel}</span>
                <span className="badge badge-brand">{item.subTypeLabel}</span>
              </div>
              <h3>{item.title}</h3>
              <p className="field-hint">
                Khuyến nghị tối thiểu {item.minWords} từ ·{' '}
                {item.recommendedMinutes} phút
              </p>
              <GuardedLink
                href={`/writing/editor?task=${item.task}&module=${item.legacyModuleAlias}&prompt=${item.id}`}
                className="btn btn-writing btn-sm"
                style={{ marginTop: 'auto' }}
              >
                <LumiIcon name="pen" size="sm" />
                <span>Mở bàn viết đề này</span>
              </GuardedLink>
            </div>
          ))}
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   2. Writing Tasks Catalog (/writing/tasks)
   ========================================================================== */

export function WritingTasksView() {
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL');
  const [searchQuery, setSearchQuery] = useState('');

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return LUMIBAND_WRITING_CATALOG.filter((t) => {
      if (categoryFilter !== 'ALL' && t.categoryLabel !== categoryFilter) {
        return false;
      }
      if (
        q &&
        !t.title.toLowerCase().includes(q) &&
        !t.subTypeLabel.toLowerCase().includes(q) &&
        !t.prompt.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [categoryFilter, searchQuery]);

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <h1>Kho Đề IELTS Writing (Academic &amp; General Training)</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Chọn đề biên soạn sạch theo từng dạng biểu đồ, bức thư hoặc bài
              luận học thuật.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <GuardedLink href="/writing/custom" className="btn btn-secondary">
              + Tự nhập đề mới
            </GuardedLink>
            <GuardedLink href="/writing/editor" className="btn btn-writing">
              <span>Vào bàn viết</span>
              <LumiIcon name="arrowRight" size="sm" />
            </GuardedLink>
          </div>
        </div>

        <div className="card flex-between">
          <div className="chip-row">
            {[
              'ALL',
              'Academic Task 1',
              'General Task 1',
              'Writing Task 2',
            ].map((cat) => (
              <button
                key={cat}
                type="button"
                className={`chip${categoryFilter === cat ? ' is-active' : ''}`}
                aria-pressed={categoryFilter === cat}
                onClick={() => setCategoryFilter(cat)}
              >
                {cat === 'ALL' ? 'Tất cả dạng đề' : cat}
              </button>
            ))}
          </div>

          <div style={{ minWidth: 220, flex: 1, maxWidth: 340 }}>
            <label htmlFor="writing-catalog-search" className="sr-only">
              Tìm đề Writing
            </label>
            <input
              id="writing-catalog-search"
              className="input"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Tìm đề (Bar, Table, Letter, Transit)..."
            />
          </div>
        </div>

        {filtered.length === 0 ? (
          <div className="card mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>Không có đề viết nào khớp bộ lọc hiện tại</strong>
              <p className="field-hint">
                Hãy đặt lại bộ lọc hoặc mở bàn Tự nhập đề mới nhé.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => {
                setCategoryFilter('ALL');
                setSearchQuery('');
              }}
            >
              Đặt lại bộ lọc
            </button>
          </div>
        ) : (
          <div className="grid-3">
            {filtered.map((item) => (
              <div key={item.id} className="card card-interactive stack-md">
                <div className="flex-between">
                  <span className="badge badge-writing">
                    {item.categoryLabel} · {item.subTypeLabel}
                  </span>
                </div>
                <h3>{item.title}</h3>
                <p
                  style={{
                    fontSize: '0.86rem',
                    color: 'var(--ink-secondary)',
                  }}
                >
                  {item.prompt.slice(0, 150)}...
                </p>
                <div
                  className="flex-between"
                  style={{
                    marginTop: 'auto',
                    paddingTop: 8,
                    borderTop: '1px solid var(--border-subtle)',
                  }}
                >
                  <span
                    className="mono"
                    style={{ fontSize: '0.78rem', color: 'var(--ink-muted)' }}
                  >
                    Tối thiểu {item.minWords} từ · {item.recommendedMinutes}p
                  </span>
                  <GuardedLink
                    href={`/writing/editor?task=${item.task}&module=${item.legacyModuleAlias}&prompt=${item.id}`}
                    className="btn btn-writing btn-sm"
                  >
                    <LumiIcon name="pen" size="sm" />
                    <span>Mở bàn viết</span>
                  </GuardedLink>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   3. Split-Pane Writing Atelier (/writing/editor, /writing/task2, /writing?...)
   Reproduces V2.1 06-writing-split-pane-1440x900.png + FE-11B-01 fail-closed contract
   ========================================================================== */

export function WritingSplitEditorView({
  fixedTask,
}: {
  readonly fixedTask?: 'task2';
}) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const invalidAlertId = useId();

  const {
    adapter,
    authState,
    preferences,
    ownerNamespace,
    legacyActorId,
    workspaceStore,
    timerEngine,
    dirtyRegistry,
    orchestrator,
    focusMode,
    setFocusMode,
    refreshPipelines,
    pushToast,
  } = useLumiBand();

  const searchString = searchParams.toString();
  const resolvedDest = useMemo(
    () =>
      resolveWritingDestination({
        fixedTask,
        search: searchString,
      }),
    [fixedTask, searchString],
  );

  const revisionFromParam = searchParams.get('revision_of');

  const activeCatalogItem: CatalogWritingItem = useMemo(() => {
    if (!resolvedDest.ok) {
      return LUMIBAND_WRITING_CATALOG[0];
    }
    return (
      findWritingCatalogById(resolvedDest.promptId) ??
      LUMIBAND_WRITING_CATALOG[0]
    );
  }, [resolvedDest]);

  const [practiceMode, setPracticeMode] = useState<PracticeMode>('daily');
  const [essayText, setEssayText] = useState('');
  const [saveStatus, setSaveStatus] = useState<PersistenceSaveStatus>('idle');
  const [baseRevision, setBaseRevision] = useState<number>(0);
  const [conflictRecord, setConflictRecord] =
    useState<WritingSingleDraftRecord | null>(null);

  const [splitLeftPct, setSplitLeftPct] = useState<number>(44);
  const [isDraggingSplit, setIsDraggingSplit] = useState(false);
  const [serifEditor, setSerifEditor] = useState(false);
  const [mobileTab, setMobileTab] = useState<'prompt' | 'visual' | 'editor'>(
    'editor',
  );
  const [chartZoomPct, setChartZoomPct] = useState<number>(100);
  const [zoomDialogOpen, setZoomDialogOpen] = useState(false);

  const [stimulusOverrideNone, setStimulusOverrideNone] = useState(false);
  const [uploadedVisual, setUploadedVisual] =
    useState<VisualAssetV2Response | null>(null);
  const [uploadedVisualPreview, setUploadedVisualPreview] = useState<
    string | null
  >(null);
  const [visualGuidanceNote, setVisualGuidanceNote] = useState<string | null>(
    null,
  );
  const [uploadingVisual, setUploadingVisual] = useState(false);

  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [consentImage, setConsentImage] = useState(
    preferences.default_cloud_image_consent,
  );

  const [submitting, setSubmitting] = useState(false);
  const [submitStageNote, setSubmitStageNote] = useState<string | null>(null);
  const [errorAlert, setErrorAlert] = useState<{
    readonly title: string;
    readonly message: string;
    readonly hint: string;
    readonly storageBlocked?: boolean;
  } | null>(null);

  const splitContainerRef = useRef<HTMLDivElement | null>(null);
  const sessionIdRef = useRef<string>(createStrongUuid());

  // Sync per-attempt consent defaults when preferences load (without overriding user edits mid-attempt)
  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
    setConsentImage(preferences.default_cloud_image_consent);
  }, [preferences.default_cloud_text_consent, preferences.default_cloud_image_consent]);

  // Hydrate draft ONLY when resolvedDest.ok === true (FE-11B-01 fail-closed invariant!)
  useEffect(() => {
    if (!resolvedDest.ok) {
      setEssayText('');
      setSaveStatus('idle');
      setConflictRecord(null);
      return;
    }

    const loaded = workspaceStore.loadWritingSingleDraft({
      ownerNamespace,
      legacyActorId,
      task: resolvedDest.task,
      promptId: resolvedDest.promptId,
    });

    if (loaded) {
      sessionIdRef.current = loaded.sessionId;
      setEssayText(loaded.essayText);
      setPracticeMode(resolvedDest.modeOverride ?? loaded.mode);
      setBaseRevision(loaded.revision);
      setSaveStatus(loaded.essayText.length > 0 ? 'saved_locally' : 'idle');
      setConflictRecord(null);
      setStimulusOverrideNone(loaded.stimulusSource === 'none' && activeCatalogItem.hasVisual);
      setUploadedVisualPreview(loaded.visualPreviewDataUrl);
    } else {
      sessionIdRef.current = createStrongUuid();
      setEssayText('');
      setPracticeMode(resolvedDest.modeOverride ?? 'daily');
      setBaseRevision(0);
      setSaveStatus('idle');
      setConflictRecord(null);
      setStimulusOverrideNone(false);
      setUploadedVisual(null);
      setUploadedVisualPreview(null);
    }
  }, [
    resolvedDest,
    ownerNamespace,
    legacyActorId,
    workspaceStore,
    activeCatalogItem.hasVisual,
  ]);

  // Timer tick (20-min Task 1 / 40-min Task 2 pauseable practice countdown)
  const timerId = resolvedDest.ok
    ? `writing_editor_${resolvedDest.task}_${resolvedDest.promptId}`
    : 'writing_editor_locked';
  const [timerSnap, setTimerSnap] = useState(() =>
    timerEngine.ensureTimer({
      ownerNamespace,
      timerId,
      mode: 'countdown_practice',
      durationSeconds: activeCatalogItem.recommendedMinutes * 60,
    }),
  );

  useEffect(() => {
    const snap = timerEngine.ensureTimer({
      ownerNamespace,
      timerId,
      mode: 'countdown_practice',
      durationSeconds: activeCatalogItem.recommendedMinutes * 60,
    });
    setTimerSnap(snap);
    const iv = setInterval(() => {
      setTimerSnap(timerEngine.getSnapshot(ownerNamespace, timerId));
    }, 500);
    return () => clearInterval(iv);
  }, [
    timerEngine,
    ownerNamespace,
    timerId,
    activeCatalogItem.recommendedMinutes,
  ]);

  const effectiveStimulusSource: StimulusSource = useMemo(() => {
    if (activeCatalogItem.task !== 'task1' || activeCatalogItem.module !== 'academic') {
      return 'none';
    }
    if (stimulusOverrideNone) return 'none';
    if (uploadedVisual) return 'private_upload';
    return activeCatalogItem.hasVisual ? 'approved_dataset' : 'none';
  }, [activeCatalogItem, stimulusOverrideNone, uploadedVisual]);

  const persistCurrentDraft = useCallback(
    (
      nextText: string,
      nextMode: PracticeMode,
      forceOverwrite = false,
    ): { ok: boolean } => {
      if (!resolvedDest.ok) return { ok: false };
      const res = workspaceStore.saveWritingSingleDraft({
        ownerNamespace,
        legacyActorId,
        expectedBaseRevision: baseRevision,
        forceOverwriteConflict: forceOverwrite,
        draft: {
          ownerNamespace,
          sessionId: sessionIdRef.current,
          task: resolvedDest.task,
          module: activeCatalogItem.module,
          promptId: resolvedDest.promptId,
          promptTextSnapshot: activeCatalogItem.prompt,
          mode: nextMode,
          essayText: nextText,
          stimulusSource: effectiveStimulusSource,
          stimulusKind:
            uploadedVisual?.stimulus_kind ??
            activeCatalogItem.stimulusKind ??
            'bar_chart',
          visualAssetId: uploadedVisual?.visual_asset_id ?? null,
          visualPreviewDataUrl: uploadedVisualPreview,
          visualPromptConfirmed: true,
          gtLetterContext: activeCatalogItem.gtLetterContext ?? null,
          elapsedSeconds: timerSnap.elapsedSeconds,
        },
      });

      if (res.ok) {
        setBaseRevision(res.record.revision);
        setSaveStatus(nextText.length > 0 ? 'saved_locally' : 'idle');
        setConflictRecord(null);
        return { ok: true };
      }
      if (res.status === 'conflict') {
        setSaveStatus('conflict');
        setConflictRecord(res.remoteRecord);
        return { ok: false };
      }
      setSaveStatus('save_failed');
      return { ok: false };
    },
    [
      resolvedDest,
      workspaceStore,
      ownerNamespace,
      legacyActorId,
      baseRevision,
      activeCatalogItem,
      effectiveStimulusSource,
      uploadedVisual,
      uploadedVisualPreview,
      timerSnap.elapsedSeconds,
    ],
  );

  // Listen for multi-tab remote saves on the exact same storage key (V21-03)
  useEffect(() => {
    if (!resolvedDest.ok) return;
    const expectedKey = workspaceStore.buildWritingSingleKey(
      ownerNamespace,
      resolvedDest.task,
      resolvedDest.promptId,
    );
    return workspaceStore.onRemoteTabUpdate((payload) => {
      if (
        payload.ownerNamespace === ownerNamespace &&
        payload.storageKey === expectedKey &&
        payload.revision > baseRevision
      ) {
        const remote = workspaceStore.loadWritingSingleDraft({
          ownerNamespace,
          legacyActorId,
          task: resolvedDest.task,
          promptId: resolvedDest.promptId,
        });
        if (remote && remote.essayText !== essayText) {
          setSaveStatus('conflict');
          setConflictRecord(remote);
        }
      }
    });
  }, [
    resolvedDest,
    workspaceStore,
    ownerNamespace,
    legacyActorId,
    baseRevision,
    essayText,
  ]);

  // Register workspace in unified DirtyWorkspaceRegistry (V2-04, V21-02, V21-03)
  const workspaceId = `writing_editor_${fixedTask ?? 'flex'}`;
  useEffect(() => {
    if (!resolvedDest.ok) {
      dirtyRegistry.unregister(workspaceId);
      return;
    }
    dirtyRegistry.upsert({
      workspaceId,
      ownerNamespace,
      titleVi: `Bàn viết ${activeCatalogItem.title}`,
      persistenceStatus: saveStatus,
      hasActiveRecording: false,
      hasPendingUpload: uploadingVisual,
      flushSave: async () => persistCurrentDraft(essayText, practiceMode, false),
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename(`writing-${activeCatalogItem.id}`),
        content: `LumiBand Writing Backup\nPrompt: ${activeCatalogItem.title}\n\n${essayText}`,
      }),
    });
    return () => dirtyRegistry.unregister(workspaceId);
  }, [
    resolvedDest,
    dirtyRegistry,
    workspaceId,
    ownerNamespace,
    activeCatalogItem,
    saveStatus,
    uploadingVisual,
    persistCurrentDraft,
    essayText,
    practiceMode,
  ]);

  // Pointer drag split-pane resize
  useEffect(() => {
    if (!isDraggingSplit) return;
    const onMove = (ev: MouseEvent) => {
      const container = splitContainerRef.current;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pct = Math.round(((ev.clientX - rect.left) / rect.width) * 100);
      setSplitLeftPct(Math.max(30, Math.min(62, pct)));
    };
    const onUp = () => setIsDraggingSplit(false);
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [isDraggingSplit]);

  const fileReadGeneration = useRef(0);
  const visualUploadGeneration = useRef(0);
  useEffect(() => () => {
    fileReadGeneration.current++;
    visualUploadGeneration.current++;
  }, [ownerNamespace, workspaceId]);

  const handleTextareaChange = (nextDomVal: string) => {
    if (!resolvedDest.ok) return;
    fileReadGeneration.current++;
    const reconciled = reconcileTextareaEditPreservingCrlf(
      essayText,
      nextDomVal,
    );
    setEssayText(reconciled);
    setSaveStatus('unsaved');
    persistCurrentDraft(reconciled, practiceMode, false);
  };

  const handleRawTxtUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || !resolvedDest.ok) return;
    const generation = ++fileReadGeneration.current;
    const epoch = adapter.getAuthEpoch();
    try {
      const rawStr = new TextDecoder('utf-8').decode(await file.arrayBuffer());
      if (generation !== fileReadGeneration.current || epoch !== adapter.getAuthEpoch()) return;
      setEssayText(rawStr);
      persistCurrentDraft(rawStr, practiceMode, false);
      pushToast(`Đã nạp nguyên vẹn tệp văn bản (${file.name}).`, 'success');
    } catch {
      if (generation === fileReadGeneration.current && epoch === adapter.getAuthEpoch()) {
        pushToast('Không đọc được tệp văn bản. Bản nháp hiện tại vẫn được giữ.', 'warning');
      }
    }
  };

  const handlePrivateChartUpload = async (
    e: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    const token = ++visualUploadGeneration.current;
    const epoch = adapter.getAuthEpoch();
    const current = () => token === visualUploadGeneration.current && epoch === adapter.getAuthEpoch();

    const stimKind: StimulusKind = activeCatalogItem.stimulusKind ?? 'bar_chart';
    const preflight = await probeAndValidateVisualImage({
      blob: file,
      stimulusKind: stimKind,
    });
    if (!current()) return;
    if (!preflight.ok) {
      setErrorAlert({
        title: 'Tệp ảnh biểu đồ chưa hợp lệ',
        message: preflight.messageVi,
        hint: 'Vui lòng chọn ảnh PNG, JPEG hoặc WebP dưới 5 MiB.',
      });
      return;
    }

    setVisualGuidanceNote(preflight.f05GuidanceNoteVi);

    if (authState !== 'authenticated' && authState !== 'demo_sandbox') {
      setErrorAlert({
        title: 'Cần đăng nhập để tải ảnh biểu đồ riêng lên máy chủ',
        message: 'Bản nháp bài viết của bạn vẫn được lưu an toàn trên thiết bị này.',
        hint: 'Đăng nhập tài khoản học viên để đính kèm ảnh chấm Task 1.',
      });
      return;
    }

    setUploadingVisual(true);
    setErrorAlert(null);
    try {
      const upRes = await uploadWritingVisual(adapter, ownerNamespace, {
        scope: 'writing:' + activeCatalogItem.id,
        replaceArtifactId: uploadedVisual?.visual_asset_id,
      }, {
        file,
        fileName: file.name,
        stimulusKind: stimKind,
      });
      if (!current()) return;
      if (!upRes.ok) {
        setErrorAlert({
          title: upRes.error.userTitleVi,
          message: upRes.error.userMessageVi,
          hint: upRes.error.recoveryHintVi,
        });
        return;
      }

      const reader = new FileReader();
      reader.onload = () => {
        const resStr = typeof reader.result === 'string' ? reader.result : null;
        setUploadedVisualPreview(sanitizeSafeMediaOrLinkUrl(resStr));
      };
      reader.readAsDataURL(file);

      setUploadedVisual(upRes.data);
      setStimulusOverrideNone(false);
      pushToast('Đã tải ảnh biểu đồ riêng lên thành công.', 'success');
    } finally {
      if (current()) setUploadingVisual(false);
    }
  };

  const handleDestinationSwitch = (next: {
    task: 'task1' | 'task2';
    module: 'academic' | 'general';
    promptId?: string;
    mode?: PracticeMode;
  }) => {
    const chosenPromptId =
      next.promptId ?? pickDefaultWritingPrompt(next.task, next.module).id;
    const targetUrl = buildWritingPracticeHref({
      task: next.task,
      module: next.module,
      promptId: chosenPromptId,
      mode: next.mode ?? practiceMode,
    });
    router.push(targetUrl);
  };

  const handleSubmitWriting = async () => {
    if (!resolvedDest.ok) return;
    setErrorAlert(null);

    if (authState !== 'authenticated' && authState !== 'demo_sandbox') {
      setErrorAlert({
        title: 'Vui lòng đăng nhập trước khi gửi bài chấm',
        message:
          'Bản nháp của bạn đã được lưu trên thiết bị này. Hãy đăng nhập để gửi bài lên hệ thống chấm.',
        hint: 'Bấm nút Đăng nhập ở góc trên bên phải.',
      });
      return;
    }

    if (essayText.trim().length === 0) {
      setErrorAlert({
        title: 'Bài viết đang để trống',
        message:
          'Vui lòng nhập nội dung bài luận tiếng Anh trước khi bấm Nộp bài (hệ thống không bao giờ tự điền bài mẫu).',
        hint: 'Viết bài vào khung soạn thảo bên phải.',
      });
      return;
    }

    if (practiceMode === 'mock') {
      setErrorAlert({
        title: 'Chế độ Thi thử hiệu chuẩn hiện đang tạm đóng trên máy chủ',
        message:
          'Để không tự ý hạ cấp ngầm chế độ bạn đã chọn, vui lòng chuyển sang Luyện hằng ngày hoặc Phân tích sâu để gửi chấm.',
        hint: 'Chọn chế độ Luyện hằng ngày hoặc Phân tích sâu ngay bên dưới.',
      });
      return;
    }

    setSubmitting(true);
    setSubmitStageNote('Đang đóng băng bản chụp bài viết và gửi lên máy chủ...');
    try {
      const submissionStimulusSource = effectiveStimulusSource === 'approved_dataset'
        && !activeCatalogItem.approvedStimulusId ? 'none' : effectiveStimulusSource;
      const builderInput =
        activeCatalogItem.task === 'task1' &&
        activeCatalogItem.module === 'academic'
          ? ({
              kind: 'academic_task1',
              mode: practiceMode,
              answer: essayText,
              prompt: activeCatalogItem.prompt,
              promptId: activeCatalogItem.id,
              promptVersion: activeCatalogItem.version,
              promptTitle: activeCatalogItem.title,
              stimulusSource: submissionStimulusSource,
              approvedStimulusId:
                submissionStimulusSource === 'approved_dataset'
                  ? (activeCatalogItem.approvedStimulusId ?? null)
                  : null,
              visualAssetId:
                effectiveStimulusSource === 'private_upload'
                  ? (uploadedVisual?.visual_asset_id ?? null)
                  : null,
              visualPromptTranscriptionConfirmed: true,
              consent: {
                cloud_text: consentText,
                cloud_image: consentImage,
              },
              useExtendedProfile:
                adapter.getActiveProfile() === 'custom-practice-v1',
            } as const)
          : activeCatalogItem.task === 'task1'
            ? ({
                kind: 'gt_task1',
                mode: practiceMode,
                answer: essayText,
                prompt: activeCatalogItem.prompt,
                promptId: activeCatalogItem.id,
                promptVersion: activeCatalogItem.version,
                promptTitle: activeCatalogItem.title,
                gtLetterContext: activeCatalogItem.gtLetterContext ?? null,
                consent: {
                  cloud_text: consentText,
                  cloud_image: false,
                },
                useExtendedProfile:
                  adapter.getActiveProfile() === 'custom-practice-v1',
              } as const)
            : ({
                kind: 'task2',
                module: activeCatalogItem.module,
                mode: practiceMode,
                answer: essayText,
                prompt: activeCatalogItem.prompt,
                promptId: activeCatalogItem.id,
                promptVersion: activeCatalogItem.version,
                promptTitle: activeCatalogItem.title,
                consent: {
                  cloud_text: consentText,
                  cloud_image: false,
                },
                useExtendedProfile:
                  adapter.getActiveProfile() === 'custom-practice-v1',
              } as const);

      const outcome = await orchestrator.submitSingleWriting({
        ownerNamespace,
        lockKey: `single_writing_${activeCatalogItem.id}`,
        titleSnapshot: activeCatalogItem.title,
        promptSnapshot: activeCatalogItem.prompt,
        builderInput,
        onProgress: (p) => {
          refreshPipelines();
          const st = p.steps[0]?.jobState;
          if (st === 'queued') {
            setSubmitStageNote('Đã ghi nhận bài nộp · Đang xếp hàng chấm...');
          } else if (st === 'processing') {
            setSubmitStageNote(
              'Đang phân tích 4 tiêu chí Writing và trích xuất bằng chứng câu chữ...',
            );
          }
        },
      });

      refreshPipelines();

      if (!outcome.ok) {
        setErrorAlert({
          title: outcome.userTitleVi,
          message: outcome.userMessageVi,
          hint: outcome.recoveryHintVi,
          storageBlocked: outcome.storageBlocked,
        });
        return;
      }

      const assessmentId = outcome.assessments[0]?.assessment_id;
      if (assessmentId) {
        router.push(
          `/writing/result?assessment_id=${encodeURIComponent(assessmentId)}`,
        );
      }
    } finally {
      setSubmitting(false);
      setSubmitStageNote(null);
    }
  };

  const wordCount = countWritingWords(essayText);
  const matchingTaskPrompts = LUMIBAND_WRITING_CATALOG.filter((item) => {
    if (!resolvedDest.ok) return true;
    return (
      item.task === resolvedDest.task &&
      item.legacyModuleAlias === resolvedDest.module
    );
  });

  const hidePromptMobile =
    mobileTab === 'editor' ? ' mobile-pane-hidden' : '';
  const hideEditorMobile =
    mobileTab !== 'editor' ? ' mobile-pane-hidden' : '';

  return (
    <WorkbenchShell studio="writing" allowGuestLocalDrafting>
      <div className="stack-md view-enter">
        {/* Fail-Closed Invalid URL Banner (FE-11B-01 R05-R08) */}
        {!resolvedDest.ok ? (
          <div
            id={invalidAlertId}
            className="banner banner-danger"
            role="alert"
            data-testid="invalid-destination-alert"
          >
            <div className="stack-xs">
              <strong>
                Đường dẫn đề bài không hợp lệ ({resolvedDest.code})
              </strong>
              <span>{resolvedDest.messageVi}</span>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              aria-describedby={invalidAlertId}
              data-testid="reset-valid-destination-button"
              onClick={() => {
                const validUrl = buildWritingPracticeHref({
                  task: resolvedDest.fallback.task,
                  module: resolvedDest.fallback.module,
                  promptId: resolvedDest.fallback.promptId,
                  mode: 'daily',
                });
                router.replace(validUrl);
              }}
            >
              Đặt lại về đề hợp lệ
            </button>
          </div>
        ) : null}

        {/* Top Atelier Context & Split Ratio Controls */}
        <div className="flex-between">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              flexWrap: 'wrap',
              minWidth: 0,
            }}
          >
            <span className="badge badge-writing">
              {activeCatalogItem.categoryLabel} ·{' '}
              {activeCatalogItem.subTypeLabel}
            </span>
            {revisionFromParam ? (
              <span className="badge badge-brand">
                Bản sửa bài v2 (Bài gốc được giữ bất biến)
              </span>
            ) : null}
            <h1 style={{ fontSize: '1.18rem' }}>{activeCatalogItem.title}</h1>
          </div>

          <div
            style={{
              display: 'flex',
              gap: 6,
              flexWrap: 'wrap',
              alignItems: 'center',
            }}
          >
            <div
              className="topbar-hide-sm"
              style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}
            >
              <span className="field-hint">Tỷ lệ khung:</span>
              {[36, 44, 52].map((pct) => (
                <button
                  key={pct}
                  type="button"
                  className={`btn btn-sm ${splitLeftPct === pct ? 'btn-writing' : 'btn-ghost'}`}
                  style={{ minHeight: 30, padding: '3px 8px' }}
                  onClick={() => setSplitLeftPct(pct)}
                >
                  {pct}/{100 - pct}
                </button>
              ))}
            </div>

            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setFocusMode(!focusMode)}
              data-testid="toggle-focus-mode-button"
            >
              <LumiIcon
                name={focusMode ? 'minimize' : 'maximize'}
                size="sm"
              />
              <span>
                {focusMode ? 'Thoát tập trung' : 'Chế độ tập trung'}
              </span>
            </button>

            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setSerifEditor(!serifEditor)}
            >
              {serifEditor ? 'Chữ: Không chân' : 'Chữ: Có chân'}
            </button>

            <GuardedLink
              href="/writing/tasks"
              className="btn btn-secondary btn-sm"
            >
              Kho đề
            </GuardedLink>
          </div>
        </div>

        {/* Task / Module / Prompt / Practice Mode Bar (Semantic FE-11B-01 Controls Styled in V2.1 Atelier Card) */}
        <div
          className="card card-paper"
          style={{ padding: '12px 16px' }}
          aria-label="Chọn phần thi, hệ thi và đề bài Writing"
        >
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: 14,
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 12,
                alignItems: 'center',
              }}
            >
              {fixedTask !== 'task2' ? (
                <fieldset
                  style={{
                    border: 'none',
                    margin: 0,
                    padding: 0,
                    display: 'inline-flex',
                    gap: 10,
                    alignItems: 'center',
                  }}
                >
                  <legend className="sr-only">Chọn Task 1 hoặc Task 2</legend>
                  <label
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 5,
                      fontSize: '0.86rem',
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    <input
                      type="radio"
                      name="writing_task"
                      value="task1"
                      checked={resolvedDest.ok && resolvedDest.task === 'task1'}
                      disabled={!resolvedDest.ok}
                      data-testid="radio-task1"
                      onChange={() =>
                        handleDestinationSwitch({
                          task: 'task1',
                          module: resolvedDest.ok
                            ? resolvedDest.module
                            : 'academic',
                        })
                      }
                    />
                    <span>Task 1</span>
                  </label>
                  <label
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 5,
                      fontSize: '0.86rem',
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    <input
                      type="radio"
                      name="writing_task"
                      value="task2"
                      checked={!resolvedDest.ok || resolvedDest.task === 'task2'}
                      disabled={!resolvedDest.ok}
                      data-testid="radio-task2"
                      onChange={() =>
                        handleDestinationSwitch({
                          task: 'task2',
                          module: resolvedDest.ok
                            ? resolvedDest.module
                            : 'academic',
                        })
                      }
                    />
                    <span>Task 2</span>
                  </label>
                </fieldset>
              ) : null}

              <fieldset
                style={{
                  border: 'none',
                  margin: 0,
                  padding: 0,
                  display: 'inline-flex',
                  gap: 10,
                  alignItems: 'center',
                }}
              >
                <legend className="sr-only">Chọn hệ thi Academic hoặc General</legend>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    fontSize: '0.86rem',
                    cursor: 'pointer',
                  }}
                >
                  <input
                    type="radio"
                    name="writing_module"
                    value="academic"
                    checked={
                      !resolvedDest.ok || resolvedDest.module === 'academic'
                    }
                    disabled={!resolvedDest.ok}
                    onChange={() =>
                      handleDestinationSwitch({
                        task: resolvedDest.ok ? resolvedDest.task : 'task2',
                        module: 'academic',
                      })
                    }
                  />
                  <span>Academic</span>
                </label>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    fontSize: '0.86rem',
                    cursor: 'pointer',
                  }}
                >
                  <input
                    type="radio"
                    name="writing_module"
                    value="general"
                    checked={
                      resolvedDest.ok && resolvedDest.module === 'general'
                    }
                    disabled={!resolvedDest.ok}
                    onChange={() =>
                      handleDestinationSwitch({
                        task: resolvedDest.ok ? resolvedDest.task : 'task2',
                        module: 'general',
                      })
                    }
                  />
                  <span>General Training</span>
                </label>
              </fieldset>

              <div style={{ minWidth: 230 }}>
                <label htmlFor="editor-prompt-select" className="sr-only">
                  Chọn đề bài Writing
                </label>
                <select
                  id="editor-prompt-select"
                  className="select"
                  style={{ minHeight: 38, padding: '6px 12px', fontSize: '0.86rem' }}
                  disabled={!resolvedDest.ok}
                  value={resolvedDest.ok ? resolvedDest.promptId : ''}
                  data-testid="prompt-select"
                  onChange={(e) => {
                    const nextItem = findWritingCatalogById(e.target.value);
                    if (nextItem) {
                      handleDestinationSwitch({
                        task: nextItem.task,
                        module: nextItem.legacyModuleAlias,
                        promptId: nextItem.id,
                      });
                    }
                  }}
                >
                  {(fixedTask === 'task2'
                    ? LUMIBAND_WRITING_CATALOG.filter((i) => i.task === 'task2')
                    : matchingTaskPrompts.length > 0
                      ? matchingTaskPrompts
                      : LUMIBAND_WRITING_CATALOG
                  ).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <fieldset
              style={{
                border: 'none',
                margin: 0,
                padding: 0,
                display: 'inline-flex',
                gap: 10,
                alignItems: 'center',
              }}
            >
              <legend className="sr-only">Chế độ luyện tập</legend>
              <label
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  fontSize: '0.84rem',
                  cursor: 'pointer',
                }}
              >
                <input
                  type="radio"
                  name="practice_mode"
                  value="daily"
                  checked={practiceMode === 'daily'}
                  disabled={!resolvedDest.ok}
                  data-testid="mode-radio-daily"
                  onChange={() => {
                    setPracticeMode('daily');
                    if (essayText.length > 0) {
                      persistCurrentDraft(essayText, 'daily', false);
                    }
                  }}
                />
                <span>Luyện hằng ngày</span>
              </label>
              <label
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  fontSize: '0.84rem',
                  cursor: 'pointer',
                }}
              >
                <input
                  type="radio"
                  name="practice_mode"
                  value="advanced"
                  checked={practiceMode === 'advanced'}
                  disabled={!resolvedDest.ok}
                  data-testid="mode-radio-advanced"
                  onChange={() => {
                    setPracticeMode('advanced');
                    if (essayText.length > 0) {
                      persistCurrentDraft(essayText, 'advanced', false);
                    }
                  }}
                />
                <span>Phân tích sâu</span>
              </label>
            </fieldset>
          </div>
        </div>

        {/* Multi-Tab Conflict Recovery Banner (V21-03) */}
        {saveStatus === 'conflict' && conflictRecord ? (
          <div
            className="banner banner-warning"
            role="alert"
            data-testid="multitab-conflict-banner"
          >
            <div className="stack-xs">
              <strong>
                Phát hiện phiên bản mới hơn từ một tab trình duyệt khác!
              </strong>
              <span>
                Hệ thống đã tạm dừng ghi đè tự động để bạn chủ động chọn bản
                nháp muốn giữ lại.
              </span>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setEssayText(conflictRecord.essayText);
                  setBaseRevision(conflictRecord.revision);
                  setSaveStatus('saved_locally');
                  setConflictRecord(null);
                }}
                data-testid="conflict-accept-remote-button"
              >
                Nạp bản lưu từ tab kia
              </button>
              <button
                type="button"
                className="btn btn-writing btn-sm"
                onClick={() =>
                  persistCurrentDraft(essayText, practiceMode, true)
                }
                data-testid="conflict-keep-local-button"
              >
                Giữ bài đang gõ ở tab này
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() =>
                  triggerTxtBackupDownload(
                    `conflict-backup-${activeCatalogItem.id}`,
                    essayText,
                  )
                }
              >
                Tải sao lưu .txt
              </button>
            </div>
          </div>
        ) : null}

        {/* Storage Failure Backup Banner (V2-05) */}
        {saveStatus === 'save_failed' ? (
          <div
            className="banner banner-danger"
            role="alert"
            data-testid="storage-save-failed-banner"
          >
            <div>
              <strong>Không thể lưu bền vững vào bộ nhớ trình duyệt:</strong>{' '}
              Bài viết vẫn đang được giữ trên bộ nhớ tạm của tab này. Hãy tải
              tệp sao lưu <code>.txt</code> trước khi đóng trang!
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() =>
                triggerTxtBackupDownload(
                  `backup-${activeCatalogItem.id}`,
                  essayText,
                )
              }
              data-testid="download-txt-backup-button"
            >
              <LumiIcon name="download" size="sm" />
              <span>Tải tệp .txt ngay</span>
            </button>
          </div>
        ) : null}

        {errorAlert ? (
          <div
            className="banner banner-danger"
            role="alert"
            data-testid="writing-submit-error-alert"
          >
            <div className="stack-xs">
              <strong>{errorAlert.title}</strong>
              <span>{errorAlert.message}</span>
              <span style={{ fontSize: '0.8rem' }}>{errorAlert.hint}</span>
              {errorAlert.storageBlocked ? (
                <WritingSaveRecoveryActions fileName={'backup-' + activeCatalogItem.id}
                  draft={essayText} busy={submitting} retry={handleSubmitWriting} dismiss={() => setErrorAlert(null)} />
              ) : null}
            </div>
          </div>
        ) : null}

        {submitStageNote ? (
          <div className="banner banner-info" role="status" aria-live="polite">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <MimiMascot pose="processing" animated={false} />
              <strong>{submitStageNote}</strong>
            </div>
          </div>
        ) : null}

        {/* Mobile 3-Tab Switcher (<960px) */}
        <div
          className="mobile-editor-switcher segmented-tabs"
          role="group"
          aria-label="Chuyển khung đề và khung viết trên di động"
        >
          <button
            type="button"
            className={`seg-tab${mobileTab === 'prompt' ? ' is-active' : ''}`}
            aria-pressed={mobileTab === 'prompt'}
            onClick={() => setMobileTab('prompt')}
          >
            Đề bài
          </button>
          {activeCatalogItem.hasVisual ? (
            <button
              type="button"
              className={`seg-tab${mobileTab === 'visual' ? ' is-active' : ''}`}
              aria-pressed={mobileTab === 'visual'}
              onClick={() => setMobileTab('visual')}
            >
              Biểu đồ
            </button>
          ) : null}
          <button
            type="button"
            className={`seg-tab${mobileTab === 'editor' ? ' is-active' : ''}`}
            aria-pressed={mobileTab === 'editor'}
            onClick={() => setMobileTab('editor')}
          >
            Viết bài ({wordCount} từ)
          </button>
        </div>

        {/* V2.1 Resizable Two-Pane Writing Desk */}
        <div
          ref={splitContainerRef}
          className="writing-split-resizable"
          style={
            {
              '--split-left': `${splitLeftPct}%`,
            } as React.CSSProperties
          }
        >
          {/* LEFT PANE: Prompt, Chart Stimulus or GT Letter Context */}
          <aside
            className={`prompt-pane stack-md${hidePromptMobile}`}
            aria-label="Đề bài và biểu đồ dữ liệu"
          >
            <div className="flex-between">
              <span className="badge badge-brand">
                Khuyến nghị: tối thiểu {activeCatalogItem.minWords} từ ·{' '}
                {activeCatalogItem.recommendedMinutes} phút
              </span>
              <span className="field-hint">
                Kéo thanh giữa hoặc nhấn phím mũi tên
              </span>
            </div>

            {mobileTab !== 'visual' ? (
              <div
                style={{
                  padding: '14px 16px',
                  background: 'var(--bg-paper-warm)',
                  borderRadius: 14,
                  border: '1px solid var(--border-subtle)',
                  lineHeight: 1.68,
                }}
                data-testid="active-prompt-card"
              >
                <p style={{ fontWeight: 650 }}>
                  {resolvedDest.ok
                    ? activeCatalogItem.prompt
                    : 'Đang khóa vùng đề bài do URL không hợp lệ.'}
                </p>
                <p
                  style={{
                    marginTop: 8,
                    fontSize: '0.82rem',
                    color: 'var(--ink-muted)',
                  }}
                >
                  Độ dài tối thiểu {activeCatalogItem.minWords} từ là mức khuyến
                  nghị của bài thi IELTS; bạn vẫn có thể nộp bài ngắn hơn để
                  kiểm tra diễn đạt, miễn là bài không để trống.
                </p>
              </div>
            ) : null}

            {/* General Training Letter Context Card */}
            {resolvedDest.ok &&
            activeCatalogItem.taskSubtype === 'gt_letter' &&
            activeCatalogItem.gtLetterContext ? (
              <div
                className="card card-paper stack-xs"
                style={{ padding: '12px 14px', fontSize: '0.86rem' }}
              >
                <strong>Yêu cầu ngữ cảnh bức thư General Training</strong>
                <div>
                  • <strong>Mục đích thư:</strong>{' '}
                  {activeCatalogItem.gtLetterContext.purpose}
                </div>
                <div>
                  • <strong>Sắc thái văn phong:</strong>{' '}
                  {activeCatalogItem.gtLetterContext.expected_register ===
                  'formal'
                    ? 'Trang trọng (Formal)'
                    : activeCatalogItem.gtLetterContext.expected_register ===
                        'semi_formal'
                      ? 'Bán trang trọng (Semi-formal)'
                      : 'Thân mật (Informal)'}
                </div>
                <div>
                  • <strong>Các ý cần nêu đủ:</strong>{' '}
                  {activeCatalogItem.gtLetterContext.required_bullets.join(
                    ' · ',
                  )}
                </div>
              </div>
            ) : null}

            {/* Academic Task 1 Chart Stimulus & Private Visual Upload */}
            {resolvedDest.ok &&
            activeCatalogItem.task === 'task1' &&
            activeCatalogItem.module === 'academic' ? (
              <div className="stack-sm">
                {effectiveStimulusSource === 'none' ? (
                  <div
                    className="banner banner-warning"
                    data-testid="missing-visual-mode-banner"
                  >
                    <div>
                      <strong>Đang chọn chế độ nộp không kèm biểu đồ:</strong>{' '}
                      Khi thiếu dữ liệu biểu đồ đối chiếu, hệ thống vẫn chấm đầy
                      đủ CC, LR, GRA và giữ trung thực tiêu chí{' '}
                      <strong>TA = Chưa chấm</strong> cùng điểm tổng{' '}
                      <strong>Chưa chấm</strong>.
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setStimulusOverrideNone(false)}
                    >
                      Khôi phục biểu đồ đề
                    </button>
                  </div>
                ) : uploadedVisual && uploadedVisualPreview ? (
                  <div className="chart-evidence-box stack-sm">
                    <div className="flex-between">
                      <span className="badge badge-writing">
                        Ảnh biểu đồ tải lên ({uploadedVisual.width_px}×
                        {uploadedVisual.height_px}px)
                      </span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => {
                          setUploadedVisual(null);
                          setUploadedVisualPreview(null);
                        }}
                      >
                        Gỡ ảnh riêng
                      </button>
                    </div>
                    <img
                      src={uploadedVisualPreview}
                      alt="Ảnh biểu đồ Task 1 do học viên tải lên"
                      style={{
                        maxHeight: 280,
                        borderRadius: 10,
                        objectFit: 'contain',
                        margin: '0 auto',
                      }}
                    />
                  </div>
                ) : activeCatalogItem.chartData ? (
                  <div className="chart-evidence-box stack-sm">
                    {!activeCatalogItem.approvedStimulusId ? (
                      <p className="field-hint">
                        Bạn có thể luyện với biểu đồ này. Khi không có ảnh được xác minh,
                        tiêu chí TA và điểm tổng sẽ để trống.
                      </p>
                    ) : null}
                    <div className="flex-between">
                      <span className="badge badge-writing">
                        Biểu đồ chuẩn của đề bài
                      </span>
                      <div
                        style={{
                          display: 'flex',
                          gap: 4,
                          flexWrap: 'wrap',
                          alignItems: 'center',
                        }}
                      >
                        {[100, 125, 150].map((z) => (
                          <button
                            key={z}
                            type="button"
                            className={`btn btn-sm ${chartZoomPct === z ? 'btn-writing' : 'btn-ghost'}`}
                            style={{ minHeight: 28, padding: '2px 8px' }}
                            onClick={() => setChartZoomPct(z)}
                          >
                            {z}%
                          </button>
                        ))}
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          style={{ minHeight: 28, padding: '2px 8px' }}
                          onClick={() => setZoomDialogOpen(true)}
                        >
                          <LumiIcon name="zoomIn" size="sm" />
                          <span>Mở lớn</span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{ minHeight: 28, padding: '2px 8px' }}
                          onClick={() => setStimulusOverrideNone(true)}
                          data-testid="toggle-no-visual-button"
                        >
                          Thử nộp không ảnh
                        </button>
                      </div>
                    </div>
                    <div
                      className="chart-zoom-stage"
                      style={{ width: `${chartZoomPct}%` }}
                    >
                      <CatalogTask1VisualStimulus
                        chartData={activeCatalogItem.chartData}
                      />
                    </div>
                  </div>
                ) : null}

                <div className="flex-between">
                  <label
                    className="btn btn-secondary btn-sm"
                    style={{ cursor: 'pointer' }}
                  >
                    <LumiIcon name="upload" size="sm" />
                    <span>
                      {uploadingVisual
                        ? 'Đang tải ảnh lên...'
                        : 'Tải ảnh biểu đồ riêng (PNG/JPG/WebP ≤ 5MB)'}
                    </span>
                    <input
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      className="sr-only"
                      onChange={(e) => void handlePrivateChartUpload(e)}
                      data-testid="task1-visual-file-input"
                    />
                  </label>
                  <span className="field-hint">
                    Ảnh rõ, đủ tên trục/đơn vị; nhập lại đề bài
                  </span>
                </div>

                {visualGuidanceNote ? (
                  <p className="field-hint">{visualGuidanceNote}</p>
                ) : null}
              </div>
            ) : null}
          </aside>

          {/* KEYBOARD & POINTER ACCESSIBLE SPLIT RESIZER */}
          <div
            className={`split-resizer${isDraggingSplit ? ' is-dragging' : ''}`}
            role="separator"
            aria-orientation="vertical"
            aria-label="Điều chỉnh tỷ lệ khung đề bài và khung soạn thảo"
            aria-valuemin={30}
            aria-valuemax={62}
            aria-valuenow={splitLeftPct}
            tabIndex={0}
            onMouseDown={() => setIsDraggingSplit(true)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowLeft') {
                e.preventDefault();
                setSplitLeftPct((p) => Math.max(30, p - 4));
              } else if (e.key === 'ArrowRight') {
                e.preventDefault();
                setSplitLeftPct((p) => Math.min(62, p + 4));
              }
            }}
          >
            <div className="split-resizer-grip" />
          </div>

          {/* RIGHT PANE: Spacious Paper-Like Essay Editor */}
          <section
            className={`editor-pane${hideEditorMobile}`}
            aria-label="Khung viết bài luận"
          >
            <div className="editor-toolbar">
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <span
                  className="mono"
                  style={{
                    fontWeight: 800,
                    fontSize: '1.05rem',
                    color: 'var(--writing-ink)',
                  }}
                >
                  <LumiIcon name="clock" size="sm" /> {timerSnap.label}
                </span>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  style={{ minHeight: 32, padding: '4px 10px' }}
                  onClick={() => {
                    const next = timerSnap.running
                      ? timerEngine.pause(ownerNamespace, timerId)
                      : timerEngine.start(ownerNamespace, timerId);
                    setTimerSnap(next);
                  }}
                >
                  {timerSnap.running ? 'Tạm dừng giờ' : 'Bấm giờ luyện'}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ minHeight: 32, padding: '4px 8px' }}
                  onClick={() =>
                    setTimerSnap(
                      timerEngine.reset(
                        ownerNamespace,
                        timerId,
                        activeCatalogItem.recommendedMinutes * 60,
                      ),
                    )
                  }
                >
                  Đặt lại
                </button>
              </div>

              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <span
                  className={`badge mono ${wordCount >= activeCatalogItem.minWords ? 'badge-success' : 'badge-writing'}`}
                  data-testid="editor-word-count"
                >
                  {wordCount} / {activeCatalogItem.minWords} từ
                </span>

                <label
                  className="btn btn-ghost btn-sm"
                  style={{ minHeight: 32, padding: '4px 10px', cursor: 'pointer' }}
                >
                  <LumiIcon name="upload" size="sm" />
                  <span>Nạp tệp .txt</span>
                  <input
                    type="file"
                    accept=".txt,text/plain"
                    className="sr-only"
                    disabled={!resolvedDest.ok}
                    onChange={(e) => void handleRawTxtUpload(e)}
                    data-testid="load-raw-txt-input"
                  />
                </label>

                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ minHeight: 32, padding: '4px 10px' }}
                  disabled={!resolvedDest.ok || essayText.length === 0}
                  onClick={() => {
                    if (!resolvedDest.ok) return;
                    fileReadGeneration.current++;
                    setEssayText('');
                    workspaceStore.clearWritingSingleDraft({
                      ownerNamespace,
                      legacyActorId,
                      task: resolvedDest.task,
                      promptId: resolvedDest.promptId,
                    });
                    setSaveStatus('idle');
                  }}
                  data-testid="clear-draft-button"
                >
                  Xóa nháp
                </button>
              </div>
            </div>

            <label htmlFor="main-essay-textarea" className="sr-only">
              Nội dung bài viết tiếng Anh của bạn
            </label>
            <textarea
              id="main-essay-textarea"
              className={`essay-textarea${serifEditor ? ' serif-text' : ''}`}
              value={essayText}
              disabled={!resolvedDest.ok}
              placeholder={
                resolvedDest.ok
                  ? 'Bắt đầu viết bài luận tiếng Anh của bạn tại đây... Bản nháp được lưu tự động trên thiết bị cho riêng tài khoản của bạn.'
                  : 'Vùng soạn thảo đang tạm khóa để bảo vệ dữ liệu do tham số URL không hợp lệ.'
              }
              onChange={(e) => handleTextareaChange(e.target.value)}
              onPaste={(e) => {
                if (!resolvedDest.ok) return;
                const pasted = e.clipboardData?.getData('text/plain');
                if (pasted && pasted.includes('\r\n')) {
                  e.preventDefault();
                  const el = e.currentTarget;
                  const nextRaw = spliceRawPastePreservingCrlf(
                    essayText,
                    el.selectionStart ?? 0,
                    el.selectionEnd ?? 0,
                    pasted,
                  );
                  setEssayText(nextRaw);
                  persistCurrentDraft(nextRaw, practiceMode, false);
                }
              }}
              spellCheck={false}
              data-testid="essay-editor-textarea"
            />

            <div className="editor-statusbar">
              <span
                className="field-hint"
                role="status"
                aria-live="polite"
                data-testid="draft-save-status"
              >
                {saveStatus === 'saved_locally'
                  ? '✓ Đã lưu trên thiết bị này'
                  : saveStatus === 'save_failed'
                    ? '⚠ Lưu nháp thất bại - Hãy tải bản sao lưu .txt'
                    : saveStatus === 'conflict'
                      ? '⚠ Đang tạm khóa ghi đè do xung đột từ tab khác'
                      : 'Chưa có thay đổi mới'}
              </span>

              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={essayText.length === 0}
                onClick={() =>
                  triggerTxtBackupDownload(
                    `draft-${activeCatalogItem.id}`,
                    essayText,
                  )
                }
              >
                <LumiIcon name="download" size="sm" />
                <span>Xuất .txt</span>
              </button>
            </div>
          </section>
        </div>

        {/* Per-Attempt Consent & Submit Footer */}
        <div className="consent-box">
          <div className="flex-between">
            <strong style={{ fontSize: '0.86rem' }}>
              Xác nhận quyền xử lý dữ liệu cho lượt nộp bài này
            </strong>
            <span className="field-hint">
              Bài nộp gốc sẽ được đóng băng bất biến trước khi gửi chấm
            </span>
          </div>

          <div
            style={{
              display: 'flex',
              gap: 18,
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={consentText}
                  onChange={(e) => setConsentText(e.target.checked)}
                  data-testid="writing-consent-text-checkbox"
                />
                <span>Cho phép AI xử lý bài viết ở lượt nộp này</span>
              </label>

              {effectiveStimulusSource === 'private_upload' ? (
                <label className="consent-check">
                  <input
                    type="checkbox"
                    checked={consentImage}
                    onChange={(e) => setConsentImage(e.target.checked)}
                    data-testid="writing-consent-image-checkbox"
                  />
                  <span>
                    Cho phép gửi kèm ảnh biểu đồ lên mô hình đám mây (tắt vẫn
                    chạy bộ xác minh biểu đồ cục bộ)
                  </span>
                </label>
              ) : null}
            </div>

            <button
              type="button"
              className="btn btn-writing btn-lg"
              disabled={!resolvedDest.ok || submitting}
              onClick={() => void handleSubmitWriting()}
              data-testid="submit-essay-button"
            >
              <LumiIcon name="sparkles" size="sm" />
              <span>
                {submitting ? 'Đang gửi bài chấm...' : 'Nộp bài chấm 4 tiêu chí'}
              </span>
              <LumiIcon name="arrowRight" size="sm" />
            </button>
          </div>
        </div>
      </div>

      {/* Fullscreen Chart Zoom Modal */}
      <AtelierDialog
        open={zoomDialogOpen}
        title={`Biểu đồ chi tiết: ${activeCatalogItem.title}`}
        onClose={() => setZoomDialogOpen(false)}
        variant="wide"
      >
        {activeCatalogItem.chartData ? (
          <CatalogTask1VisualStimulus chartData={activeCatalogItem.chartData} />
        ) : null}
      </AtelierDialog>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   4. Custom Writing Studio (/writing/custom)
   Reproduces V2.1 07-writing-custom-1440x900.png + Question Bank Save/Load
   ========================================================================== */

export function WritingCustomView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedQuestionId = searchParams.get('question_id');

  const {
    adapter,
    preferences,
    ownerNamespace,
    workspaceStore,
    dirtyRegistry,
    orchestrator,
    refreshPipelines,
    pushToast,
  } = useLumiBand();

  const [customQuestionId, setCustomQuestionId] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [task, setTask] = useState<'task1' | 'task2'>('task2');
  const [module, setModule] = useState<WritingModule>('academic');
  const [promptText, setPromptText] = useState('');
  const [essayText, setEssayText] = useState('');
  const [mode, setMode] = useState<PracticeMode>('daily');

  const [stimulusSource, setStimulusSource] =
    useState<StimulusSource>('none');
  const [stimulusKind, setStimulusKind] = useState<StimulusKind>('bar_chart');
  const [visualAssetId, setVisualAssetId] = useState<string | null>(null);
  const [visualPreviewUrl, setVisualPreviewUrl] = useState<string | null>(null);
  const [visualPromptConfirmed, setVisualPromptConfirmed] = useState(true);
  const [f05Note, setF05Note] = useState<string | null>(null);

  const [gtPurpose, setGtPurpose] = useState('');
  const [gtRegister, setGtRegister] = useState<
    'formal' | 'semi_formal' | 'informal'
  >('formal');
  const [gtBulletsRaw, setGtBulletsRaw] = useState('');

  const [saveStatus, setSaveStatus] = useState<PersistenceSaveStatus>('idle');
  const [baseRevision, setBaseRevision] = useState(0);
  const [conflictDraft, setConflictDraft] =
    useState<WritingCustomDraftRecord | null>(null);

  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [consentImage, setConsentImage] = useState(
    preferences.default_cloud_image_consent,
  );
  const [savingToBank, setSavingToBank] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [customStorageBlocked, setCustomStorageBlocked] = useState(false);

  const sessionIdRef = useRef(createStrongUuid());

  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
    setConsentImage(preferences.default_cloud_image_consent);
  }, [preferences]);

  // Hydrate saved Question Bank item if ?question_id= supplied, else load durable custom draft
  useEffect(() => {
    let cancelled = false;
    async function hydrate() {
      if (requestedQuestionId) {
        const qRes = await adapter.getQuestion(requestedQuestionId);
        if (!cancelled && qRes.ok && qRes.data.skill === 'writing') {
          const q: CustomPracticeQuestionBankItemV2 = qRes.data;
          setCustomQuestionId(q.source === 'custom' ? q.question_id : null);
          setTitle(q.title ?? '');
          setTask(q.task === 'task1' ? 'task1' : 'task2');
          setModule(q.module ?? 'academic');
          setPromptText(q.prompt);
          setStimulusSource(q.stimulus_source ?? 'none');
          setVisualAssetId(q.visual_asset_id ?? null);
          if (q.gt_letter_context) {
            setGtPurpose(q.gt_letter_context.purpose);
            setGtRegister(q.gt_letter_context.expected_register);
            setGtBulletsRaw(q.gt_letter_context.required_bullets.join('\n'));
          }
          return;
        }
      }

      const saved = workspaceStore.loadWritingCustomDraft(ownerNamespace);
      if (!cancelled && saved) {
        sessionIdRef.current = saved.sessionId;
        setCustomQuestionId(saved.customQuestionId);
        setTitle(saved.title);
        setTask(saved.task);
        setModule(saved.module);
        setPromptText(saved.promptText);
        setEssayText(saved.essayText);
        setMode(saved.mode);
        setStimulusSource(saved.stimulusSource);
        setStimulusKind(saved.stimulusKind);
        setVisualAssetId(saved.visualAssetId);
        setVisualPreviewUrl(saved.visualPreviewDataUrl);
        setVisualPromptConfirmed(saved.visualPromptConfirmed);
        setGtPurpose(saved.gtPurpose);
        setGtRegister(saved.gtRegister);
        setGtBulletsRaw(saved.gtBullets.join('\n'));
        setBaseRevision(saved.revision);
        setSaveStatus(
          saved.promptText.trim() || saved.essayText.trim()
            ? 'saved_locally'
            : 'idle',
        );
      }
    }
    void hydrate();
    return () => {
      cancelled = true;
    };
  }, [requestedQuestionId, adapter, workspaceStore, ownerNamespace]);

  const persistCustom = useCallback(
    (
      overrides?: Partial<{
        title: string;
        task: 'task1' | 'task2';
        module: WritingModule;
        promptText: string;
        essayText: string;
        stimulusSource: StimulusSource;
        stimulusKind: StimulusKind;
        visualAssetId: string | null;
        visualPreviewUrl: string | null;
        gtPurpose: string;
        gtRegister: 'formal' | 'semi_formal' | 'informal';
        gtBulletsRaw: string;
      }>,
      forceOverwrite = false,
    ): { ok: boolean } => {
      const nextPrompt = overrides?.promptText ?? promptText;
      const nextEssay = overrides?.essayText ?? essayText;
      const bullets = (overrides?.gtBulletsRaw ?? gtBulletsRaw)
        .split('\n')
        .map((b) => b.trim())
        .filter(Boolean);

      const res = workspaceStore.saveWritingCustomDraft({
        ownerNamespace,
        expectedBaseRevision: baseRevision,
        forceOverwriteConflict: forceOverwrite,
        draft: {
          ownerNamespace,
          sessionId: sessionIdRef.current,
          customDraftSlot: 'primary',
          customQuestionId,
          title: overrides?.title ?? title,
          task: overrides?.task ?? task,
          module: overrides?.module ?? module,
          promptText: nextPrompt,
          essayText: nextEssay,
          mode,
          stimulusSource: overrides?.stimulusSource ?? stimulusSource,
          stimulusKind: overrides?.stimulusKind ?? stimulusKind,
          visualAssetId:
            overrides?.visualAssetId !== undefined
              ? overrides.visualAssetId
              : visualAssetId,
          visualPreviewDataUrl:
            overrides?.visualPreviewUrl !== undefined
              ? overrides.visualPreviewUrl
              : visualPreviewUrl,
          visualPromptConfirmed,
          gtPurpose: overrides?.gtPurpose ?? gtPurpose,
          gtRegister: overrides?.gtRegister ?? gtRegister,
          gtBullets: bullets,
          elapsedSeconds: 0,
        },
      });

      if (res.ok) {
        setBaseRevision(res.record.revision);
        setSaveStatus(
          nextPrompt.trim() || nextEssay.trim() ? 'saved_locally' : 'idle',
        );
        setConflictDraft(null);
        return { ok: true };
      }
      if (res.status === 'conflict') {
        setSaveStatus('conflict');
        setConflictDraft(res.remoteRecord);
        return { ok: false };
      }
      setSaveStatus('save_failed');
      return { ok: false };
    },
    [
      promptText,
      essayText,
      gtBulletsRaw,
      workspaceStore,
      ownerNamespace,
      baseRevision,
      customQuestionId,
      title,
      task,
      module,
      mode,
      stimulusSource,
      stimulusKind,
      visualAssetId,
      visualPreviewUrl,
      visualPromptConfirmed,
      gtPurpose,
      gtRegister,
    ],
  );

  // Register custom writing workspace in unified dirty guard (V2-04, NATIVE-01)
  useEffect(() => {
    dirtyRegistry.upsert({
      workspaceId: 'writing_custom_primary',
      ownerNamespace,
      titleVi: title.trim() || 'Bàn viết đề tự tạo',
      persistenceStatus: saveStatus,
      hasActiveRecording: false,
      hasPendingUpload: false,
      flushSave: async () => persistCustom(undefined, false),
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename('custom-writing'),
        content: `Title: ${title}\nPrompt:\n${promptText}\n\nEssay:\n${essayText}`,
      }),
    });
    return () => dirtyRegistry.unregister('writing_custom_primary');
  }, [
    dirtyRegistry,
    ownerNamespace,
    title,
    saveStatus,
    persistCustom,
    promptText,
    essayText,
  ]);

  const customVisualGeneration = useRef(0);
  useEffect(() => () => { customVisualGeneration.current++; }, [ownerNamespace, customQuestionId, stimulusSource, stimulusKind]);

  const handleUploadVisual = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    const token = ++customVisualGeneration.current;
    const epoch = adapter.getAuthEpoch();
    const current = () => token === customVisualGeneration.current && epoch === adapter.getAuthEpoch();
    setErrorBanner(null);

    const probed = await probeAndValidateVisualImage({
      blob: file,
      stimulusKind,
    });
    if (!current()) return;
    if (!probed.ok) {
      setErrorBanner(probed.messageVi);
      return;
    }
    setF05Note(probed.f05GuidanceNoteVi);

    const up = await uploadWritingVisual(adapter, ownerNamespace, {
      scope: 'custom-writing:' + (customQuestionId ?? 'draft'),
      replaceArtifactId: visualAssetId ?? undefined,
    }, {
      file,
      fileName: file.name,
      stimulusKind,
    });
    if (!current()) return;
    if (!up.ok) {
      setErrorBanner(up.error.userMessageVi);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (!current()) return;
      setVisualAssetId(up.data.visual_asset_id);
      setStimulusSource('private_upload');
      const safe = sanitizeSafeMediaOrLinkUrl(
        typeof reader.result === 'string' ? reader.result : null,
      );
      setVisualPreviewUrl(safe);
      persistCustom({
        stimulusSource: 'private_upload',
        visualAssetId: up.data.visual_asset_id,
        visualPreviewUrl: safe,
      });
    };
    reader.readAsDataURL(file);
    pushToast('Đã tải ảnh biểu đồ đề tự tạo lên thành công.', 'success');
  };

  const handleSaveToQuestionBank = async () => {
    setErrorBanner(null);
    if (!promptText.trim()) {
      setErrorBanner('Vui lòng nhập nội dung đề bài tiếng Anh trước khi lưu vào Kho đề.');
      return;
    }
    setSavingToBank(true);
    try {
      const subtype =
        task === 'task1'
          ? module === 'academic'
            ? 'academic_visual_report'
            : 'gt_letter'
          : module === 'academic'
            ? 'academic_essay'
            : 'gt_essay';
      const bullets = gtBulletsRaw
        .split('\n')
        .map((b) => b.trim())
        .filter(Boolean);

      const res = await adapter.createCustomQuestion({
        idempotencyKey: createStrongUuid(),
        payload: {
          title: title.trim() || promptText.trim().slice(0, 60),
          skill: 'writing',
          task,
          module,
          task_subtype: subtype,
          prompt: promptText,
          ...(subtype === 'academic_visual_report'
            ? {
                stimulus_source: stimulusSource,
                visual_asset_id:
                  stimulusSource === 'private_upload' ? visualAssetId : null,
              }
            : {}),
          ...(subtype === 'gt_letter'
            ? {
                gt_letter_context: {
                  purpose: gtPurpose.trim() || 'General correspondence',
                  expected_register: gtRegister,
                  required_bullets:
                    bullets.length > 0 ? bullets : ['Address the main purpose'],
                },
              }
            : {}),
        },
      });
      if (!res.ok) {
        setErrorBanner(res.error.userMessageVi);
        return;
      }
      setCustomQuestionId(res.data.question_id);
      pushToast('Đã lưu đề viết vào Kho đề cá nhân của bạn!', 'success');
    } finally {
      setSavingToBank(false);
    }
  };

  const handleSubmitCustomWriting = async () => {
    setErrorBanner(null);
    setCustomStorageBlocked(false);
    const bullets = gtBulletsRaw
      .split('\n')
      .map((b) => b.trim())
      .filter(Boolean);

    const builderInput =
      task === 'task1' && module === 'academic'
        ? ({
            kind: 'academic_task1',
            mode,
            answer: essayText,
            prompt: promptText,
            customQuestionId,
            promptTitle: title.trim() || null,
            stimulusSource,
            visualAssetId:
              stimulusSource === 'private_upload' ? visualAssetId : null,
            visualPromptTranscriptionConfirmed: visualPromptConfirmed,
            consent: {
              cloud_text: consentText,
              cloud_image: consentImage,
            },
            useExtendedProfile: true,
          } as const)
        : task === 'task1'
          ? ({
              kind: 'gt_task1',
              mode,
              answer: essayText,
              prompt: promptText,
              customQuestionId,
              promptTitle: title.trim() || null,
              gtLetterContext: {
                purpose: gtPurpose,
                expected_register: gtRegister,
                required_bullets: bullets,
              },
              consent: {
                cloud_text: consentText,
                cloud_image: false,
              },
              useExtendedProfile: true,
            } as const)
          : ({
              kind: 'task2',
              module,
              mode,
              answer: essayText,
              prompt: promptText,
              customQuestionId,
              promptTitle: title.trim() || null,
              consent: {
                cloud_text: consentText,
                cloud_image: false,
              },
              useExtendedProfile: true,
            } as const);

    setSubmitting(true);
    try {
      const outcome = await orchestrator.submitSingleWriting({
        ownerNamespace,
        lockKey: 'custom_writing_submit',
        titleSnapshot: title.trim() || 'Đề Writing tự tạo',
        promptSnapshot: promptText,
        builderInput,
        onProgress: () => refreshPipelines(),
      });
      refreshPipelines();
      if (!outcome.ok) {
        setErrorBanner(`${outcome.userTitleVi}: ${outcome.userMessageVi}`);
        setCustomStorageBlocked(Boolean(outcome.storageBlocked));
        return;
      }
      const id = outcome.assessments[0]?.assessment_id;
      if (id) {
        router.push(`/writing/result?assessment_id=${encodeURIComponent(id)}`);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const wordCount = countWritingWords(essayText);
  const minWords = task === 'task1' ? 150 : 250;

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-md view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <span
              className="badge badge-writing"
              style={{ width: 'fit-content' }}
            >
              Đề Writing tự nhập · Lưu nháp &amp; Kho đề cá nhân
            </span>
            <h1>Tự Nhập Đề Writing Mới &amp; Viết Bài Ngay</h1>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={savingToBank}
              onClick={() => void handleSaveToQuestionBank()}
              data-testid="save-custom-writing-to-bank"
            >
              <LumiIcon name="bookmark" size="sm" />
              <span>
                {savingToBank ? 'Đang lưu...' : 'Lưu đề vào Kho đề của tôi'}
              </span>
            </button>
            <GuardedLink
              href="/question-bank"
              className="btn btn-ghost btn-sm"
            >
              Mở Kho đề
            </GuardedLink>
          </div>
        </div>

        {saveStatus === 'conflict' && conflictDraft ? (
          <div className="banner banner-warning" role="alert">
            <div>
              <strong>Xung đột nháp từ tab khác:</strong> Một tab khác vừa cập
              nhật đề tự tạo này.
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setPromptText(conflictDraft.promptText);
                  setEssayText(conflictDraft.essayText);
                  setBaseRevision(conflictDraft.revision);
                  setSaveStatus('saved_locally');
                  setConflictDraft(null);
                }}
              >
                Dùng bản từ tab kia
              </button>
              <button
                type="button"
                className="btn btn-writing btn-sm"
                onClick={() => persistCustom(undefined, true)}
              >
                Giữ bản ở tab này
              </button>
            </div>
          </div>
        ) : null}

        {errorBanner ? (
          <div
            className="banner banner-danger"
            role="alert"
            data-testid="custom-writing-error"
          >
            <div className="stack-xs">
              <span>{errorBanner}</span>
              {customStorageBlocked ? (
                <WritingSaveRecoveryActions fileName="backup-custom-writing"
                  draft={promptText + '\n\n' + essayText} busy={submitting}
                  retry={handleSubmitCustomWriting} dismiss={() => setErrorBanner(null)} />
              ) : null}
            </div>
          </div>
        ) : null}

        <div
          className="writing-split-resizable"
          style={{ '--split-left': '45%' } as React.CSSProperties}
        >
          {/* Left Pane: Task & Evidence Setup */}
          <div className="prompt-pane stack-md">
            <div className="grid-2">
              <div className="field">
                <label className="field-label" htmlFor="cw-task">
                  Phần thi
                </label>
                <select
                  id="cw-task"
                  className="select"
                  value={task}
                  onChange={(e) => {
                    const nextTask =
                      e.target.value === 'task1' ? 'task1' : 'task2';
                    setTask(nextTask);
                    persistCustom({ task: nextTask });
                  }}
                >
                  <option value="task2">Writing Task 2 (Bài luận)</option>
                  <option value="task1">Writing Task 1 (Biểu đồ / Thư)</option>
                </select>
              </div>

              <div className="field">
                <label className="field-label" htmlFor="cw-module">
                  Hệ thi
                </label>
                <select
                  id="cw-module"
                  className="select"
                  value={module}
                  onChange={(e) => {
                    const nextMod: WritingModule =
                      e.target.value === 'general_training'
                        ? 'general_training'
                        : 'academic';
                    setModule(nextMod);
                    persistCustom({ module: nextMod });
                  }}
                >
                  <option value="academic">Academic (Học thuật)</option>
                  <option value="general_training">General Training</option>
                </select>
              </div>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cw-title">
                Tiêu đề gợi nhớ cho đề bài
              </label>
              <input
                id="cw-title"
                className="input"
                type="text"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                  setSaveStatus('unsaved');
                  persistCustom({ title: e.target.value });
                }}
                placeholder="Ví dụ: Đề bài tập lớp tối thứ Tư..."
                data-testid="custom-writing-title-input"
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cw-prompt">
                Nội dung đề bài tiếng Anh (Nhập lại chính xác bằng chữ)
              </label>
              <textarea
                id="cw-prompt"
                className="textarea"
                rows={4}
                value={promptText}
                onChange={(e) => {
                  setPromptText(e.target.value);
                  setSaveStatus('unsaved');
                  persistCustom({ promptText: e.target.value });
                }}
                placeholder="Dán hoặc gõ nguyên văn yêu cầu đề bài tiếng Anh..."
                data-testid="custom-writing-prompt-input"
              />
            </div>

            {/* Conditional Academic Task 1 Private Chart Controls */}
            {task === 'task1' && module === 'academic' ? (
              <div className="card card-paper stack-sm">
                <strong>Nguồn biểu đồ Academic Task 1</strong>
                <p className="field-hint">
                  Ảnh rõ, đủ tên trục/đơn vị; nhập lại đề bài bằng chữ (hệ thống
                  không dùng nhận diện chữ tự động cho văn bản đề bài).
                </p>
                <div className="grid-2">
                  <div className="field">
                    <label className="field-label" htmlFor="cw-stim-src">
                      Chế độ biểu đồ
                    </label>
                    <select
                      id="cw-stim-src"
                      className="select"
                      value={stimulusSource}
                      onChange={(e) => {
                        const s =
                          e.target.value === 'private_upload'
                            ? 'private_upload'
                            : 'none';
                        setStimulusSource(s);
                        persistCustom({ stimulusSource: s });
                      }}
                    >
                      <option value="none">
                        Nộp không kèm ảnh (Chấm ngôn ngữ, giữ TA Chưa chấm)
                      </option>
                      <option value="private_upload">
                        Tải ảnh biểu đồ riêng lên
                      </option>
                    </select>
                  </div>

                  <div className="field">
                    <label className="field-label" htmlFor="cw-stim-kind">
                      Loại biểu đồ
                    </label>
                    <select
                      id="cw-stim-kind"
                      className="select"
                      value={stimulusKind}
                      onChange={(e) =>
                        setStimulusKind(e.target.value as StimulusKind)
                      }
                    >
                      <option value="bar_chart">
                        Biểu đồ cột đơn (Hỗ trợ đọc số liệu)
                      </option>
                      <option value="line_graph">
                        Biểu đồ đường đơn (Hỗ trợ đọc số liệu)
                      </option>
                      <option value="table">
                        Bảng số liệu (Hỗ trợ đọc số liệu)
                      </option>
                      <option value="pie_chart">
                        Biểu đồ tròn (Chấm ngôn ngữ, giữ TA Chưa chấm)
                      </option>
                      <option value="map">
                        Bản đồ (Chấm ngôn ngữ, giữ TA Chưa chấm)
                      </option>
                      <option value="process_diagram">
                        Sơ đồ quy trình (Chấm ngôn ngữ, giữ TA Chưa chấm)
                      </option>
                      <option value="mixed_chart">
                        Biểu đồ kết hợp (Chấm ngôn ngữ, giữ TA Chưa chấm)
                      </option>
                    </select>
                  </div>
                </div>

                <label
                  className="btn btn-secondary btn-sm"
                  style={{ width: 'fit-content', cursor: 'pointer' }}
                >
                  <LumiIcon name="upload" size="sm" />
                  <span>Chọn ảnh PNG / JPEG / WebP (≤ 5 MiB)</span>
                  <input
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    className="sr-only"
                    onChange={(e) => void handleUploadVisual(e)}
                    data-testid="custom-writing-visual-input"
                  />
                </label>

                {f05Note ? <p className="field-hint">{f05Note}</p> : null}

                {visualPreviewUrl ? (
                  <img
                    src={visualPreviewUrl}
                    alt="Xem trước biểu đồ đã tải lên"
                    style={{
                      maxHeight: 180,
                      borderRadius: 10,
                      objectFit: 'contain',
                    }}
                  />
                ) : null}

                {stimulusSource === 'private_upload' ? (
                  <label className="consent-check">
                    <input
                      type="checkbox"
                      checked={visualPromptConfirmed}
                      onChange={(e) =>
                        setVisualPromptConfirmed(e.target.checked)
                      }
                    />
                    <span>
                      Tôi xác nhận đã nhập lại đầy đủ câu hỏi đề bài bằng chữ ở
                      ô trên.
                    </span>
                  </label>
                ) : null}
              </div>
            ) : null}

            {/* Conditional General Training Letter Context */}
            {task === 'task1' && module === 'general_training' ? (
              <div className="card card-paper stack-sm">
                <strong>Ngữ cảnh bức thư General Training Task 1</strong>
                <div className="field">
                  <label className="field-label" htmlFor="cw-gt-purpose">
                    Mục đích viết thư
                  </label>
                  <input
                    id="cw-gt-purpose"
                    className="input"
                    type="text"
                    value={gtPurpose}
                    onChange={(e) => {
                      setGtPurpose(e.target.value);
                      persistCustom({ gtPurpose: e.target.value });
                    }}
                    placeholder="Ví dụ: Request permission to work remotely for two weeks"
                  />
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="cw-gt-reg">
                    Sắc thái văn phong
                  </label>
                  <select
                    id="cw-gt-reg"
                    className="select"
                    value={gtRegister}
                    onChange={(e) => {
                      const reg = e.target.value as
                        | 'formal'
                        | 'semi_formal'
                        | 'informal';
                      setGtRegister(reg);
                      persistCustom({ gtRegister: reg });
                    }}
                  >
                    <option value="formal">Trang trọng (Formal)</option>
                    <option value="semi_formal">
                      Bán trang trọng (Semi-formal)
                    </option>
                    <option value="informal">Thân mật (Informal)</option>
                  </select>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="cw-gt-bullets">
                    Các ý bắt buộc trong đề (Mỗi dòng 1 ý)
                  </label>
                  <textarea
                    id="cw-gt-bullets"
                    className="textarea"
                    rows={3}
                    value={gtBulletsRaw}
                    onChange={(e) => {
                      setGtBulletsRaw(e.target.value);
                      persistCustom({ gtBulletsRaw: e.target.value });
                    }}
                    placeholder={
                      'Explain the situation\nPropose a clear arrangement\nState how you will stay reachable'
                    }
                  />
                </div>
              </div>
            ) : null}
          </div>

          <div className="split-resizer" aria-hidden="true">
            <div className="split-resizer-grip" />
          </div>

          {/* Right Pane: Full Essay Editor */}
          <div className="editor-pane">
            <div className="editor-toolbar">
              <span className="badge badge-writing mono">
                {wordCount} / {minWords} từ khuyến nghị
              </span>
              <span className="field-hint" data-testid="custom-writing-save-status">
                {saveStatus === 'saved_locally'
                  ? '✓ Đã lưu nháp trên thiết bị'
                  : saveStatus === 'save_failed'
                    ? '⚠ Lỗi lưu bộ nhớ - Hãy xuất .txt'
                    : 'Tự động lưu nháp'}
              </span>
            </div>

            <label htmlFor="cw-essay" className="sr-only">
              Bài viết tiếng Anh cho đề tự tạo
            </label>
            <textarea
              id="cw-essay"
              className="essay-textarea"
              value={essayText}
              onChange={(e) => {
                const next = reconcileTextareaEditPreservingCrlf(
                  essayText,
                  e.target.value,
                );
                setEssayText(next);
                setSaveStatus('unsaved');
                persistCustom({ essayText: next });
              }}
              placeholder="Viết bài làm tiếng Anh cho đề tự tạo của bạn tại đây..."
              data-testid="custom-writing-essay-textarea"
            />
          </div>
        </div>

        <div className="consent-box">
          <div className="flex-between">
            <label className="consent-check">
              <input
                type="checkbox"
                checked={consentText}
                onChange={(e) => setConsentText(e.target.checked)}
                data-testid="custom-writing-consent-text"
              />
              <span>Cho phép AI xử lý bài viết ở lượt nộp này</span>
            </label>
            <button
              type="button"
              className="btn btn-writing btn-lg"
              disabled={submitting}
              onClick={() => void handleSubmitCustomWriting()}
              data-testid="custom-writing-submit-button"
            >
              <LumiIcon name="sparkles" size="sm" />
              <span>
                {submitting ? 'Đang gửi chấm...' : 'Nộp chấm đề tự tạo'}
              </span>
            </button>
          </div>
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   5. 60-Minute Full Writing Session (/writing/mock)
   Remediates V2-01 (no Band 7 on empty!), V21-01 (restores both tasks across reload!),
   V2-14 & NATIVE-01 (stable partial keys + 1:2 composite)
   ========================================================================== */

export function WritingFullExamView() {
  const router = useRouter();
  const {
    preferences,
    ownerNamespace,
    workspaceStore,
    timerEngine,
    dirtyRegistry,
    orchestrator,
    refreshPipelines,
    pushToast,
  } = useLumiBand();

  const defaultAcadT1 = findWritingCatalogById('acad-solar-bar-2018-2024-v1')!;
  const defaultGtT1 = findWritingCatalogById('wt1-community-letter-02')!;
  const defaultAcadT2 = findWritingCatalogById('wt2-urban-transit-01')!;
  const defaultGtT2 = findWritingCatalogById('wt2-remote-work-02')!;

  const [session, setSession] = useState<FullWritingSessionRecord>(() => {
    const restored = workspaceStore.loadActiveFullWritingSession(ownerNamespace);
    if (restored) return restored;
    return {
      schemaVersion: 3,
      kind: 'writing_full_exam',
      ownerNamespace,
      sessionId: createStrongUuid(),
      module: 'academic',
      currentTask: 'task1',
      practiceMode: 'daily',
      task1PromptId: defaultAcadT1.id,
      task1PromptSnapshot: defaultAcadT1.prompt,
      task1Essay: '',
      task1StimulusSource: 'approved_dataset',
      task1VisualAssetId: null,
      task2PromptId: defaultAcadT2.id,
      task2PromptSnapshot: defaultAcadT2.prompt,
      task2Essay: '',
      deadlineAtMs: null,
      elapsedSeconds: 0,
      activePipelineId: null,
      revision: 0,
      lastWriterTabId: '',
      updatedAtIso: new Date().toISOString(),
    };
  });

  const [saveStatus, setSaveStatus] = useState<PersistenceSaveStatus>('idle');
  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [submitting, setSubmitting] = useState(false);
  const [rejectBanner, setRejectBanner] = useState<{
    readonly title: string;
    readonly detail: string;
    readonly assessmentIds?: readonly string[];
    readonly storageBlocked?: boolean;
  } | null>(null);

  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
  }, [preferences.default_cloud_text_consent]);

  // Re-hydrate if ownerNamespace changes after auth check resolves
  useEffect(() => {
    const restored = workspaceStore.loadActiveFullWritingSession(ownerNamespace);
    if (restored) {
      setSession(restored);
      setSaveStatus(
        restored.task1Essay.length > 0 || restored.task2Essay.length > 0
          ? 'recovered'
          : 'idle',
      );
    }
  }, [workspaceStore, ownerNamespace]);

  const timerId = `full_writing_${session.sessionId}`;
  const [timerSnap, setTimerSnap] = useState(() =>
    timerEngine.ensureTimer({
      ownerNamespace,
      timerId,
      mode: 'countdown_strict_exam',
      durationSeconds: 3600,
      restoredDeadlineAtMs: session.deadlineAtMs,
    }),
  );

  useEffect(() => {
    const snap = timerEngine.ensureTimer({
      ownerNamespace,
      timerId,
      mode: 'countdown_strict_exam',
      durationSeconds: 3600,
      restoredDeadlineAtMs: session.deadlineAtMs,
    });
    setTimerSnap(snap);
    const iv = setInterval(() => {
      setTimerSnap(timerEngine.getSnapshot(ownerNamespace, timerId));
    }, 500);
    return () => clearInterval(iv);
  }, [timerEngine, ownerNamespace, timerId, session.deadlineAtMs]);

  const persistSession = useCallback(
    (next: FullWritingSessionRecord): { ok: boolean } => {
      const res = workspaceStore.saveFullWritingSession({
        ownerNamespace,
        expectedBaseRevision: next.revision,
        session: {
          ownerNamespace,
          sessionId: next.sessionId,
          module: next.module,
          currentTask: next.currentTask,
          practiceMode: next.practiceMode,
          task1PromptId: next.task1PromptId,
          task1PromptSnapshot: next.task1PromptSnapshot,
          task1Essay: next.task1Essay,
          task1StimulusSource: next.task1StimulusSource,
          task1VisualAssetId: next.task1VisualAssetId,
          task2PromptId: next.task2PromptId,
          task2PromptSnapshot: next.task2PromptSnapshot,
          task2Essay: next.task2Essay,
          deadlineAtMs: next.deadlineAtMs,
          elapsedSeconds: timerSnap.elapsedSeconds,
          activePipelineId: next.activePipelineId,
        },
      });
      if (res.ok) {
        setSession(res.record);
        setSaveStatus('saved_locally');
        return { ok: true };
      }
      setSaveStatus('save_failed');
      return { ok: false };
    },
    [workspaceStore, ownerNamespace, timerSnap.elapsedSeconds],
  );

  useEffect(() => {
    dirtyRegistry.upsert({
      workspaceId: 'writing_full_exam_room',
      ownerNamespace,
      titleVi: 'Phòng luyện Full Writing 60 phút',
      persistenceStatus: saveStatus,
      hasActiveRecording: false,
      hasPendingUpload: false,
      flushSave: async () => persistSession(session),
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename('full-writing-60m'),
        content: `Task 1:\n${session.task1Essay}\n\n---\n\nTask 2:\n${session.task2Essay}`,
      }),
    });
    return () => dirtyRegistry.unregister('writing_full_exam_room');
  }, [dirtyRegistry, ownerNamespace, saveStatus, persistSession, session]);

  const t1Catalog =
    findWritingCatalogById(session.task1PromptId) ?? defaultAcadT1;
  const t2Catalog =
    findWritingCatalogById(session.task2PromptId) ?? defaultAcadT2;

  const activeCatalog = session.currentTask === 'task1' ? t1Catalog : t2Catalog;
  const activeEssay =
    session.currentTask === 'task1' ? session.task1Essay : session.task2Essay;
  const t1Words = countWritingWords(session.task1Essay);
  const t2Words = countWritingWords(session.task2Essay);

  const handleStartClock = () => {
    const started = timerEngine.start(ownerNamespace, timerId);
    setTimerSnap(started);
    const updated: FullWritingSessionRecord = {
      ...session,
      deadlineAtMs: started.deadlineAtMs,
    };
    persistSession(updated);
  };

  const handleSubmitFullWriting = async () => {
    setRejectBanner(null);

    const existingPipeline = session.activePipelineId
      ? workspaceStore
          .listPipelines(ownerNamespace)
          .find((p) => p.pipelineId === session.activePipelineId) ?? null
      : null;

    const approvedStimulusId = session.task1PromptSnapshot === t1Catalog.prompt
      ? t1Catalog.approvedStimulusId : undefined;
    setSubmitting(true);
    try {
      const t1Input =
        session.task1Essay.trim().length === 0
          ? null
          : session.module === 'academic'
            ? ({
                kind: 'academic_task1',
                mode: session.practiceMode,
                answer: session.task1Essay,
                prompt: session.task1PromptSnapshot,
                promptId: t1Catalog.id,
                promptVersion: t1Catalog.version,
                promptTitle: t1Catalog.title,
                stimulusSource: approvedStimulusId ? 'approved_dataset' : 'none',
                approvedStimulusId: approvedStimulusId ?? null,
                sessionId: session.sessionId,
                consent: { cloud_text: consentText, cloud_image: false },
                useExtendedProfile: true,
              } as const)
            : ({
                kind: 'gt_task1',
                mode: session.practiceMode,
                answer: session.task1Essay,
                prompt: session.task1PromptSnapshot,
                promptId: t1Catalog.id,
                promptVersion: t1Catalog.version,
                promptTitle: t1Catalog.title,
                gtLetterContext: t1Catalog.gtLetterContext ?? null,
                sessionId: session.sessionId,
                consent: { cloud_text: consentText, cloud_image: false },
                useExtendedProfile: true,
              } as const);

      const t2Input =
        session.task2Essay.trim().length === 0
          ? null
          : ({
              kind: 'task2',
              module: session.module,
              mode: session.practiceMode,
              answer: session.task2Essay,
              prompt: session.task2PromptSnapshot,
              promptId: t2Catalog.id,
              promptVersion: t2Catalog.version,
              promptTitle: t2Catalog.title,
              sessionId: session.sessionId,
              consent: { cloud_text: consentText, cloud_image: false },
              useExtendedProfile: true,
            } as const);

      const outcome = await orchestrator.submitFullWritingSession({
        ownerNamespace,
        lockKey: `full_writing_${session.sessionId}`,
        sessionId: session.sessionId,
        module: session.module,
        mode: session.practiceMode,
        titleSnapshot: `Full Writing 60 phút (${session.module === 'academic' ? 'Academic' : 'General Training'})`,
        task1Input: t1Input,
        task2Input: t2Input,
        existingPipeline,
        onProgress: refreshPipelines,
      });

      refreshPipelines();

      if (!outcome.ok) {
        setRejectBanner({
          title: outcome.userTitleVi,
          detail: `${outcome.userMessageVi} ${outcome.recoveryHintVi}`,
          assessmentIds: outcome.partialAssessments?.map((assessment) => assessment.assessment_id),
          storageBlocked: outcome.storageBlocked,
        });
        return;
      }

      if (outcome.composite) {
        router.push(
          `/writing/result?composite_id=${encodeURIComponent(outcome.composite.composite_id)}&task1_id=${encodeURIComponent(outcome.composite.task1_assessment_id)}&task2_id=${encodeURIComponent(outcome.composite.task2_assessment_id)}`,
        );
      } else if (outcome.assessments.length === 2) {
        setRejectBanner({
          title: 'Đã có kết quả riêng cho cả hai bài',
          detail: 'Chưa đủ căn cứ để hiển thị điểm gộp.',
          assessmentIds: outcome.assessments.map((assessment) => assessment.assessment_id),
        });
      } else if (outcome.assessments[0]) {
        pushToast(
          'Chỉ nộp 1 phần có nội dung nên hệ thống chỉ chấm phần đó, không bịa điểm gộp 1:2.',
          'warning',
        );
        router.push(
          `/writing/result?assessment_id=${encodeURIComponent(outcome.assessments[0].assessment_id)}`,
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <WorkbenchShell studio="writing" calmExam>
      <div className="stack-md">
        <div className="card flex-between" style={{ padding: '14px 18px' }}>
          <div className="stack-xs">
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-writing">
                Mô phỏng 60 phút · Gộp điểm tỷ trọng 1:2
              </span>
              <span className="badge badge-warning">
                Bài luyện bấm giờ (Chế độ Thi thử hiệu chuẩn máy chủ đang đóng)
              </span>
            </div>
            <h1 style={{ fontSize: '1.25rem' }}>
              Phòng Luyện Full Writing (Task 1 &amp; Task 2)
            </h1>
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              flexWrap: 'wrap',
            }}
          >
            <span
              className="mono"
              style={{
                fontSize: '1.5rem',
                fontWeight: 800,
                color: timerSnap.expired
                  ? 'var(--status-danger-ink)'
                  : 'var(--writing-ink)',
              }}
              data-testid="full-writing-timer-label"
            >
              {session.deadlineAtMs ? timerSnap.label : '60:00'}
            </span>
            {!session.deadlineAtMs ? (
              <button
                type="button"
                className="btn btn-writing btn-sm"
                onClick={handleStartClock}
                data-testid="start-full-writing-clock"
              >
                Bắt đầu đếm 60 phút
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                workspaceStore.resetActiveFullWritingSession(ownerNamespace);
                timerEngine.reset(ownerNamespace, timerId, 3600);
                const fresh: FullWritingSessionRecord = {
                  ...session,
                  sessionId: createStrongUuid(),
                  task1Essay: '',
                  task2Essay: '',
                  deadlineAtMs: null,
                  activePipelineId: null,
                  revision: 0,
                };
                setSession(fresh);
                setRejectBanner(null);
                setSaveStatus('idle');
              }}
            >
              Tạo đề thi mới
            </button>
          </div>
        </div>

        {/* Empty / Partial / Error Rejection Banner (Matches V2.1 02-empty-full-writing-rejected-1440x900.png) */}
        {rejectBanner ? (
          <div
            className="banner banner-danger"
            role="alert"
            data-testid="full-writing-rejected-banner"
          >
            <div className="stack-xs">
              <strong>{rejectBanner.title}</strong>
              <span>{rejectBanner.detail}</span>
              {rejectBanner.storageBlocked ? (
                <WritingSaveRecoveryActions fileName="backup-full-writing"
                  draft={'Task 1\n' + session.task1Essay + '\n\nTask 2\n' + session.task2Essay} busy={submitting}
                  retry={handleSubmitFullWriting} dismiss={() => setRejectBanner(null)} />
              ) : null}
              {rejectBanner.assessmentIds?.map((id, index) => (
                <GuardedLink key={id} className="btn btn-secondary btn-sm"
                  href={'/writing/result?assessment_id=' + encodeURIComponent(id)}>
                  Xem kết quả Task {index + 1}
                </GuardedLink>
              ))}
            </div>
          </div>
        ) : null}

        <div className="flex-between">
          <div
            className="segmented-tabs"
            role="group"
            aria-label="Chuyển giữa Task 1 và Task 2"
          >
            <button
              type="button"
              className={`seg-tab${session.currentTask === 'task1' ? ' is-active' : ''}`}
              aria-pressed={session.currentTask === 'task1'}
              onClick={() => {
                const next = { ...session, currentTask: 'task1' as const };
                persistSession(next);
              }}
              data-testid="full-writing-tab-task1"
            >
              Task 1 ({t1Words} / 150 từ)
            </button>
            <button
              type="button"
              className={`seg-tab${session.currentTask === 'task2' ? ' is-active' : ''}`}
              aria-pressed={session.currentTask === 'task2'}
              onClick={() => {
                const next = { ...session, currentTask: 'task2' as const };
                persistSession(next);
              }}
              data-testid="full-writing-tab-task2"
            >
              Task 2 ({t2Words} / 250 từ · Trọng số ×2)
            </button>
          </div>

          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <label
              htmlFor="fw-module-select"
              className="field-hint"
              style={{ fontWeight: 700 }}
            >
              Hệ thi:
            </label>
            <select
              id="fw-module-select"
              className="select"
              style={{ minHeight: 36, padding: '4px 10px', width: 'auto' }}
              value={session.module}
              disabled={t1Words > 0 || t2Words > 0}
              onChange={(e) => {
                const mod: WritingModule =
                  e.target.value === 'general_training'
                    ? 'general_training'
                    : 'academic';
                const next: FullWritingSessionRecord = {
                  ...session,
                  module: mod,
                  task1PromptId:
                    mod === 'academic' ? defaultAcadT1.id : defaultGtT1.id,
                  task1PromptSnapshot:
                    mod === 'academic'
                      ? defaultAcadT1.prompt
                      : defaultGtT1.prompt,
                  task2PromptId:
                    mod === 'academic' ? defaultAcadT2.id : defaultGtT2.id,
                  task2PromptSnapshot:
                    mod === 'academic'
                      ? defaultAcadT2.prompt
                      : defaultGtT2.prompt,
                };
                persistSession(next);
              }}
            >
              <option value="academic">Academic</option>
              <option value="general_training">General Training</option>
            </select>
          </div>
        </div>

        <div
          className="writing-split-resizable"
          style={{ '--split-left': '44%' } as React.CSSProperties}
        >
          <aside className="prompt-pane stack-md">
            <span
              className="badge badge-writing"
              style={{ width: 'fit-content' }}
            >
              {activeCatalog.categoryLabel} · {activeCatalog.title}
            </span>
            <p style={{ fontWeight: 650, lineHeight: 1.68 }}>
              {activeCatalog.prompt}
            </p>
            {activeCatalog.chartData ? (
              <div className="chart-evidence-box">
                <CatalogTask1VisualStimulus
                  chartData={activeCatalog.chartData}
                />
              </div>
            ) : null}
            {activeCatalog.gtLetterContext ? (
              <div className="card card-paper stack-xs">
                <strong>Yêu cầu thư:</strong>
                <p className="field-hint">
                  {activeCatalog.gtLetterContext.required_bullets.join(' · ')}
                </p>
              </div>
            ) : null}
          </aside>

          <div className="split-resizer" aria-hidden="true">
            <div className="split-resizer-grip" />
          </div>

          <section className="editor-pane">
            <div className="editor-toolbar">
              <strong>
                Bài làm {session.currentTask === 'task1' ? 'Task 1' : 'Task 2'}
              </strong>
              <span
                className="field-hint"
                data-testid="full-writing-save-status"
              >
                {saveStatus === 'recovered'
                  ? '✓ Đã khôi phục phiên thi trước đó (cả 2 Task)'
                  : saveStatus === 'saved_locally'
                    ? '✓ Đã lưu cả hai phần trên thiết bị'
                    : 'Tự động lưu phiên'}
              </span>
            </div>
            <label htmlFor="full-writing-textarea" className="sr-only">
              Bài viết {session.currentTask}
            </label>
            <textarea
              id="full-writing-textarea"
              className="essay-textarea"
              value={activeEssay}
              disabled={timerSnap.expired}
              onChange={(e) => {
                const nextText = reconcileTextareaEditPreservingCrlf(
                  activeEssay,
                  e.target.value,
                );
                const nextSession: FullWritingSessionRecord =
                  session.currentTask === 'task1'
                    ? { ...session, task1Essay: nextText }
                    : { ...session, task2Essay: nextText };
                setSession(nextSession);
                persistSession(nextSession);
              }}
              placeholder={`Nhập bài làm ${session.currentTask.toUpperCase()} tại đây...`}
              data-testid="full-writing-textarea"
            />
          </section>
        </div>

        <div className="consent-box">
          <div className="flex-between">
            <label className="consent-check">
              <input
                type="checkbox"
                checked={consentText}
                onChange={(e) => setConsentText(e.target.checked)}
                data-testid="full-writing-consent-checkbox"
              />
              <span>
                Cho phép AI xử lý văn bản Task 1 và Task 2 ở lượt nộp này
              </span>
            </label>

            <button
              type="button"
              className="btn btn-writing btn-lg"
              disabled={submitting}
              onClick={() => void handleSubmitFullWriting()}
              data-testid="full-writing-submit-button"
            >
              <LumiIcon name="sparkles" size="sm" />
              <span>
                {submitting
                  ? 'Đang chấm độc lập 2 bài & gộp điểm 1:2...'
                  : `Nộp bài Full Writing (${t1Words + t2Words} từ)`}
              </span>
            </button>
          </div>
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   6. Writing Result, History & Progress (/writing/result, /writing/history, /writing/progress)
   Reproduces V2.1 01-writing-incomplete-ta-null-1440x900.png + Code-Point Highlighting + Disputes
   ========================================================================== */

export function WritingResultView() {
  const searchParams = useSearchParams();
  const assessmentId = searchParams.get('assessment_id');
  const compositeId = searchParams.get('composite_id');
  const task1ParamId = searchParams.get('task1_id');
  const task2ParamId = searchParams.get('task2_id');

  const { adapter, ownerNamespace, workspaceStore, pushToast } = useLumiBand();

  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [composite, setComposite] =
    useState<WritingCompositeV2Response | null>(null);
  const [assessments, setAssessments] = useState<
    ReadonlyArray<CustomPracticeAssessmentV2Response>
  >([]);
  const [snapshots, setSnapshots] = useState<
    Record<string, CustomPracticeSubmissionSnapshotV2Response>
  >({});
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [focusedEvidenceId, setFocusedEvidenceId] = useState<string | null>(
    null,
  );

  const [disputeOpen, setDisputeOpen] = useState(false);
  const [disputeCrit, setDisputeCrit] = useState<CriterionCode>('TR');
  const [disputeKind, setDisputeKind] =
    useState<DisputeReferenceKind>('observable_error');
  const [disputeReason, setDisputeReason] = useState('');
  const [disputeDesc, setDisputeDesc] = useState('');
  const [disputeStatusMsg, setDisputeStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setErrorMsg(null);

      if (compositeId) {
        const compRes = await adapter.getWritingComposite(compositeId);
        if (!compRes.ok) {
          if (!cancelled) {
            setErrorMsg(compRes.error.userMessageVi);
            setLoading(false);
          }
          return;
        }
        const t1Id = task1ParamId ?? compRes.data.task1_assessment_id;
        const t2Id = task2ParamId ?? compRes.data.task2_assessment_id;
        const [a1, a2] = await Promise.all([
          adapter.getAssessment(t1Id),
          adapter.getAssessment(t2Id),
        ]);
        if (cancelled) return;
        const list: CustomPracticeAssessmentV2Response[] = [];
        if (a1.ok) list.push(a1.data as CustomPracticeAssessmentV2Response);
        if (a2.ok) list.push(a2.data as CustomPracticeAssessmentV2Response);

        const snaps: Record<
          string,
          CustomPracticeSubmissionSnapshotV2Response
        > = {};
        for (const a of list) {
          const sRes = await adapter.getSubmissionSnapshot(a.submission_id);
          if (sRes.ok) snaps[a.submission_id] = sRes.data;
        }
        if (!cancelled) {
          setComposite(compRes.data);
          setAssessments(list);
          setSnapshots(snaps);
          setLoading(false);
        }
        return;
      }

      if (!assessmentId) {
        // Attempt loading most recent writing assessment of this owner
        const hist = await adapter.listAssessments({
          skill: 'writing',
          limit: 1,
        });
        if (cancelled) return;
        if (!hist.ok || hist.data.items.length === 0) {
          setErrorMsg(
            'Chưa có mã kết quả bài viết nào được chọn hoặc tài khoản chưa nộp bài.',
          );
          setLoading(false);
          return;
        }
        const latestId = hist.data.items[0].assessment_id;
        const assRes = await adapter.getAssessment(latestId);
        if (!assRes.ok) {
          setErrorMsg(assRes.error.userMessageVi);
          setLoading(false);
          return;
        }
        const sRes = await adapter.getSubmissionSnapshot(
          assRes.data.submission_id,
        );
        const snaps: Record<
          string,
          CustomPracticeSubmissionSnapshotV2Response
        > = {};
        if (sRes.ok) snaps[assRes.data.submission_id] = sRes.data;
        setAssessments([assRes.data as CustomPracticeAssessmentV2Response]);
        setSnapshots(snaps);
        setLoading(false);
        return;
      }

      const assRes = await adapter.getAssessment(assessmentId);
      if (cancelled) return;
      if (!assRes.ok) {
        setErrorMsg(assRes.error.userMessageVi);
        setLoading(false);
        return;
      }
      const sRes = await adapter.getSubmissionSnapshot(
        assRes.data.submission_id,
      );
      const snaps: Record<string, CustomPracticeSubmissionSnapshotV2Response> =
        {};
      if (sRes.ok) snaps[assRes.data.submission_id] = sRes.data;
      setAssessments([assRes.data as CustomPracticeAssessmentV2Response]);
      setSnapshots(snaps);
      setLoading(false);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter, assessmentId, compositeId, task1ParamId, task2ParamId]);

  if (loading) {
    return (
      <WorkbenchShell studio="writing">
        <div className="card mimi-companion" role="status">
          <MimiMascot pose="processing" />
          <div className="mimi-companion-body">
            <strong>Đang tải báo cáo kết quả Writing...</strong>
          </div>
        </div>
      </WorkbenchShell>
    );
  }

  if (errorMsg || assessments.length === 0) {
    return (
      <WorkbenchShell studio="writing">
        <div className="card stack-md">
          <div className="mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <h1>Chưa tìm thấy báo cáo chấm bài</h1>
              <p style={{ color: 'var(--ink-secondary)' }}>
                {errorMsg ?? 'Không có dữ liệu kết quả cho mã yêu cầu này.'}
              </p>
            </div>
          </div>
          <div>
            <GuardedLink href="/writing/editor" className="btn btn-writing">
              Mở Bàn viết luận
            </GuardedLink>
          </div>
        </div>
      </WorkbenchShell>
    );
  }

  const activeAss = assessments[Math.min(selectedIdx, assessments.length - 1)];
  const activeSnap = snapshots[activeAss.submission_id];
  const originalAnswer = activeSnap?.answer ?? '';

  const textEvidenceSpans = activeAss.evidence.filter(
    (e): e is TextEvidenceV2 => e.kind === 'text',
  );
  const segmented = segmentSubmissionWithEvidence(
    originalAnswer,
    textEvidenceSpans,
    focusedEvidenceId,
  );

  const handleSubmitDispute = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!disputeReason.trim() || !disputeDesc.trim()) return;
    const res = await adapter.createDispute({
      assessmentId: activeAss.assessment_id,
      idempotencyKey: createStrongUuid(),
      payload: {
        criterion: disputeCrit,
        reference_kind: disputeKind,
        reason: disputeReason.trim(),
        description: disputeDesc.trim(),
      },
    });
    if (!res.ok) {
      setDisputeStatusMsg(res.error.userMessageVi);
      return;
    }
    setDisputeStatusMsg(
      'Đã ghi nhận phản hồi kết quả (hệ thống lưu phiếu đối soát kỹ thuật, chưa hứa hẹn giám khảo người chấm lại trực tiếp).',
    );
    pushToast('Đã gửi phản hồi nhận xét thành công.', 'success');
  };

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-lg view-enter">
        {/* Composite Header if Full Writing 1:2 */}
        {composite ? (
          <section
            className="card card-cool flex-between"
            data-testid="writing-composite-banner"
          >
            <div className="stack-xs">
              <span className="badge badge-writing" style={{ width: 'fit-content' }}>
                Điểm gộp kỹ năng Writing tỷ trọng 1:2 (Không phải điểm Overall 4
                kỹ năng)
              </span>
              <h1>
                Kết Quả Full Writing · Task 1 (
                {composite.task1_band.toFixed(1)}) + Task 2 ×2 (
                {composite.task2_band.toFixed(1)})
              </h1>
              <p style={{ color: 'var(--ink-secondary)', fontSize: '0.9rem' }}>
                Tính đồng bộ theo quy tắc làm tròn chính thức trên máy chủ khi
                cả hai phần thi đã có đủ điểm thành phần.
              </p>
            </div>
            <div
              className="band-pill-xl"
              style={{ background: 'var(--writing-accent)' }}
            >
              <span className="band-num">
                {composite.writing_band_estimate.toFixed(1)}
              </span>
              <span className="band-lbl">Ước lượng Writing</span>
            </div>
          </section>
        ) : null}

        {assessments.length > 1 ? (
          <div className="segmented-tabs" role="group">
            {assessments.map((a, idx) => (
              <button
                key={a.assessment_id}
                type="button"
                className={`seg-tab${selectedIdx === idx ? ' is-active' : ''}`}
                aria-pressed={selectedIdx === idx}
                onClick={() => setSelectedIdx(idx)}
              >
                Xem chi tiết {a.task.toUpperCase()}
              </button>
            ))}
          </div>
        ) : null}

        {/* Primary Assessment Summary Card */}
        <section
          className="card flex-between"
          data-testid="writing-result-summary-card"
        >
          <div className="stack-sm" style={{ flex: 1, minWidth: 260 }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-writing">
                {activeAss.task.toUpperCase()} ·{' '}
                {activeAss.module === 'general_training'
                  ? 'General Training'
                  : 'Academic'}
              </span>
              <span
                className={`badge ${activeAss.quality === 'incomplete' ? 'badge-warning' : 'badge-brand'}`}
              >
                {activeAss.quality === 'incomplete'
                  ? 'Báo cáo một phần (Thiếu căn cứ một số tiêu chí)'
                  : 'Ước lượng luyện tập tạm thời'}
              </span>
            </div>

            <h1>
              {activeAss.prompt_snapshot?.title ??
                activeSnap?.prompt.slice(0, 84) ??
                'Báo cáo phân tích bài viết'}
            </h1>
            <p className="field-hint">
              Đây là ước lượng phục vụ luyện tập cho riêng bài nộp này, không
              phải điểm thi IELTS chính thức.
            </p>
          </div>

          <div
            className={`band-pill-xl${activeAss.overall_estimate === null ? ' band-pill-null' : ''}`}
            style={
              activeAss.overall_estimate !== null
                ? { background: 'var(--writing-accent)' }
                : undefined
            }
            data-testid="writing-overall-band-pill"
          >
            <span className="band-num">
              {activeAss.overall_estimate !== null
                ? activeAss.overall_estimate.toFixed(1)
                : 'Chưa chấm'}
            </span>
            <span className="band-lbl">
              {activeAss.overall_estimate !== null
                ? 'Band ước lượng'
                : 'Giữ trung thực'}
            </span>
          </div>
        </section>

        {/* Honest Limitations / Visual Grounding Notices (Zero Raw Internal Enums!) */}
        {activeAss.limitations.length > 0 ? (
          <div className="banner banner-warning" data-testid="writing-limitations-banner">
            <div className="stack-xs">
              <strong>Lưu ý minh bạch về phạm vi chấm của bài nộp này:</strong>
              {activeAss.limitations.map((lim) => (
                <div key={lim.code}>• {localizeLimitationVi(lim)}</div>
              ))}
            </div>
          </div>
        ) : null}

        {/* 4 Criterion Cards */}
        <div className="grid-2">
          {activeAss.criteria.map((crit) => (
            <div
              key={crit.code}
              className="card stack-sm"
              data-testid={`criterion-card-${crit.code}`}
            >
              <div className="flex-between">
                <strong>Tiêu chí {crit.code}</strong>
                <span
                  className={`badge mono ${crit.band === null ? 'badge-warning' : 'badge-writing'}`}
                >
                  {crit.band !== null
                    ? `Band ${crit.band.toFixed(1)}`
                    : 'Chưa chấm'}
                </span>
              </div>
              <p style={{ fontSize: '0.92rem', color: 'var(--ink-secondary)' }}>
                {crit.rationale_vi ?? crit.rationale}
              </p>
            </div>
          ))}
        </div>

        {/* Immutable Original Essay with Lossless Unicode Code-Point Evidence Highlights */}
        <div className="grid-2" style={{ alignItems: 'start' }}>
          <section className="card stack-md">
            <div className="flex-between">
              <h3>Bài nộp gốc bất biến ({countWritingWords(originalAnswer)} từ)</h3>
              <span className="badge badge-neutral">
                {segmented.codePointLength} điểm mã Unicode
              </span>
            </div>

            <div
              className="annotated-reader"
              data-testid="immutable-annotated-essay"
            >
              {segmented.segments.length === 0
                ? originalAnswer
                : segmented.segments.map((seg) =>
                    seg.evidenceIds.length > 0 ? (
                      <button
                        key={`${seg.startCp}-${seg.endCp}`}
                        type="button"
                        className={`hl-segment${seg.isFocused ? ' is-selected' : ''}`}
                        data-crit={seg.criteria[0]}
                        onClick={() =>
                          setFocusedEvidenceId(seg.evidenceIds[0])
                        }
                      >
                        {seg.text}
                      </button>
                    ) : (
                      <React.Fragment key={`${seg.startCp}-${seg.endCp}`}>
                        {seg.text}
                      </React.Fragment>
                    ),
                  )}
            </div>
          </section>

          <section className="card stack-md">
            <h3>Trích dẫn bằng chứng &amp; Hành động học tiếp</h3>
            {textEvidenceSpans.length === 0 ? (
              <p className="field-hint">
                Báo cáo này chỉ có nhận xét tổng hợp theo tiêu chí, không có
                đoạn trích neo vị trí.
              </p>
            ) : (
              textEvidenceSpans.map((ev) => (
                <div
                  key={ev.id}
                  className="card card-paper stack-xs"
                  style={{
                    borderColor:
                      focusedEvidenceId === ev.id
                        ? 'var(--writing-accent)'
                        : undefined,
                  }}
                >
                  <div className="flex-between">
                    <span className="badge badge-writing">{ev.criterion}</span>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => {
                        const cur = workspaceStore.loadMistakeNotes(
                          ownerNamespace,
                          false,
                        );
                        workspaceStore.saveMistakeNotes(ownerNamespace, [
                          {
                            id: createStrongUuid(),
                            skill: 'writing',
                            criterion: ev.criterion,
                            sourceTitle:
                              activeAss.prompt_snapshot?.title ??
                              'Bài chấm Writing',
                            beforeQuote: ev.quote,
                            upgradedSuggestion:
                              ev.comment ??
                              'Viết lại câu mạch lạc và chính xác hơn',
                            note: ev.comment ?? '',
                            practiced: false,
                          },
                          ...cur,
                        ]);
                        pushToast(
                          'Đã lưu đoạn trích vào Sổ tay lỗi sai trên thiết bị này.',
                          'success',
                        );
                      }}
                    >
                      + Lưu vào Sổ tay
                    </button>
                  </div>
                  <p style={{ fontWeight: 650 }}>&ldquo;{ev.quote}&rdquo;</p>
                  {ev.comment ? (
                    <p className="field-hint">{ev.comment}</p>
                  ) : null}
                </div>
              ))
            )}

            <div
              style={{
                display: 'flex',
                gap: 10,
                flexWrap: 'wrap',
                paddingTop: 8,
                borderTop: '1px solid var(--border-subtle)',
              }}
            >
              <GuardedLink
                href={`/writing/editor?task=${activeAss.task}&module=${activeAss.module === 'general_training' ? 'general' : 'academic'}${activeSnap?.prompt_id ? `&prompt=${encodeURIComponent(activeSnap.prompt_id)}` : ''}&revision_of=${encodeURIComponent(activeAss.submission_id)}`}
                className="btn btn-writing btn-sm"
              >
                <LumiIcon name="pen" size="sm" />
                <span>Viết bản nâng cấp v2 (Giữ nguyên bài gốc)</span>
              </GuardedLink>

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setDisputeOpen(true)}
                data-testid="open-dispute-dialog-button"
              >
                Báo lỗi / Phản hồi nhận xét
              </button>
            </div>
          </section>
        </div>
      </div>

      <AtelierDialog
        open={disputeOpen}
        title="Gửi phản hồi kỹ thuật về nhận xét bài chấm"
        onClose={() => setDisputeOpen(false)}
      >
        <form className="stack-md" onSubmit={(e) => void handleSubmitDispute(e)}>
          <p className="field-hint">
            Phiếu phản hồi giúp ghi nhận độ lệch điểm hoặc lỗi trích dẫn trên
            bài nộp này (hệ thống hiện chưa có quy trình giám khảo người chấm
            phúc khảo trực tiếp).
          </p>
          <div className="grid-2">
            <div className="field">
              <label className="field-label" htmlFor="disp-crit">
                Tiêu chí liên quan
              </label>
              <select
                id="disp-crit"
                className="select"
                value={disputeCrit}
                onChange={(e) =>
                  setDisputeCrit(e.target.value as CriterionCode)
                }
              >
                {activeAss.criteria.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.code}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label className="field-label" htmlFor="disp-kind">
                Phân loại phản hồi
              </label>
              <select
                id="disp-kind"
                className="select"
                value={disputeKind}
                onChange={(e) =>
                  setDisputeKind(e.target.value as DisputeReferenceKind)
                }
              >
                <option value="observable_error">
                  Nhận xét trích dẫn chưa khớp bài viết
                </option>
                <option value="human_same_submission">
                  Có điểm chấm đối chiếu của giáo viên trên cùng bài
                </option>
                <option value="self_report">Cảm nhận cá nhân về mức điểm</option>
              </select>
            </div>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="disp-reason">
              Tóm tắt ngắn gọn
            </label>
            <input
              id="disp-reason"
              className="input"
              type="text"
              value={disputeReason}
              onChange={(e) => setDisputeReason(e.target.value)}
              required
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="disp-desc">
              Mô tả chi tiết
            </label>
            <textarea
              id="disp-desc"
              className="textarea"
              rows={3}
              value={disputeDesc}
              onChange={(e) => setDisputeDesc(e.target.value)}
              required
            />
          </div>
          {disputeStatusMsg ? (
            <div className="banner banner-info">
              <div>{disputeStatusMsg}</div>
            </div>
          ) : null}
          <button type="submit" className="btn btn-primary">
            Gửi phiếu phản hồi
          </button>
        </form>
      </AtelierDialog>
    </WorkbenchShell>
  );
}

export function WritingHistoryView() {
  const { adapter } = useLumiBand();

  const [items, setItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);
  const [loading, setLoading] = useState(true);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    const res = await adapter.listAssessments({ skill: 'writing', limit: 40 });
    if (res.ok) {
      setItems(res.data.items);
    }
    setLoading(false);
  }, [adapter]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <h1>Nhật Ký Bài Viết Đã Chấm</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Chỉ hiển thị các bài nộp thuộc riêng tài khoản hiện tại, kèm nguyên
              vẹn trạng thái điểm một phần hoặc tạm hoãn.
            </p>
          </div>
          <GuardedLink
            href="/writing/editor"
            className="btn btn-writing btn-sm"
          >
            + Viết bài mới
          </GuardedLink>
        </div>

        <PendingSubmissionList skill="writing" onRefresh={loadHistory} />

        {loading ? (
          <div className="card">Đang tải nhật ký Writing...</div>
        ) : items.length === 0 ? (
          <div className="card mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>Tài khoản này chưa có bài nộp Writing nào</strong>
              <p className="field-hint">
                LumiBand không chèn danh sách lịch sử giả định vào tài khoản
                người học.
              </p>
            </div>
            <GuardedLink href="/writing/editor" className="btn btn-writing btn-sm">
              Viết bài đầu tiên
            </GuardedLink>
          </div>
        ) : (
          <div className="card table-wrap">
            <table className="data-table data-table-responsive">
              <thead>
                <tr>
                  <th scope="col">Đề bài</th>
                  <th scope="col">Dạng bài</th>
                  <th scope="col">Chất lượng</th>
                  <th scope="col">Band ước lượng</th>
                  <th scope="col">Chi tiết</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => (
                  <tr key={it.assessment_id}>
                    <td data-label="Đề bài">
                      <strong>
                        {it.prompt_title ?? `Bài viết ${it.task.toUpperCase()}`}
                      </strong>
                    </td>
                    <td data-label="Dạng bài">
                      <span className="badge badge-writing">
                        {it.task.toUpperCase()}
                      </span>
                    </td>
                    <td data-label="Chất lượng">
                      {it.quality === 'incomplete'
                        ? 'Chấm một phần'
                        : 'Tạm thời'}
                    </td>
                    <td data-label="Band" className="mono">
                      {it.overall_estimate !== null
                        ? it.overall_estimate.toFixed(1)
                        : 'Chưa chấm'}
                    </td>
                    <td data-label="Chi tiết">
                      <GuardedLink
                        href={`/writing/result?assessment_id=${encodeURIComponent(it.assessment_id)}`}
                        className="btn btn-secondary btn-sm"
                      >
                        Xem báo cáo
                      </GuardedLink>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}

export function WritingProgressView() {
  const { adapter, authState } = useLumiBand();
  const [items, setItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const res = await adapter.listAssessments({
        skill: 'writing',
        limit: 50,
      });
      if (!cancelled && res.ok) setItems(res.data.items);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  const isDemo =
    authState === 'demo_sandbox' || adapter.adapterKind === 'fixture';
  // §12.3: Never aggregate demo/fixture attempts into genuine real learner analytics!
  const eligibleRealScored = eligibleProgress(items, 'writing', !isDemo);

  return (
    <WorkbenchShell studio="writing">
      <div className="stack-lg view-enter">
        <div className="stack-xs">
          <h1>Tiến Độ 4 Tiêu Chí Writing</h1>
          <p style={{ color: 'var(--ink-secondary)' }}>
            Thống kê chỉ tổng hợp từ các bài nộp đã xác thực đầy đủ điểm (loại
            trừ hoàn toàn bài mẫu Demo và không quy đổi điểm Chưa chấm thành 0).
          </p>
        </div>

        {eligibleRealScored.length === 0 ? (
          <div className="card mimi-companion" data-testid="writing-progress-empty">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>
                {isDemo
                  ? 'Đang ở Chế độ Demo thử nghiệm - Không tính điểm thống kê thật'
                  : 'Chưa đủ dữ liệu bài chấm xác thực để vẽ xu hướng điểm'}
              </strong>
              <p className="field-hint">
                {isDemo
                  ? 'Các lượt nộp trong phiên Demo được giữ tách biệt để không làm sai lệch biểu đồ tiến độ thật của học viên.'
                  : 'Khi bạn hoàn thành các bài chấm Writing đầy đủ trên máy chủ thật, tiến độ từng phần thi sẽ xuất hiện tại đây.'}
              </p>
            </div>
            <GuardedLink href="/writing/editor" className="btn btn-writing btn-sm">
              Vào Bàn viết
            </GuardedLink>
          </div>
        ) : (
          <div className="grid-3">
            <div className="card stack-xs">
              <span className="field-hint">Số bài đủ điểm xác thực</span>
              <strong className="mono" style={{ fontSize: '2rem' }}>
                {eligibleRealScored.length}
              </strong>
            </div>
            <div className="card stack-xs">
              <span className="field-hint">Bài chấm gần nhất</span>
              <strong
                className="mono"
                style={{ fontSize: '2rem', color: 'var(--writing-ink)' }}
              >
                Band {eligibleRealScored[0].overall_estimate.toFixed(1)}
              </strong>
            </div>
            <div className="card stack-xs">
              <span className="field-hint">Mức điểm cao nhất</span>
              <strong className="mono" style={{ fontSize: '2rem' }}>
                Band{' '}
                {Math.max(
                  ...eligibleRealScored.map((x) => x.overall_estimate),
                ).toFixed(1)}
              </strong>
            </div>
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}
