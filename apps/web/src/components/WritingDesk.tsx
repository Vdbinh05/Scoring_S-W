'use client';

import React, {
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconCheck,
  IconClock,
  IconFileText,
  IconInfo,
  IconRefresh,
  IconUpload,
} from '@/components/StudioIcons';
import {
  AssessmentPollController,
  type BoundAssessmentContext,
} from '@/lib/assessment-poll-controller';
import {
  type AssessmentResponse,
  type ClassifiedApiError,
  type CreateSubmissionRequest,
  type JobStatusResponse,
  type PracticeMode,
  findFeatureCapability,
  isFeatureMockReady,
  isFeatureModeLiveReady,
  resolveSubmissionProviderId,
} from '@/lib/contracts';
import {
  type CurrentDeskSubmitState,
  DraftFileReadCoordinator,
  type DraftFileReadToken,
  type DraftSaveStatus,
  type DraftScope,
  GUEST_STORAGE_ACTOR_ID,
  ScopedDraftAutosaveScheduler,
  type SubmitOperationIdentity,
  computeStableElapsedSeconds,
  countWritingWords,
  formatMinutesSeconds,
  isSubmitOperationActive,
} from '@/lib/draft-idempotency';
import {
  localizeApiErrorMessage,
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
} from '@/lib/i18n';
import {
  findWritingBankPrompt,
  pickDefaultWritingPrompt,
  resolveWritingDestination,
  sanitizeWritingPracticeMode,
  type WritingDestinationError,
  type WritingModuleKind,
  type WritingTaskKind,
} from '@/lib/nav-utils';
import {
  reconcileTextareaEditPreservingCrlf,
  spliceRawPastePreservingCrlf,
} from '@/lib/unicode-evidence';

interface ChartInspectionResult {
  fileName: string;
  mimeType: string;
  width: number;
  height: number;
  readable: boolean;
  warningReason: string | null;
}

async function inspectUploadedChartImage(
  file: File,
  locale: 'vi' | 'en',
): Promise<ChartInspectionResult> {
  if (file.size === 0) {
    return {
      fileName: file.name,
      mimeType: file.type || 'unknown',
      width: 0,
      height: 0,
      readable: false,
      warningReason:
        locale === 'vi'
          ? 'Tệp ảnh biểu đồ trống (0 byte), thiếu bằng chứng hình ảnh cho Task 1.'
          : 'Uploaded chart file is empty (0 bytes); visual evidence is missing for Task 1.',
    };
  }

  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const w = img.naturalWidth;
      const h = img.naturalHeight;
      if (w < 32 || h < 32) {
        URL.revokeObjectURL(url);
        resolve({
          fileName: file.name,
          mimeType: file.type,
          width: w,
          height: h,
          readable: false,
          warningReason:
            locale === 'vi'
              ? `Kích thước ảnh quá nhỏ (${w}x${h}px) không đủ đọc số liệu biểu đồ.`
              : `Image resolution (${w}x${h}px) is too small to verify chart figures.`,
        });
        return;
      }

      try {
        const sampleSize = 48;
        const canvas = document.createElement('canvas');
        canvas.width = sampleSize;
        canvas.height = sampleSize;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          URL.revokeObjectURL(url);
          resolve({
            fileName: file.name,
            mimeType: file.type,
            width: w,
            height: h,
            readable: true,
            warningReason: null,
          });
          return;
        }
        ctx.drawImage(img, 0, 0, sampleSize, sampleSize);
        const { data } = ctx.getImageData(0, 0, sampleSize, sampleSize);
        let minLum = 255;
        let maxLum = 0;
        let visiblePixels = 0;
        for (let i = 0; i < data.length; i += 4) {
          const alpha = data[i + 3];
          if (alpha > 16) {
            visiblePixels += 1;
            const lum = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
            if (lum < minLum) minLum = lum;
            if (lum > maxLum) maxLum = lum;
          }
        }
        URL.revokeObjectURL(url);

        if (visiblePixels < 20 || maxLum - minLum < 12) {
          resolve({
            fileName: file.name,
            mimeType: file.type,
            width: w,
            height: h,
            readable: false,
            warningReason:
              locale === 'vi'
                ? 'Ảnh tải lên gần như trắng trơn hoặc đồng màu (không đọc được trục/số liệu biểu đồ). Task Achievement sẽ bị cảnh báo thiếu bằng chứng hình ảnh.'
                : 'Uploaded image appears blank or single-tone with unreadable axes/figures. Missing visual chart evidence warning applies.',
          });
          return;
        }

        resolve({
          fileName: file.name,
          mimeType: file.type,
          width: w,
          height: h,
          readable: true,
          warningReason: null,
        });
      } catch {
        URL.revokeObjectURL(url);
        resolve({
          fileName: file.name,
          mimeType: file.type,
          width: w,
          height: h,
          readable: true,
          warningReason: null,
        });
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve({
        fileName: file.name,
        mimeType: file.type || 'invalid',
        width: 0,
        height: 0,
        readable: false,
        warningReason:
          locale === 'vi'
            ? 'Không thể giải mã tệp ảnh tải lên; vui lòng dùng PNG, JPEG hoặc WebP rõ nét.'
            : 'Could not decode the uploaded image; please use a readable PNG, JPEG, or WebP chart.',
      });
    };
    img.src = url;
  });
}

function applyMissingChartLimitation(
  materialized: AssessmentResponse,
  missingVisualChartEvidence: boolean | undefined,
): AssessmentResponse {
  if (!missingVisualChartEvidence) {
    return materialized;
  }
  const hasMissingVisualLimitation = materialized.limitations.some(
    (l) => l.code === 'missing_visual_chart_evidence',
  );
  const extraLimitation = {
    code: 'missing_visual_chart_evidence',
    message:
      'Missing or unreadable Academic Task 1 chart image: Task Achievement (TA) cannot verify data accuracy against visual source figures.',
    message_vi:
      'Thiếu bằng chứng hình ảnh biểu đồ rõ nét cho Academic Task 1: nhận xét Task Achievement (TA) bị giới hạn do chưa đối chiếu được số liệu hình ảnh gốc.',
  };
  return {
    ...materialized,
    quality: 'incomplete',
    criteria: materialized.criteria.map((c) =>
      c.code === 'TA'
        ? {
            ...c,
            rationale: `${c.rationale} [Limitation: Missing readable chart image; visual figure accuracy unverified.]`,
            rationale_vi: `${
              c.rationale_vi ?? c.rationale
            } [Giới hạn: Thiếu ảnh biểu đồ rõ nét nên chưa đối chiếu được số liệu gốc.]`,
          }
        : c,
    ),
    limitations: hasMissingVisualLimitation
      ? materialized.limitations
      : [extraLimitation, ...materialized.limitations],
  };
}

interface ActiveAttemptState {
  readonly context: BoundAssessmentContext;
  readonly job: JobStatusResponse | null;
  readonly assessment: AssessmentResponse | null;
  readonly parkedHold: boolean;
}

interface InFlightSubmissionState {
  readonly gen: number;
  readonly scopeKey: string;
  readonly mode: PracticeMode;
  readonly promptText: string;
  readonly answerText: string;
  readonly cloudConsent: boolean;
  readonly locale: 'vi' | 'en';
}

type PendingRawFileOutcome =
  | {
      readonly status: 'loaded';
      readonly text: string;
      readonly startedAtRevision: number;
      readonly committedRevision: number;
    }
  | { readonly status: 'invalidated' }
  | { readonly status: 'failed' };

interface PendingRawFileLoadEntry {
  readonly token: DraftFileReadToken;
  readonly promise: Promise<PendingRawFileOutcome>;
}

type DestinationLifecycleState =
  | { readonly status: 'pending'; readonly error: null; readonly navSeq: number }
  | {
      readonly status: 'invalid';
      readonly error: WritingDestinationError;
      readonly navSeq: number;
    }
  | { readonly status: 'valid'; readonly error: null; readonly navSeq: number };

interface PendingUrlModeOverride {
  readonly hasOverride: boolean;
  readonly mode: PracticeMode | null;
}

function WritingDestinationSearchObserver({
  onUrlChange,
}: {
  onUrlChange: (pathname: string, rawSearch: string) => void;
}) {
  const pathname = usePathname() ?? '';
  const searchParams = useSearchParams();
  const routerSearch = searchParams.toString();

  useEffect(() => {
    onUrlChange(pathname, routerSearch ? `?${routerSearch}` : '');
  }, [onUrlChange, pathname, routerSearch]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const handlePopState = () => {
      onUrlChange(window.location.pathname, window.location.search);
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [onUrlChange]);

  return null;
}

export function WritingDesk({
  fixedTask,
  initialMode,
}: {
  fixedTask?: 'task2';
  initialMode?: PracticeMode;
}) {
  const {
    locale,
    adapterMode,
    apiClient,
    fixtureEngine,
    setFixtureScenario,
    session,
    sessionLoading,
    defaultCloudConsent,
    setDefaultCloudConsent,
    subscribeSessionReset,
    capabilities,
    capabilitiesError,
    draftStore,
    idempotency,
    announcePolite,
    announceAssertive,
  } = useLab();

  const copy = UI_COPY[locale];
  const wCopy = copy.writing;
  const baseId = useId();
  const router = useRouter();
  const expectedRoutePath = fixedTask === 'task2' ? '/writing/task2' : '/writing';

  const [destinationState, setDestinationState] =
    useState<DestinationLifecycleState>({
      status: 'pending',
      error: null,
      navSeq: 0,
    });
  const [moduleKind, setModuleKind] = useState<WritingModuleKind>('academic');
  const [taskKind, setTaskKind] = useState<WritingTaskKind>(
    fixedTask ?? 'task2',
  );
  const [mode, setMode] = useState<PracticeMode>(initialMode ?? 'daily');
  const [selectedPromptId, setSelectedPromptId] = useState<string | null>(null);

  const isDestinationPending = destinationState.status === 'pending';
  const isInvalidDestination = destinationState.status === 'invalid';

  const matchingPrompts = useMemo(
    () =>
      SYNTHETIC_QUESTION_BANK.filter(
        (p) =>
          p.skill === 'writing' &&
          (fixedTask
            ? p.task === fixedTask
            : isInvalidDestination
              ? true
              : p.task === taskKind && p.module === moduleKind),
      ),
    [fixedTask, isInvalidDestination, moduleKind, taskKind],
  );

  const selectDisplayValue = isInvalidDestination
    ? ''
    : (selectedPromptId ?? matchingPrompts[0]?.id ?? 'wt2-urban-transit-01');

  const activeBankItem = useMemo(
    () => (selectedPromptId ? (findWritingBankPrompt(selectedPromptId) ?? null) : null),
    [selectedPromptId],
  );

  const activeUserId = session?.user.user_id ?? GUEST_STORAGE_ACTOR_ID;
  const currentAuthEpoch = apiClient.getAuthEpoch();
  const activeActorKey = `${activeUserId}::${currentAuthEpoch}`;
  const [hydratedActorKey, setHydratedActorKey] = useState<string | null>(null);
  const isSessionHydrating =
    isDestinationPending ||
    sessionLoading ||
    hydratedActorKey !== activeActorKey;
  const isDeskEditingLocked = isSessionHydrating || isInvalidDestination;
  const showInvalidDestinationAlert =
    !isSessionHydrating &&
    isInvalidDestination &&
    destinationState.error !== null;

  const validDraftScope = useMemo<DraftScope | null>(
    () =>
      destinationState.status === 'valid' && selectedPromptId !== null
        ? {
            userId: activeUserId,
            skill: 'writing' as const,
            task: taskKind,
            promptId: selectedPromptId,
          }
        : null,
    [activeUserId, destinationState.status, selectedPromptId, taskKind],
  );
  const isDestinationValid =
    destinationState.status === 'valid' && validDraftScope !== null;

  const autosaveScheduler = useMemo(
    () => new ScopedDraftAutosaveScheduler({ store: draftStore }),
    [draftStore],
  );
  const fileReadCoordinator = useMemo(
    () => new DraftFileReadCoordinator(),
    [],
  );

  const [promptText, setPromptText] = useState<string>('');
  const [answerText, setAnswerText] = useState<string>('');
  const latestPromptRef = useRef<string>('');
  latestPromptRef.current = promptText;
  const latestAnswerRef = useRef<string>('');
  latestAnswerRef.current = answerText;
  const modeRef = useRef<PracticeMode>(mode);
  modeRef.current = mode;
  const moduleKindRef = useRef<WritingModuleKind>(moduleKind);
  moduleKindRef.current = moduleKind;
  const defaultCloudConsentRef = useRef<boolean>(defaultCloudConsent);
  defaultCloudConsentRef.current = defaultCloudConsent;
  const adapterModeRef = useRef(adapterMode);
  adapterModeRef.current = adapterMode;
  const fixtureEngineRef = useRef(fixtureEngine);
  fixtureEngineRef.current = fixtureEngine;
  const setFixtureScenarioRef = useRef(setFixtureScenario);
  setFixtureScenarioRef.current = setFixtureScenario;
  const pendingUrlModeOverrideRef = useRef<PendingUrlModeOverride>({
    hasOverride: false,
    mode: null,
  });
  const lastProcessedUrlKeyRef = useRef<string | null>(null);
  const pendingRawFileLoadRef = useRef<PendingRawFileLoadEntry | null>(null);
  const rawTxtInputRef = useRef<HTMLInputElement | null>(null);
  const [isRawFileInputFocused, setIsRawFileInputFocused] =
    useState<boolean>(false);
  const [isRawFileReading, setIsRawFileReading] = useState<boolean>(false);
  const [rawFileError, setRawFileError] = useState<string | null>(null);
  const [submittedAnswerSnapshot, setSubmittedAnswerSnapshot] =
    useState<string>('');
  const submittedAnswerSnapshotRef = useRef<string>('');
  submittedAnswerSnapshotRef.current = submittedAnswerSnapshot;
  const [draftStatus, setDraftStatus] = useState<DraftSaveStatus>('unsaved');
  const draftStatusRef = useRef<DraftSaveStatus>('unsaved');
  draftStatusRef.current = draftStatus;

  const [startedAtMs, setStartedAtMs] = useState<number>(() => Date.now());
  const startedAtMsRef = useRef<number>(startedAtMs);
  startedAtMsRef.current = startedAtMs;
  const [elapsedBeforePauseMs, setElapsedBeforePauseMs] = useState<number>(0);
  const elapsedBeforePauseMsRef = useRef<number>(elapsedBeforePauseMs);
  elapsedBeforePauseMsRef.current = elapsedBeforePauseMs;
  const [timerRunning, setTimerRunning] = useState<boolean>(true);
  const [nowTickMs, setNowTickMs] = useState<number>(() => Date.now());

  const [chartInfo, setChartInfo] = useState<ChartInspectionResult | null>(null);
  const chartInfoRef = useRef<ChartInspectionResult | null>(null);
  chartInfoRef.current = chartInfo;
  const chartInspectGenRef = useRef<number>(0);

  const [answerError, setAnswerError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<ClassifiedApiError | null>(null);
  const [inFlightSubmission, setInFlightSubmission] =
    useState<InFlightSubmissionState | null>(null);
  const [activeAttempt, setActiveAttempt] = useState<ActiveAttemptState | null>(
    null,
  );

  const isMountedRef = useRef<boolean>(true);
  const invalidatePendingFileRead = useCallback(() => {
    fileReadCoordinator.invalidate();
    pendingRawFileLoadRef.current = null;
    if (isMountedRef.current) {
      setIsRawFileReading(false);
    }
  }, [fileReadCoordinator]);

  const answerTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const hasCompletedInitialHydrationRef = useRef<boolean>(false);
  const lastHydratedScopeKeyRef = useRef<string>('');
  const pendingAuthExpiryErrorRef = useRef<ClassifiedApiError | null>(null);
  const cancelEpochRef = useRef<number>(0);
  const draftRevisionRef = useRef<number>(0);
  const submitGenerationRef = useRef<number>(0);
  const activeSubmitGenRef = useRef<number>(0);
  const sessionResetEpochRef = useRef<number>(0);
  const sessionLoadingRef = useRef<boolean>(sessionLoading);
  sessionLoadingRef.current = sessionLoading;
  const activeActorKeyRef = useRef<string>(activeActorKey);
  activeActorKeyRef.current = activeActorKey;
  const isSessionHydratingRef = useRef<boolean>(isSessionHydrating);
  isSessionHydratingRef.current = isSessionHydrating;
  const isDestinationValidRef = useRef<boolean>(isDestinationValid);
  isDestinationValidRef.current = isDestinationValid;
  const activeScopeRef = useRef<DraftScope | null>(validDraftScope);
  activeScopeRef.current = validDraftScope;
  const activeUserIdRef = useRef<string>(activeUserId);
  activeUserIdRef.current = activeUserId;
  const localeRef = useRef(locale);
  localeRef.current = locale;

  const matchesCurrentDeskContext = useCallback(
    (ctx: BoundAssessmentContext): boolean => {
      const cur = activeScopeRef.current;
      if (!cur || !isDestinationValidRef.current) {
        return false;
      }
      return (
        ctx.sessionUserId === activeUserIdRef.current &&
        ctx.task === cur.task &&
        ctx.promptId === cur.promptId
      );
    },
    [],
  );

  const pollControllerRef = useRef<AssessmentPollController | null>(null);
  if (!pollControllerRef.current) {
    pollControllerRef.current = new AssessmentPollController({
      minPollIntervalMs: adapterMode === 'fixture' ? 120 : 1200,
      getCurrentSessionUserId: () => activeUserIdRef.current,
      onJobUpdate: (ctx, job, meta) => {
        if (!matchesCurrentDeskContext(ctx)) return;
        setActiveAttempt((prev) => ({
          context: ctx,
          job,
          assessment:
            prev && prev.context.generation === ctx.generation
              ? prev.assessment
              : null,
          parkedHold: meta.parkedHold,
        }));
        if (job.state === 'deferred') {
          announceAssertive(UI_COPY[localeRef.current].job.deferred);
        }
      },
      onResultReady: (ctx, rawAssessment) => {
        const materialized = applyMissingChartLimitation(
          rawAssessment,
          ctx.missingVisualChartEvidence,
        );
        // Append history strictly to the bound sessionUserId (never guest, never mismatched user)
        if (
          ctx.sessionUserId !== GUEST_STORAGE_ACTOR_ID &&
          ctx.sessionUserId === activeUserIdRef.current
        ) {
          const bankItem =
            SYNTHETIC_QUESTION_BANK.find((p) => p.id === ctx.promptId) ??
            SYNTHETIC_QUESTION_BANK[0];
          draftStore.appendUserHistory(ctx.sessionUserId, {
            assessmentId: materialized.assessment_id,
            submissionId: materialized.submission_id,
            jobId: ctx.jobId,
            skill: 'writing',
            task: ctx.task,
            mode: ctx.mode,
            protocol: materialized.versions.protocol ?? `writing-${ctx.mode}`,
            promptTitle:
              localeRef.current === 'vi'
                ? bankItem.titleVi
                : bankItem.titleEn,
            rawPrompt: ctx.rawPrompt,
            rawAnswer: ctx.rawAnswer,
            overallEstimate: materialized.overall_estimate,
            quality: materialized.quality,
            createdAtIso: new Date().toISOString(),
          });
        }
        if (!matchesCurrentDeskContext(ctx)) return;
        setActiveAttempt((prev) => ({
          context: ctx,
          job:
            prev && prev.context.generation === ctx.generation
              ? prev.job
              : {
                  job_id: ctx.jobId,
                  assessment_id: ctx.assessmentId,
                  state: 'succeeded',
                  reason_code: null,
                },
          assessment: materialized,
          parkedHold: false,
        }));
        announcePolite(UI_COPY[localeRef.current].job.succeeded);
      },
      onError: (ctx, error) => {
        if (!matchesCurrentDeskContext(ctx)) return;
        setSubmitError(error);
        draftStore.markUnsyncedOnRetryableFailure({
          userId: ctx.sessionUserId,
          skill: 'writing',
          task: ctx.task,
          promptId: ctx.promptId,
        });
        setDraftStatus('unsynced');
        announceAssertive(localizeApiErrorMessage(error, localeRef.current));
      },
      onAuthInvalidated: (ctx, error) => {
        if (!matchesCurrentDeskContext(ctx)) return;
        setActiveAttempt(null);
        setSubmitError(error);
        announceAssertive(localizeApiErrorMessage(error, localeRef.current));
      },
    });
  }

  // Cancel active polls, timers, file reads, chart inspections, and in-flight submit promises on logout/session reset and unmount
  useEffect(() => {
    isMountedRef.current = true;
    fileReadCoordinator.mount();
    const unsub = subscribeSessionReset((event) => {
      sessionResetEpochRef.current += 1;
      cancelEpochRef.current += 1;
      draftRevisionRef.current += 1;
      chartInspectGenRef.current += 1;
      invalidatePendingFileRead();
      if (rawTxtInputRef.current) {
        rawTxtInputRef.current.value = '';
      }
      lastHydratedScopeKeyRef.current = '';
      setHydratedActorKey(null);
      submitGenerationRef.current += 1;
      activeSubmitGenRef.current = 0;
      setInFlightSubmission(null);
      pollControllerRef.current?.cancelActive();
      autosaveScheduler.cancelAll();
      setActiveAttempt(null);
      setAnswerError(null);
      setRawFileError(null);
      setChartInfo(null);

      if (event.kind === 'unauthorized') {
        const curScope = activeScopeRef.current;
        if (
          isDestinationValidRef.current &&
          curScope &&
          curScope.userId !== GUEST_STORAGE_ACTOR_ID
        ) {
          draftStore.markUnsyncedOnRetryableFailure(curScope);
        }
        pendingAuthExpiryErrorRef.current = event.error;
        setSubmitError(event.error);
        announceAssertive(
          localizeApiErrorMessage(event.error, localeRef.current),
        );
      } else {
        pendingAuthExpiryErrorRef.current = null;
        setSubmitError(null);
      }
    });
    return () => {
      unsub();
      isMountedRef.current = false;
      fileReadCoordinator.unmount();
      pendingRawFileLoadRef.current = null;
      sessionResetEpochRef.current += 1;
      cancelEpochRef.current += 1;
      draftRevisionRef.current += 1;
      chartInspectGenRef.current += 1;
      pendingAuthExpiryErrorRef.current = null;
      submitGenerationRef.current += 1;
      activeSubmitGenRef.current = 0;
      pollControllerRef.current?.cancelActive();
      autosaveScheduler.cancelAll();
    };
  }, [
    announceAssertive,
    autosaveScheduler,
    draftStore,
    fileReadCoordinator,
    invalidatePendingFileRead,
    subscribeSessionReset,
  ]);

  const handleObservedUrlChange = useCallback(
    (observedPathname: string, rawSearch: string) => {
      const normPath =
        (observedPathname || expectedRoutePath).replace(/\/+$/, '') || '/';
      if (normPath !== expectedRoutePath) {
        return;
      }
      const normalizedSearch = rawSearch.startsWith('?')
        ? rawSearch.slice(1)
        : rawSearch;
      const urlKey = `${normPath}?${normalizedSearch}`;
      if (lastProcessedUrlKeyRef.current === urlKey) {
        return;
      }
      lastProcessedUrlKeyRef.current = urlKey;

      const qs = new URLSearchParams(normalizedSearch);
      const qScenario = qs.get('fixture_scenario');
      if (
        adapterModeRef.current === 'fixture' &&
        qScenario &&
        fixtureEngineRef.current?.getScenario() !== qScenario
      ) {
        setFixtureScenarioRef.current(
          qScenario as Parameters<typeof setFixtureScenario>[0],
        );
      }

      // Cancel in-flight polls, autosaves, file reads, and submit generations on every URL destination transition
      lastHydratedScopeKeyRef.current = '';
      cancelEpochRef.current += 1;
      draftRevisionRef.current += 1;
      chartInspectGenRef.current += 1;
      invalidatePendingFileRead();
      if (rawTxtInputRef.current) {
        rawTxtInputRef.current.value = '';
      }
      submitGenerationRef.current += 1;
      activeSubmitGenRef.current = 0;
      setInFlightSubmission(null);
      pollControllerRef.current?.cancelActive();
      autosaveScheduler.cancelAll();
      setActiveAttempt(null);
      setAnswerError(null);
      setRawFileError(null);
      setSubmitError(null);
      setChartInfo(null);
      setSubmittedAnswerSnapshot('');

      // Steps 1 -> 2 -> 3: Validate URL destination and establish task, module, and prompt BEFORE draft hydration
      const resolved = resolveWritingDestination({
        fixedTask,
        search: qs,
      });

      if (!resolved.ok) {
        pendingUrlModeOverrideRef.current = { hasOverride: false, mode: null };
        latestPromptRef.current = '';
        latestAnswerRef.current = '';
        setPromptText('');
        setAnswerText('');
        setDraftStatus('unsaved');
        setSelectedPromptId(null);
        setDestinationState((prev) => ({
          status: 'invalid',
          error: resolved,
          navSeq: prev.navSeq + 1,
        }));
        return;
      }

      pendingUrlModeOverrideRef.current = {
        hasOverride: true,
        mode: resolved.modeOverride,
      };
      setTaskKind(resolved.task);
      setModuleKind(resolved.module);
      setSelectedPromptId(resolved.promptId);
      if (resolved.modeOverride !== null) {
        setMode(resolved.modeOverride);
      }
      setDestinationState((prev) => ({
        status: 'valid',
        error: null,
        navSeq: prev.navSeq + 1,
      }));
    },
    [autosaveScheduler, expectedRoutePath, fixedTask, invalidatePendingFileRead],
  );

  const replaceInvalidUrlWithValidDestination = useCallback(
    (nextSearch = '') => {
      const normalized = nextSearch.startsWith('?')
        ? nextSearch.slice(1)
        : nextSearch;
      const targetHref = normalized
        ? `${expectedRoutePath}?${normalized}`
        : expectedRoutePath;
      lastProcessedUrlKeyRef.current = `${expectedRoutePath}?${normalized}`;
      if (
        typeof window !== 'undefined' &&
        (window.location.pathname !== expectedRoutePath ||
          window.location.search !== (normalized ? `?${normalized}` : ''))
      ) {
        window.history.replaceState(window.history.state, '', targetHref);
      }
      router.replace(targetHref, { scroll: false });
    },
    [expectedRoutePath, router],
  );

  const handleResetValidDestination = useCallback(() => {
    if (isSessionHydratingRef.current) return;
    const nextTask: WritingTaskKind = fixedTask ?? 'task2';
    const nextModule: WritingModuleKind = 'academic';
    const defaultPrompt = pickDefaultWritingPrompt(nextTask, nextModule);

    pendingUrlModeOverrideRef.current = { hasOverride: true, mode: null };
    lastHydratedScopeKeyRef.current = '';
    cancelEpochRef.current += 1;
    draftRevisionRef.current += 1;
    chartInspectGenRef.current += 1;
    invalidatePendingFileRead();
    if (rawTxtInputRef.current) {
      rawTxtInputRef.current.value = '';
    }
    setRawFileError(null);
    setAnswerError(null);
    setSubmitError(null);
    setChartInfo(null);
    replaceInvalidUrlWithValidDestination('');
    setTaskKind(nextTask);
    setModuleKind(nextModule);
    setSelectedPromptId(defaultPrompt.id);
    setDestinationState((prev) => ({
      status: 'valid',
      error: null,
      navSeq: prev.navSeq + 1,
    }));
  }, [
    fixedTask,
    invalidatePendingFileRead,
    replaceInvalidUrlWithValidDestination,
  ]);

  // Steps 4 -> 5 -> 6: Confirm actor scope, hydrate matching draft strictly for validated destination, and unlock editor
  useEffect(() => {
    if (destinationState.status === 'pending') {
      return;
    }

    if (destinationState.status === 'invalid' || !validDraftScope) {
      lastHydratedScopeKeyRef.current = '';
      latestPromptRef.current = '';
      latestAnswerRef.current = '';
      setPromptText('');
      setAnswerText('');
      setDraftStatus('unsaved');
      if (!sessionLoading) {
        setHydratedActorKey((prev) =>
          prev === activeActorKey ? prev : activeActorKey,
        );
      }
      return;
    }

    const activePromptEn = activeBankItem?.promptEn ?? '';

    if (sessionLoading && !hasCompletedInitialHydrationRef.current) {
      if (
        pendingUrlModeOverrideRef.current.hasOverride &&
        pendingUrlModeOverrideRef.current.mode !== null
      ) {
        setMode(pendingUrlModeOverrideRef.current.mode);
      }
      setPromptText(activePromptEn);
      latestPromptRef.current = activePromptEn;
      setAnswerText('');
      latestAnswerRef.current = '';
      setDraftStatus('unsaved');
      return;
    }

    if (sessionLoading && hasCompletedInitialHydrationRef.current) {
      // Background re-check (e.g. fixture scenario switch): wait for session check to settle before deciding if scope changed
      return;
    }

    hasCompletedInitialHydrationRef.current = true;
    const scopeKey = `${validDraftScope.userId}::${validDraftScope.task}::${validDraftScope.promptId}::${currentAuthEpoch}`;
    setHydratedActorKey((prev) =>
      prev === activeActorKey ? prev : activeActorKey,
    );
    if (lastHydratedScopeKeyRef.current === scopeKey) {
      return;
    }
    lastHydratedScopeKeyRef.current = scopeKey;

    const consumedUrlOverride = pendingUrlModeOverrideRef.current;
    pendingUrlModeOverrideRef.current = { hasOverride: false, mode: null };

    cancelEpochRef.current += 1;
    draftRevisionRef.current += 1;
    chartInspectGenRef.current += 1;
    invalidatePendingFileRead();
    if (rawTxtInputRef.current) {
      rawTxtInputRef.current.value = '';
    }

    const preservedAuthExpiryError = pendingAuthExpiryErrorRef.current;
    pendingAuthExpiryErrorRef.current = null;

    submitGenerationRef.current += 1;
    activeSubmitGenRef.current = 0;
    setInFlightSubmission(null);
    pollControllerRef.current?.cancelActive();
    autosaveScheduler.cancelAll();
    setActiveAttempt(null);
    setAnswerError(null);
    setRawFileError(null);
    setSubmitError(preservedAuthExpiryError);
    setChartInfo(null);
    setSubmittedAnswerSnapshot('');

    const saved = draftStore.loadDraft(validDraftScope);
    if (saved) {
      const sanitizedSavedMode = sanitizeWritingPracticeMode(
        saved.mode,
        initialMode ?? 'daily',
      );
      const nextMode =
        consumedUrlOverride.hasOverride && consumedUrlOverride.mode !== null
          ? consumedUrlOverride.mode
          : sanitizedSavedMode;
      latestPromptRef.current = saved.promptText;
      latestAnswerRef.current = saved.answerText;
      setPromptText(saved.promptText);
      setAnswerText(saved.answerText);
      setMode(nextMode);
      setDraftStatus(saved.answerText.length === 0 ? 'unsaved' : saved.status);
      setStartedAtMs(saved.startedAtMs);
      setElapsedBeforePauseMs(saved.elapsedBeforePauseMs);
      return;
    }

    latestPromptRef.current = activePromptEn;
    latestAnswerRef.current = '';
    setPromptText(activePromptEn);
    setAnswerText('');
    if (consumedUrlOverride.hasOverride) {
      setMode(consumedUrlOverride.mode ?? initialMode ?? 'daily');
    }
    setDraftStatus('unsaved');
    setStartedAtMs(Date.now());
    setElapsedBeforePauseMs(0);
  }, [
    activeActorKey,
    activeBankItem?.promptEn,
    autosaveScheduler,
    currentAuthEpoch,
    destinationState.navSeq,
    destinationState.status,
    draftStore,
    initialMode,
    invalidatePendingFileRead,
    sessionLoading,
    validDraftScope,
  ]);

  // Stable clock tick (never resets word count or anchor timestamps on re-render)
  useEffect(() => {
    if (!timerRunning) return;
    const id = setInterval(() => {
      setNowTickMs(Date.now());
    }, 1000);
    return () => clearInterval(id);
  }, [timerRunning]);

  const elapsedSeconds = computeStableElapsedSeconds(
    startedAtMs,
    elapsedBeforePauseMs,
    nowTickMs,
    timerRunning,
  );
  const wordCount = useMemo(() => countWritingWords(answerText), [answerText]);

  const cancelInFlightAttempt = useCallback(
    (options?: { clearAllResults?: boolean }) => {
      cancelEpochRef.current += 1;
      submitGenerationRef.current += 1;
      activeSubmitGenRef.current = 0;
      setInFlightSubmission(null);
      pollControllerRef.current?.cancelActive();
      if (options?.clearAllResults) {
        setActiveAttempt(null);
        setSubmitError(null);
      } else {
        setActiveAttempt((prev) =>
          prev && prev.assessment === null ? null : prev,
        );
      }
    },
    [],
  );

  const persistLocalEdit = useCallback(
    (nextPrompt: string, nextAnswer: string, nextMode: PracticeMode) => {
      const targetScope = activeScopeRef.current;
      // Fail-closed ownership rule (FE-06-02 & FE-11B-01): never store or migrate edits while session hydration or destination validation is unresolved
      if (
        !isDestinationValidRef.current ||
        !targetScope ||
        isSessionHydratingRef.current ||
        sessionLoadingRef.current ||
        !hasCompletedInitialHydrationRef.current
      ) {
        return;
      }
      const promptMeta = findWritingBankPrompt(targetScope.promptId);
      const persistedModule: WritingModuleKind = promptMeta
        ? promptMeta.module
        : moduleKind;
      if (nextAnswer.length === 0) {
        // L-01 & FE-005: Cancel any in-flight poll/attempt & persist empty cleared draft immediately!
        cancelInFlightAttempt({ clearAllResults: true });
        setDraftStatus('unsaved');
        setSubmittedAnswerSnapshot('');
        autosaveScheduler.saveImmediate(targetScope, {
          mode: nextMode,
          module: persistedModule,
          promptText: nextPrompt,
          answerText: '',
          status: 'unsaved',
          startedAtMs,
          elapsedBeforePauseMs,
        });
        return;
      }
      // L-01: Any edit while a prior submission/poll is still in-flight cancels that unmaterialized poll
      cancelInFlightAttempt({ clearAllResults: false });
      const existing = draftStore.loadDraft(targetScope);
      const hasPriorSubmission =
        draftStatus === 'submitted' ||
        draftStatus === 'unsynced' ||
        Boolean(existing?.submissionId);
      const nextStatus: DraftSaveStatus =
        hasPriorSubmission && nextAnswer !== submittedAnswerSnapshot
          ? 'unsynced'
          : 'saved_local';
      setDraftStatus(nextStatus);
      autosaveScheduler.saveImmediate(targetScope, {
        mode: nextMode,
        module: persistedModule,
        promptText: nextPrompt,
        answerText: nextAnswer,
        status: nextStatus,
        startedAtMs,
        elapsedBeforePauseMs,
      });
    },
    [
      autosaveScheduler,
      cancelInFlightAttempt,
      draftStatus,
      draftStore,
      elapsedBeforePauseMs,
      moduleKind,
      startedAtMs,
      submittedAnswerSnapshot,
    ],
  );

  const featureId =
    taskKind === 'task1' ? 'writing.task1.scoring' : 'writing.task2.scoring';
  const taskFeature = findFeatureCapability(
    capabilities,
    featureId,
    'writing',
    taskKind,
  );
  const mockReady = isFeatureMockReady(taskFeature);
  const isMockBlockedByCapability = !mockReady;
  const showMockBlockedAlert =
    (capabilities !== null && !mockReady) || (mode === 'mock' && !mockReady);

  const isTaskCapabilityUnavailable =
    adapterMode === 'live' &&
    mode !== 'mock' &&
    capabilities !== null &&
    !isFeatureModeLiveReady(taskFeature, mode);
  const isTaskInitialGatePending =
    adapterMode === 'live' &&
    mode !== 'mock' &&
    taskKind === 'task1' &&
    capabilities === null &&
    capabilitiesError === null;

  const cloudConsent = isSessionHydrating ? false : defaultCloudConsent;
  const currentScopeKey = validDraftScope
    ? `${validDraftScope.userId}::${validDraftScope.task}::${validDraftScope.promptId}`
    : '';
  const isCurrentDraftSubmitting =
    validDraftScope !== null &&
    inFlightSubmission !== null &&
    inFlightSubmission.scopeKey === currentScopeKey &&
    inFlightSubmission.mode === mode &&
    inFlightSubmission.promptText === promptText &&
    inFlightSubmission.answerText === answerText &&
    inFlightSubmission.cloudConsent === cloudConsent &&
    inFlightSubmission.locale === locale;

  // Render-time guard: never allow even 1 frame of Essay A / User A result to show in Essay B / User B!
  const boundAttempt =
    validDraftScope !== null &&
    activeAttempt &&
    activeAttempt.context.sessionUserId === activeUserId &&
    activeAttempt.context.task === validDraftScope.task &&
    activeAttempt.context.promptId === validDraftScope.promptId
      ? activeAttempt
      : null;

  const handlePauseResumeTimer = () => {
    const now = Date.now();
    if (timerRunning) {
      setElapsedBeforePauseMs((prev) => prev + Math.max(0, now - startedAtMs));
      setTimerRunning(false);
    } else {
      setStartedAtMs(now);
      setNowTickMs(now);
      setTimerRunning(true);
    }
  };

  const handleLoadRawTxtFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const inputEl = e.currentTarget;
    const file = inputEl.files?.[0];
    if (!file) return;
    const initialScope = activeScopeRef.current;
    // Fail-closed entry guard (FE-06-02 & FE-11B-01): never begin a file read before session scope hydration and destination validation have resolved
    if (
      !isMountedRef.current ||
      !isDestinationValidRef.current ||
      !initialScope ||
      isSessionHydratingRef.current ||
      sessionLoadingRef.current ||
      !hasCompletedInitialHydrationRef.current
    ) {
      inputEl.value = '';
      return;
    }

    setRawFileError(null);
    setAnswerError(null);
    const startedAtRevision = ++draftRevisionRef.current;
    const capturedAuthEpoch = apiClient.getAuthEpoch();
    const token = fileReadCoordinator.beginRead(
      initialScope,
      capturedAuthEpoch,
    );
    cancelInFlightAttempt({ clearAllResults: true });
    setIsRawFileReading(true);

    const loadPromise = (async (): Promise<PendingRawFileOutcome> => {
      let rawBuffer: ArrayBuffer;
      try {
        rawBuffer = await file.arrayBuffer();
      } catch {
        const curScopeOnErr = activeScopeRef.current;
        if (
          !isMountedRef.current ||
          !isDestinationValidRef.current ||
          !curScopeOnErr ||
          isSessionHydratingRef.current ||
          !fileReadCoordinator.isCurrent(
            token,
            curScopeOnErr,
            apiClient.getAuthEpoch(),
          )
        ) {
          return { status: 'invalidated' };
        }
        fileReadCoordinator.invalidate();
        draftRevisionRef.current += 1;
        if (rawTxtInputRef.current) {
          rawTxtInputRef.current.value = '';
        }
        const errMsg =
          localeRef.current === 'vi'
            ? 'Không thể đọc tệp .txt đã chọn. Bản nháp hiện tại trong khung soạn thảo vẫn được giữ nguyên; vui lòng chọn lại tệp văn bản UTF-8 hợp lệ.'
            : 'Could not read the selected .txt file. Your current draft in the editor remains intact; please select a valid UTF-8 .txt file.';
        setRawFileError(errMsg);
        announceAssertive(errMsg);
        return { status: 'failed' };
      }

      const targetScope = activeScopeRef.current;
      if (
        !isMountedRef.current ||
        !isDestinationValidRef.current ||
        !targetScope ||
        isSessionHydratingRef.current ||
        sessionLoadingRef.current ||
        !hasCompletedInitialHydrationRef.current ||
        !fileReadCoordinator.isCurrent(
          token,
          targetScope,
          apiClient.getAuthEpoch(),
        )
      ) {
        return { status: 'invalidated' };
      }

      fileReadCoordinator.invalidate();
      const exactText = new TextDecoder('utf-8').decode(rawBuffer);
      const committedRevision = ++draftRevisionRef.current;
      const persistedModule: WritingModuleKind =
        findWritingBankPrompt(targetScope.promptId)?.module ??
        moduleKindRef.current;
      latestAnswerRef.current = exactText;
      setAnswerText(exactText);

      if (exactText.length === 0) {
        setDraftStatus('unsaved');
        setSubmittedAnswerSnapshot('');
        autosaveScheduler.saveImmediate(targetScope, {
          mode: modeRef.current,
          module: persistedModule,
          promptText: latestPromptRef.current,
          answerText: '',
          status: 'unsaved',
          startedAtMs: startedAtMsRef.current,
          elapsedBeforePauseMs: elapsedBeforePauseMsRef.current,
        });
      } else {
        const existing = draftStore.loadDraft(targetScope);
        const hasPriorSubmission =
          draftStatusRef.current === 'submitted' ||
          draftStatusRef.current === 'unsynced' ||
          Boolean(existing?.submissionId);
        const nextStatus: DraftSaveStatus =
          hasPriorSubmission && exactText !== submittedAnswerSnapshotRef.current
            ? 'unsynced'
            : 'saved_local';
        setDraftStatus(nextStatus);
        autosaveScheduler.saveImmediate(targetScope, {
          mode: modeRef.current,
          module: persistedModule,
          promptText: latestPromptRef.current,
          answerText: exactText,
          status: nextStatus,
          startedAtMs: startedAtMsRef.current,
          elapsedBeforePauseMs: elapsedBeforePauseMsRef.current,
        });
      }

      announcePolite(
        localeRef.current === 'vi'
          ? 'Đã nạp nguyên văn tệp văn bản (giữ nguyên ký tự Unicode và CRLF).'
          : 'Loaded verbatim text file preserving exact Unicode and CRLF sequences.',
      );
      return {
        status: 'loaded',
        text: exactText,
        startedAtRevision,
        committedRevision,
      };
    })();

    const pendingEntry: PendingRawFileLoadEntry = {
      token,
      promise: loadPromise,
    };
    pendingRawFileLoadRef.current = pendingEntry;
    try {
      await loadPromise;
    } finally {
      if (pendingRawFileLoadRef.current === pendingEntry) {
        pendingRawFileLoadRef.current = null;
        if (isMountedRef.current) {
          setIsRawFileReading(false);
        }
      }
    }
  };

  const handleLoadSyntheticUnicodeFixture = () => {
    if (
      !isMountedRef.current ||
      !isDestinationValidRef.current ||
      !activeScopeRef.current ||
      isSessionHydratingRef.current ||
      sessionLoadingRef.current ||
      !hasCompletedInitialHydrationRef.current
    ) {
      return;
    }
    draftRevisionRef.current += 1;
    invalidatePendingFileRead();
    setRawFileError(null);
    setAnswerError(null);
    if (rawTxtInputRef.current) {
      rawTxtInputRef.current.value = '';
    }
    cancelInFlightAttempt({ clearAllResults: true });
    const rawPrompt =
      '[synthetic_input; not an accuracy measurement]\r\nMany planners argue that sustainable urban transit and bilingual civic education are vital for modern cities. Discuss this view and give your opinion.';
    const rawEssay =
      'Label: synthetic_input; not an accuracy measurement 🌍🚀\r\n\r\nIn rapidly modernizing societies such as Vie\u0323\u0302t Nam, investing in sustainable urban transit reduces commuter fatigue while cutting particulate pollution.\r\nFurthermore, cultivating ky\u0303 na\u0306ng tu\u031B duy pha\u0309n bie\u0323\u0302n in schools helps citizens evaluate municipal infrastructure budgets objectively 📊.\r\n\r\nCritics claim rail projects cost too much upfront; however, sustainable urban transit lowers household transport spending over decades and strengthens social mobility across metropolitan regions.';
    latestPromptRef.current = rawPrompt;
    latestAnswerRef.current = rawEssay;
    setPromptText(rawPrompt);
    setAnswerText(rawEssay);
    persistLocalEdit(rawPrompt, rawEssay, mode);
  };

  const handleSubmitEssay = async (e: React.FormEvent) => {
    e.preventDefault();

    const currentValidScope = activeScopeRef.current;
    if (
      !isMountedRef.current ||
      !isDestinationValidRef.current ||
      !currentValidScope ||
      isSessionHydratingRef.current ||
      sessionLoadingRef.current ||
      !hasCompletedInitialHydrationRef.current
    ) {
      return;
    }

    if (mode === 'mock' && isMockBlockedByCapability) {
      const blockedMsg =
        locale === 'vi'
          ? `Chế độ Mock hiện bị khóa do capability ở trạng thái '${taskFeature?.status ?? 'unavailable'}': ${taskFeature?.reason ?? ''}`
          : `Mock mode is blocked because capability status is '${taskFeature?.status ?? 'unavailable'}': ${taskFeature?.reason ?? ''}`;
      setSubmitError({
        category: 'capability_blocked',
        httpStatus: null,
        code: 'mock_not_ready',
        message: blockedMsg,
        retryable: false,
        requestId: null,
        retryAfterSeconds: null,
        details: [],
      });
      announceAssertive(blockedMsg);
      return;
    }

    if (isTaskCapabilityUnavailable || isTaskInitialGatePending) {
      const blockedMsg =
        locale === 'vi'
          ? `Tính năng chấm trực tuyến cho ${taskKind.toUpperCase()} hiện ở trạng thái '${taskFeature?.status ?? 'unavailable'}': ${taskFeature?.reason ?? ''}`
          : `Live scoring for ${taskKind.toUpperCase()} is currently '${taskFeature?.status ?? 'unavailable'}': ${taskFeature?.reason ?? ''}`;
      setSubmitError({
        category: 'capability_blocked',
        httpStatus: null,
        code: 'feature_unavailable',
        message: blockedMsg,
        retryable: false,
        requestId: null,
        retryAfterSeconds: null,
        details: [],
      });
      announceAssertive(blockedMsg);
      return;
    }

    // FE-06-01: Capture explicit operation identity synchronously BEFORE any await!
    const capturedCancelEpoch = cancelEpochRef.current;
    const capturedInitialRevision = draftRevisionRef.current;
    const capturedResetEpoch = sessionResetEpochRef.current;
    const capturedAuthEpoch = apiClient.getAuthEpoch();
    const submitScope: DraftScope = { ...currentValidScope };
    const submitTask = submitScope.task === 'task1' ? 'task1' : 'task2';
    const submitMode = modeRef.current;
    const submitModule =
      findWritingBankPrompt(submitScope.promptId)?.module ??
      moduleKindRef.current;

    const getCurrentSubmitState = (): CurrentDeskSubmitState => {
      const liveScope = activeScopeRef.current;
      return {
        mounted: isMountedRef.current,
        isSessionHydrating:
          !isDestinationValidRef.current ||
          !liveScope ||
          isSessionHydratingRef.current ||
          sessionLoadingRef.current ||
          !hasCompletedInitialHydrationRef.current,
        cancelEpoch: cancelEpochRef.current,
        draftRevision: draftRevisionRef.current,
        sessionResetEpoch: sessionResetEpochRef.current,
        authEpoch: apiClient.getAuthEpoch(),
        scope: liveScope ?? {
          userId: '',
          skill: 'writing',
          task: '',
          promptId: '',
        },
        dispatchGeneration: submitGenerationRef.current,
      };
    };

    let expectedDraftRevision = capturedInitialRevision;
    let resolvedAnswer: string;
    const pendingFileLoad = pendingRawFileLoadRef.current;
    if (pendingFileLoad !== null) {
      const outcome = await pendingFileLoad.promise;
      // Never fall back to pre-await answerText when pending file read was invalidated (e.g. Clear Draft) or failed!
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
      if (!isSubmitOperationActive(postFileIdentity, getCurrentSubmitState())) {
        return;
      }
      resolvedAnswer = outcome.text;
    } else {
      resolvedAnswer =
        answerText.length === 0 && latestAnswerRef.current.length > 0
          ? latestAnswerRef.current
          : answerText;
    }

    const preDispatchIdentity: SubmitOperationIdentity = {
      cancelEpoch: capturedCancelEpoch,
      expectedDraftRevision,
      sessionResetEpoch: capturedResetEpoch,
      authEpoch: capturedAuthEpoch,
      scope: submitScope,
    };
    if (!isSubmitOperationActive(preDispatchIdentity, getCurrentSubmitState())) {
      return;
    }

    if (resolvedAnswer.trim().length === 0) {
      const msg =
        localeRef.current === 'vi'
          ? 'Vui lòng nhập nội dung bài viết trước khi nộp.'
          : 'Please enter your essay response before submitting.';
      setAnswerError(msg);
      answerTextareaRef.current?.focus();
      announceAssertive(msg);
      return;
    }

    setAnswerError(null);
    setRawFileError(null);
    setSubmitError(null);

    const activeLocale = localeRef.current;
    const rawSubmittedPrompt = latestPromptRef.current;
    const rawSubmittedAnswer = resolvedAnswer;
    const effectiveConsent =
      isSessionHydratingRef.current || sessionLoadingRef.current
        ? false
        : defaultCloudConsentRef.current;
    const currentChartInfo = chartInfoRef.current;
    const missingChartEvidence =
      submitTask === 'task1' &&
      submitModule === 'academic' &&
      (!currentChartInfo || !currentChartInfo.readable);

    const resolvedProviderId = resolveSubmissionProviderId({
      adapterMode,
      cloudConsent: effectiveConsent,
      capabilities,
    });

    const wireSubmissionReq: CreateSubmissionRequest = {
      skill: 'writing',
      task: submitTask,
      mode: submitMode,
      prompt: rawSubmittedPrompt,
      answer: rawSubmittedAnswer,
      consent: { cloud_text: effectiveConsent },
      provider_id: resolvedProviderId,
      locale: activeLocale,
    };

    let intent = idempotency.getOrMintSubmissionIntent(
      submitScope,
      wireSubmissionReq,
    );
    const activeIntentHash = intent.intentHash;
    if (idempotency.isInFlight(submitScope, activeIntentHash)) {
      return;
    }

    const mySubmitGen = ++submitGenerationRef.current;
    activeSubmitGenRef.current = mySubmitGen;
    pollControllerRef.current?.cancelActive();
    setActiveAttempt(null);

    const dispatchedIdentity: SubmitOperationIdentity = {
      ...preDispatchIdentity,
      dispatchGeneration: mySubmitGen,
    };
    const isStillActiveSubmitContext = () =>
      isSubmitOperationActive(dispatchedIdentity, getCurrentSubmitState());

    setInFlightSubmission({
      gen: mySubmitGen,
      scopeKey: `${submitScope.userId}::${submitScope.task}::${submitScope.promptId}`,
      mode: submitMode,
      promptText: rawSubmittedPrompt,
      answerText: rawSubmittedAnswer,
      cloudConsent: effectiveConsent,
      locale: activeLocale,
    });

    await idempotency.runSingleFlight(
      submitScope,
      async () => {
        if (!isStillActiveSubmitContext()) return;
        try {
          setSubmittedAnswerSnapshot(rawSubmittedAnswer);
          const hadCachedSubId = Boolean(intent.submissionId);

          let submissionId = intent.submissionId;
          if (!submissionId) {
            if (!isStillActiveSubmitContext()) return;
            const subRes = await apiClient.createSubmission(
              wireSubmissionReq,
              intent.submissionKey,
            );
            if (!isStillActiveSubmitContext()) return;

            if (!subRes.ok) {
              setSubmitError(subRes.error);
              draftStore.markUnsyncedOnRetryableFailure(submitScope);
              setDraftStatus('unsynced');
              announceAssertive(
                localizeApiErrorMessage(subRes.error, localeRef.current),
              );
              return;
            }

            submissionId = subRes.data.submission_id;
            idempotency.recordSubmissionAccepted(
              submitScope,
              submissionId,
              activeIntentHash,
            );
          }

          if (!isStillActiveSubmitContext()) return;
          let assessmentKey = idempotency.getOrMintAssessmentKey(
            submitScope.userId,
            { submission_id: submissionId },
          );
          let assRes = await apiClient.createAssessment(
            { submission_id: submissionId },
            assessmentKey,
          );
          if (!isStillActiveSubmitContext()) return;

          // FE-QA-002: If cached submissionId became stale (404 not_found after reload / server reset),
          // invalidate stale intent once and cleanly re-create submission + assessment.
          if (
            !assRes.ok &&
            assRes.error.category === 'not_found' &&
            hadCachedSubId
          ) {
            idempotency.invalidateIntent(submitScope);
            intent = idempotency.getOrMintSubmissionIntent(
              submitScope,
              wireSubmissionReq,
            );
            if (!isStillActiveSubmitContext()) return;
            const freshSubRes = await apiClient.createSubmission(
              wireSubmissionReq,
              intent.submissionKey,
            );
            if (!isStillActiveSubmitContext()) return;

            if (!freshSubRes.ok) {
              setSubmitError(freshSubRes.error);
              draftStore.markUnsyncedOnRetryableFailure(submitScope);
              setDraftStatus('unsynced');
              announceAssertive(
                localizeApiErrorMessage(freshSubRes.error, localeRef.current),
              );
              return;
            }
            submissionId = freshSubRes.data.submission_id;
            idempotency.recordSubmissionAccepted(
              submitScope,
              submissionId,
              activeIntentHash,
            );
            if (!isStillActiveSubmitContext()) return;
            assessmentKey = idempotency.getOrMintAssessmentKey(
              submitScope.userId,
              { submission_id: submissionId },
            );
            assRes = await apiClient.createAssessment(
              { submission_id: submissionId },
              assessmentKey,
            );
            if (!isStillActiveSubmitContext()) return;
          }

          if (!assRes.ok) {
            setSubmitError(assRes.error);
            draftStore.markUnsyncedOnRetryableFailure(submitScope);
            setDraftStatus('unsynced');
            announceAssertive(
              localizeApiErrorMessage(assRes.error, localeRef.current),
            );
            return;
          }

          if (!isStillActiveSubmitContext()) return;
          idempotency.recordAssessmentAccepted(
            submitScope,
            {
              assessmentId: assRes.data.assessment_id,
              jobId: assRes.data.job_id,
            },
            activeIntentHash,
          );
          draftStore.markSubmitted(submitScope, {
            submissionId,
            assessmentId: assRes.data.assessment_id,
            jobId: assRes.data.job_id,
          });
          setDraftStatus('submitted');

          pollControllerRef.current?.start({
            client: apiClient,
            context: {
              sessionUserId: submitScope.userId,
              submissionId,
              jobId: assRes.data.job_id,
              assessmentId: assRes.data.assessment_id,
              task: submitTask,
              mode: submitMode,
              promptId: submitScope.promptId,
              rawPrompt: rawSubmittedPrompt,
              rawAnswer: rawSubmittedAnswer,
              missingVisualChartEvidence: missingChartEvidence,
            },
          });
        } finally {
          if (activeSubmitGenRef.current === mySubmitGen) {
            activeSubmitGenRef.current = 0;
          }
          if (isMountedRef.current) {
            setInFlightSubmission((prev) =>
              prev?.gen === mySubmitGen ? null : prev,
            );
          }
        }
      },
      activeIntentHash,
    );
  };

  const handleDeliberateDeferredRetry = () => {
    if (!boundAttempt || !boundAttempt.job) return;
    if (fixtureEngine) {
      const retryRes = fixtureEngine.retryDeferredJob(boundAttempt.job.job_id);
      if (!retryRes.ok) {
        setSubmitError(retryRes.error);
        return;
      }
    }
    pollControllerRef.current?.triggerManualCheck();
  };

  const showTask1MissingChartNotice =
    !isInvalidDestination &&
    taskKind === 'task1' &&
    moduleKind === 'academic' &&
    (!chartInfo || !chartInfo.readable);

  const wordTarget = taskKind === 'task1' ? 150 : 250;
  const targetMinutes = taskKind === 'task1' ? 20 : 40;
  const wordProgressRatio = Math.min(1, wordCount / wordTarget);
  const isWordTargetReached = wordCount >= wordTarget;

  const effectiveModule: WritingModuleKind =
    activeBankItem?.module === 'general' || activeBankItem?.module === 'academic'
      ? activeBankItem.module
      : moduleKind;

  const taskMetadataChipText =
    taskKind === 'task2'
      ? locale === 'vi'
        ? 'Task 2 · x2 trọng số · 250+ từ · ~40p'
        : 'Task 2 · 2x weight · 250+ words · ~40m'
      : effectiveModule === 'academic'
        ? locale === 'vi'
          ? 'Academic Task 1 · Biểu đồ · 150+ từ · ~20p'
          : 'Academic Task 1 · Chart · 150+ words · ~20m'
        : locale === 'vi'
          ? 'General Task 1 · Thư · 150+ từ · ~20p'
          : 'General Task 1 · Letter · 150+ words · ~20m';

  const modePillLabels =
    locale === 'vi'
      ? {
          daily: 'Luyện hằng ngày',
          advanced: 'Phân tích sâu',
          mock: 'Thi thử',
        }
      : {
          daily: 'Daily',
          advanced: 'Advanced',
          mock: 'Mock',
        };

  const promptRows = Math.max(
    9,
    Math.min(
      15,
      promptText
        .split(/\r?\n/)
        .reduce(
          (sum, line) => sum + Math.max(1, Math.ceil(line.length / 31)),
          0,
        ) + 1,
    ),
  );

  const conciseGuidanceText = activeBankItem
    ? locale === 'vi'
      ? activeBankItem.guidanceVi.replace(
          /^Gợi ý cấu trúc\s*\([^)]*\):\s*/i,
          '',
        )
      : activeBankItem.guidanceEn.replace(/^Practice tip\s*\([^)]*\):\s*/i, '')
    : '';

  const draftDotColor =
    draftStatus === 'saved_local' || draftStatus === 'submitted'
      ? 'var(--accent-primary)'
      : draftStatus === 'unsynced'
        ? 'var(--status-warning-border)'
        : 'var(--border-control)';

  const jobBannerClassName =
    boundAttempt?.job?.state === 'deferred'
      ? 'callout-banner callout-banner--warning stack-md'
      : boundAttempt?.job?.state === 'failed' ||
          boundAttempt?.job?.state === 'cancelled'
        ? 'callout-banner callout-banner--danger stack-md'
        : boundAttempt?.job?.state === 'succeeded'
          ? 'callout-banner callout-banner--success stack-md'
          : 'callout-banner callout-banner--info stack-md';

  const activeJobStep =
    boundAttempt?.job?.state === 'succeeded'
      ? 3
      : boundAttempt?.job?.state === 'queued'
        ? 1
        : 2;

  return (
    <div className="stack-sm" style={{ minInlineSize: 0 }}>
      <Suspense fallback={null}>
        <WritingDestinationSearchObserver onUrlChange={handleObservedUrlChange} />
      </Suspense>

      {/* Operate-Mode Studio Header */}
      <header className="stack-xs" style={{ minInlineSize: 0 }}>
        <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
          <h1>{fixedTask ? wCopy.pageTitleTask2 : wCopy.pageTitleFull}</h1>
          {fixedTask === 'task2' && !isInvalidDestination && (
            <span className="status-badge status-badge--spruce">
              {effectiveModule === 'general' ? 'General Training' : 'Academic'}
            </span>
          )}
        </div>
        <p
          className="field-hint"
          style={{ fontSize: 'var(--text-micro)', lineHeight: 1.4 }}
          data-testid="single-task-scope-banner"
        >
          {wCopy.singleTaskScopeNotice}
        </p>
      </header>

      <form
        onSubmit={(e) => void handleSubmitEssay(e)}
        noValidate
        className="stack-sm"
        style={{ minInlineSize: 0 }}
      >
        {/* Segmented Configuration Bar & Single Deduplicated Live Metrics Strip */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 'var(--space-2)',
            padding: 'var(--space-2) min(var(--space-3), 3vw)',
            backgroundColor: 'var(--bg-rail)',
            border: '1px solid var(--border-subtle)',
            borderRadius: 'var(--radius-card)',
            minInlineSize: 0,
            maxInlineSize: '100%',
          }}
        >
          <div
            className="row-wrap"
            style={{
              gap: 'var(--space-2)',
              minInlineSize: 0,
              maxInlineSize: '100%',
            }}
          >
            {!fixedTask && (
              <>
                <fieldset
                  aria-describedby={`${baseId}-module-micro`}
                  style={{ minInlineSize: 0, maxInlineSize: '100%' }}
                >
                  <legend className="sr-only">
                    {locale === 'vi' ? 'Hình thức thi (Module)' : 'IELTS Module'}
                  </legend>
                  <div className="segmented-control">
                    <label
                      className="segmented-pill segmented-choice"
                      style={{
                        padding: '0.25rem 0.5625rem',
                        gap: '0.375rem',
                        minHeight: '2.125rem',
                      }}
                    >
                      <input
                        type="radio"
                        name="writing_module"
                        value="academic"
                        disabled={isSessionHydrating}
                        checked={!isInvalidDestination && moduleKind === 'academic'}
                        onChange={() => {
                          if (isSessionHydratingRef.current) return;
                          const wasInvalid = destinationState.status === 'invalid';
                          const nextPrompt = pickDefaultWritingPrompt(
                            taskKind,
                            'academic',
                          );
                          pendingUrlModeOverrideRef.current = {
                            hasOverride: false,
                            mode: null,
                          };
                          draftRevisionRef.current += 1;
                          chartInspectGenRef.current += 1;
                          invalidatePendingFileRead();
                          setRawFileError(null);
                          setAnswerError(null);
                          setChartInfo(null);
                          if (wasInvalid) {
                            lastHydratedScopeKeyRef.current = '';
                            replaceInvalidUrlWithValidDestination(
                              `?task=${taskKind}&module=academic&prompt=${encodeURIComponent(nextPrompt.id)}`,
                            );
                            setDestinationState((prev) => ({
                              status: 'valid',
                              error: null,
                              navSeq: prev.navSeq + 1,
                            }));
                          }
                          setModuleKind('academic');
                          setSelectedPromptId(nextPrompt.id);
                        }}
                        aria-describedby={`${baseId}-module-micro`}
                      />
                      <span>Academic</span>
                    </label>
                    <label
                      className="segmented-pill segmented-choice"
                      style={{
                        padding: '0.25rem 0.5625rem',
                        gap: '0.375rem',
                        minHeight: '2.125rem',
                      }}
                    >
                      <input
                        type="radio"
                        name="writing_module"
                        value="general"
                        disabled={isSessionHydrating}
                        checked={!isInvalidDestination && moduleKind === 'general'}
                        onChange={() => {
                          if (isSessionHydratingRef.current) return;
                          const wasInvalid = destinationState.status === 'invalid';
                          const nextPrompt = pickDefaultWritingPrompt(
                            taskKind,
                            'general',
                          );
                          pendingUrlModeOverrideRef.current = {
                            hasOverride: false,
                            mode: null,
                          };
                          draftRevisionRef.current += 1;
                          chartInspectGenRef.current += 1;
                          invalidatePendingFileRead();
                          setRawFileError(null);
                          setAnswerError(null);
                          setChartInfo(null);
                          if (wasInvalid) {
                            lastHydratedScopeKeyRef.current = '';
                            replaceInvalidUrlWithValidDestination(
                              `?task=${taskKind}&module=general&prompt=${encodeURIComponent(nextPrompt.id)}`,
                            );
                            setDestinationState((prev) => ({
                              status: 'valid',
                              error: null,
                              navSeq: prev.navSeq + 1,
                            }));
                          }
                          setModuleKind('general');
                          setSelectedPromptId(nextPrompt.id);
                        }}
                        aria-describedby={`${baseId}-module-micro`}
                      />
                      <span>General Training</span>
                    </label>
                  </div>
                  <span id={`${baseId}-module-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Academic Task 1 yêu cầu mô tả biểu đồ/quy trình; General Task 1 viết thư tình huống.'
                      : 'Academic Task 1 summarizes visual data; General Training Task 1 writes a situational letter.'}
                  </span>
                </fieldset>

                <fieldset
                  aria-describedby={`${baseId}-task-micro`}
                  style={{ minInlineSize: 0, maxInlineSize: '100%' }}
                >
                  <legend className="sr-only">
                    {locale === 'vi'
                      ? 'Chọn phần bài viết (Task)'
                      : 'Select Task'}
                  </legend>
                  <div className="segmented-control">
                    <label
                      className="segmented-pill segmented-choice"
                      style={{
                        padding: '0.25rem 0.5625rem',
                        gap: '0.375rem',
                        minHeight: '2.125rem',
                      }}
                    >
                      <input
                        type="radio"
                        name="writing_task"
                        value="task1"
                        disabled={isSessionHydrating}
                        checked={!isInvalidDestination && taskKind === 'task1'}
                        onChange={() => {
                          if (isSessionHydratingRef.current) return;
                          const wasInvalid = destinationState.status === 'invalid';
                          const nextPrompt = pickDefaultWritingPrompt(
                            'task1',
                            moduleKind,
                          );
                          pendingUrlModeOverrideRef.current = {
                            hasOverride: false,
                            mode: null,
                          };
                          draftRevisionRef.current += 1;
                          chartInspectGenRef.current += 1;
                          invalidatePendingFileRead();
                          setRawFileError(null);
                          setAnswerError(null);
                          setChartInfo(null);
                          if (wasInvalid) {
                            lastHydratedScopeKeyRef.current = '';
                            replaceInvalidUrlWithValidDestination(
                              `?task=task1&module=${moduleKind}&prompt=${encodeURIComponent(nextPrompt.id)}`,
                            );
                            setDestinationState((prev) => ({
                              status: 'valid',
                              error: null,
                              navSeq: prev.navSeq + 1,
                            }));
                          }
                          setTaskKind('task1');
                          setSelectedPromptId(nextPrompt.id);
                        }}
                        aria-describedby={`${baseId}-task-micro`}
                        data-testid="radio-task1"
                      />
                      <span>Task 1</span>
                    </label>
                    <label
                      className="segmented-pill segmented-choice"
                      style={{
                        padding: '0.25rem 0.5625rem',
                        gap: '0.375rem',
                        minHeight: '2.125rem',
                      }}
                    >
                      <input
                        type="radio"
                        name="writing_task"
                        value="task2"
                        disabled={isSessionHydrating}
                        checked={!isInvalidDestination && taskKind === 'task2'}
                        onChange={() => {
                          if (isSessionHydratingRef.current) return;
                          const wasInvalid = destinationState.status === 'invalid';
                          const nextPrompt = pickDefaultWritingPrompt(
                            'task2',
                            moduleKind,
                          );
                          pendingUrlModeOverrideRef.current = {
                            hasOverride: false,
                            mode: null,
                          };
                          draftRevisionRef.current += 1;
                          chartInspectGenRef.current += 1;
                          invalidatePendingFileRead();
                          setRawFileError(null);
                          setAnswerError(null);
                          setChartInfo(null);
                          if (wasInvalid) {
                            lastHydratedScopeKeyRef.current = '';
                            replaceInvalidUrlWithValidDestination(
                              `?task=task2&module=${moduleKind}&prompt=${encodeURIComponent(nextPrompt.id)}`,
                            );
                            setDestinationState((prev) => ({
                              status: 'valid',
                              error: null,
                              navSeq: prev.navSeq + 1,
                            }));
                          }
                          setTaskKind('task2');
                          setSelectedPromptId(nextPrompt.id);
                        }}
                        aria-describedby={`${baseId}-task-micro`}
                        data-testid="radio-task2"
                      />
                      <span>Task 2</span>
                    </label>
                  </div>
                  <span id={`${baseId}-task-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Task 1 chấm Task Achievement (TA, tối thiểu 150 từ); Task 2 chấm Task Response (TR, tối thiểu 250 từ).'
                      : 'Task 1 evaluates Task Achievement (150+ words); Task 2 evaluates Task Response (250+ words).'}
                  </span>
                </fieldset>
              </>
            )}

            <fieldset
              aria-describedby={`${baseId}-mode-micro`}
              style={{ minInlineSize: 0, maxInlineSize: '100%' }}
            >
              <legend className="sr-only">{wCopy.modeLegend}</legend>
              <div className="segmented-control">
                <label
                  className="segmented-pill segmented-choice"
                  style={{
                    padding: '0.25rem 0.5rem',
                    gap: '0.375rem',
                    minHeight: '2.125rem',
                    fontSize: 'var(--text-micro)',
                  }}
                >
                  <input
                    type="radio"
                    name="practice_mode"
                    value="daily"
                    disabled={isDeskEditingLocked}
                    checked={mode === 'daily'}
                    onChange={() => {
                      if (
                        isSessionHydratingRef.current ||
                        !isDestinationValidRef.current
                      ) {
                        return;
                      }
                      draftRevisionRef.current += 1;
                      invalidatePendingFileRead();
                      setRawFileError(null);
                      setMode('daily');
                      persistLocalEdit(promptText, answerText, 'daily');
                    }}
                    aria-describedby={`${baseId}-mode-micro`}
                    data-testid="mode-radio-daily"
                  />
                  <span>{modePillLabels.daily}</span>
                </label>
                <label
                  className="segmented-pill segmented-choice"
                  style={{
                    padding: '0.25rem 0.5rem',
                    gap: '0.375rem',
                    minHeight: '2.125rem',
                    fontSize: 'var(--text-micro)',
                  }}
                >
                  <input
                    type="radio"
                    name="practice_mode"
                    value="advanced"
                    disabled={isDeskEditingLocked}
                    checked={mode === 'advanced'}
                    onChange={() => {
                      if (
                        isSessionHydratingRef.current ||
                        !isDestinationValidRef.current
                      ) {
                        return;
                      }
                      draftRevisionRef.current += 1;
                      invalidatePendingFileRead();
                      setRawFileError(null);
                      setMode('advanced');
                      persistLocalEdit(promptText, answerText, 'advanced');
                    }}
                    aria-describedby={`${baseId}-mode-micro`}
                    data-testid="mode-radio-advanced"
                  />
                  <span>{modePillLabels.advanced}</span>
                </label>
                <label
                  className="segmented-pill segmented-choice"
                  style={{
                    padding: '0.25rem 0.5rem',
                    gap: '0.375rem',
                    minHeight: '2.125rem',
                    fontSize: 'var(--text-micro)',
                  }}
                >
                  <input
                    type="radio"
                    name="practice_mode"
                    value="mock"
                    checked={mode === 'mock'}
                    disabled={isDeskEditingLocked || isMockBlockedByCapability}
                    onChange={() => {
                      if (
                        isSessionHydratingRef.current ||
                        !isDestinationValidRef.current ||
                        isMockBlockedByCapability
                      ) {
                        return;
                      }
                      draftRevisionRef.current += 1;
                      invalidatePendingFileRead();
                      setRawFileError(null);
                      setMode('mock');
                      persistLocalEdit(promptText, answerText, 'mock');
                    }}
                    aria-describedby={`${baseId}-mode-micro`}
                    data-testid="mode-radio-mock"
                  />
                  <span>{modePillLabels.mock}</span>
                </label>
              </div>
              <span id={`${baseId}-mode-micro`} className="sr-only">
                {wCopy.modeMicrotext}
              </span>
            </fieldset>
          </div>

          {/* Right Live Metrics Strip (single deduplicated word counter + timer + autosave badge) */}
          <div
            className="row-wrap"
            style={{
              gap: 'var(--space-2)',
              minInlineSize: 0,
              maxInlineSize: '100%',
            }}
          >
            <div
              role="status"
              data-testid="draft-save-status"
              style={{
                display: 'inline-flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: '0.375rem',
                fontSize: 'var(--text-micro)',
                color: 'var(--fg-secondary)',
                minInlineSize: 0,
                maxInlineSize: '100%',
              }}
            >
              <span
                className="status-dot-saved"
                aria-hidden="true"
                style={{ backgroundColor: draftDotColor, flexShrink: 0 }}
              />
              <span>{copy.draftStatus[draftStatus]}</span>
            </div>

            <div
              style={{
                display: 'inline-flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: '0.375rem',
                padding: '0.125rem var(--space-2)',
                borderRadius: 'var(--radius-control)',
                border: '1px solid var(--border-subtle)',
                backgroundColor: 'var(--bg-surface)',
                fontSize: 'var(--text-caption)',
                minInlineSize: 0,
                maxInlineSize: '100%',
              }}
            >
              <IconClock size={14} />
              <strong
                className="tabular-readout"
                data-testid="essay-timer-readout"
              >
                {formatMinutesSeconds(elapsedSeconds)}
              </strong>
              <span className="sr-only">
                ~{targetMinutes} {locale === 'vi' ? 'phút' : 'min'}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ padding: '0.125rem var(--space-2)', minHeight: '1.875rem' }}
                disabled={isDeskEditingLocked}
                onClick={handlePauseResumeTimer}
                aria-describedby={`${baseId}-timer-micro`}
                data-testid="timer-toggle-button"
              >
                {timerRunning ? wCopy.pauseTimerBtn : wCopy.resumeTimerBtn}
              </button>
              <span id={`${baseId}-timer-micro`} className="sr-only">
                {wCopy.timerMicro}
              </span>
            </div>

            <div
              className={
                isWordTargetReached
                  ? 'status-badge status-badge--spruce tabular-nums'
                  : 'status-badge status-badge--neutral tabular-nums'
              }
              style={{
                flexWrap: 'wrap',
                minHeight: '2.125rem',
                padding: '0.1875rem var(--space-2)',
                gap: '0.375rem',
                fontSize: 'var(--text-caption)',
                minInlineSize: 0,
                maxInlineSize: '100%',
              }}
            >
              <span>
                <strong
                  className="tabular-readout"
                  data-testid="essay-word-count"
                >
                  {wordCount}
                </strong>{' '}
                <span data-testid="essay-word-target">
                  / {wordTarget}+ {locale === 'vi' ? 'từ' : 'words'}
                </span>
              </span>
              <span
                className="word-progress-track"
                aria-hidden="true"
                style={{ width: 'min(3rem, 20vw)', flexShrink: 1 }}
              >
                <span
                  className="word-progress-fill"
                  style={{
                    display: 'block',
                    width: '100%',
                    transformOrigin: 'left center',
                    transform: `scaleX(${wordProgressRatio})`,
                  }}
                />
              </span>
            </div>
          </div>
        </div>

        {/* Desk-Wide Hydration, Destination & Capability Status Alerts */}
        {isSessionHydrating && (
          <div
            id={`${baseId}-hydration-notice`}
            className="callout-banner callout-banner--info"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-2)',
              padding: 'var(--space-3) var(--space-4)',
            }}
            role="status"
            data-testid="session-hydration-notice"
          >
            <IconInfo
              size={18}
              style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
            />
            <div>
              <strong>
                {locale === 'vi'
                  ? 'Đang khôi phục phiên làm việc... '
                  : 'Restoring session... '}
              </strong>
              {locale === 'vi'
                ? 'Khung soạn thảo và nhập tệp .txt sẽ mở ngay khi xác nhận xong phạm vi tài khoản.'
                : 'The essay sheet and .txt import will unlock as soon as account scope is confirmed.'}
            </div>
          </div>
        )}

        {showInvalidDestinationAlert && destinationState.error && (
          <div
            id={`${baseId}-invalid-dest-alert`}
            className="callout-banner callout-banner--danger stack-sm"
            style={{ overflowWrap: 'anywhere' }}
            role="alert"
            data-testid="invalid-destination-alert"
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 'var(--space-2)',
              }}
            >
              <IconAlert
                size={18}
                style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
              />
              <div className="stack-xs">
                <strong>
                  {locale === 'vi'
                    ? 'Liên kết đề bài hoặc tham số bàn viết không hợp lệ:'
                    : 'Invalid writing destination or prompt link:'}
                </strong>
                <p>
                  {locale === 'vi'
                    ? destinationState.error.messageVi
                    : destinationState.error.messageEn}
                </p>
              </div>
            </div>
            <div>
              <button
                type="button"
                className="btn btn-primary"
                disabled={isSessionHydrating}
                onClick={handleResetValidDestination}
                aria-describedby={`${baseId}-reset-dest-micro`}
                data-testid="reset-valid-destination-button"
              >
                {locale === 'vi'
                  ? 'Khôi phục bàn viết mặc định hợp lệ'
                  : 'Reset to valid default writing prompt'}
              </button>
              <span id={`${baseId}-reset-dest-micro`} className="sr-only">
                {locale === 'vi'
                  ? 'Đặt lại tham số URL về đề mặc định hợp lệ của trang này mà không ghi đè bản nháp đã lưu.'
                  : 'Resets URL parameters to this route default prompt while keeping any saved local draft intact.'}
              </span>
            </div>
          </div>
        )}

        {showMockBlockedAlert && (
          <div
            className="callout-banner callout-banner--warning"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-2)',
              padding: 'var(--space-3) var(--space-4)',
            }}
            role="alert"
            data-testid="mock-capability-blocked-alert"
          >
            <IconAlert
              size={18}
              style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
            />
            <div>
              <strong>
                {locale === 'vi'
                  ? `Chế độ Thi thử (Mock) chưa sẵn sàng (${taskFeature?.status === 'ready' ? 'mock_closed' : (taskFeature?.status ?? 'unavailable')}): `
                  : `Mock mode not ready (${taskFeature?.status === 'ready' ? 'mock_closed' : (taskFeature?.status ?? 'unavailable')}): `}
              </strong>
              {taskFeature?.reason ??
                (locale === 'vi'
                  ? 'Tính năng đang ở trạng thái thử nghiệm hoặc tạm ngưng nên chưa mở chế độ Thi thử.'
                  : 'Experimental or unavailable capabilities cannot run in strict Exam Mock mode.')}
            </div>
          </div>
        )}

        {isTaskCapabilityUnavailable && (
          <div
            className="callout-banner callout-banner--info"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-2)',
              padding: 'var(--space-3) var(--space-4)',
            }}
            role="status"
            data-testid="task-capability-blocked-alert"
          >
            <IconInfo
              size={18}
              style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
            />
            <div>
              <strong>
                {locale === 'vi'
                  ? `Chấm trực tuyến ${taskKind === 'task1' ? 'Task 1' : 'Task 2'} đang tạm khóa (${taskFeature?.status ?? 'unavailable'}): `
                  : `Live scoring for ${taskKind === 'task1' ? 'Task 1' : 'Task 2'} is currently gated (${taskFeature?.status ?? 'unavailable'}): `}
              </strong>
              {taskFeature?.reason ??
                (locale === 'vi'
                  ? 'Bạn vẫn có thể luyện viết, đếm từ, bấm giờ và lưu bản nháp cục bộ trên thiết bị.'
                  : 'You can continue local writing practice, word counting, timing, and local draft saving.')}
            </div>
          </div>
        )}

        {/* Two-Pane Desktop & Mobile Fold-Optimized Split Desk */}
        <div className="writing-split-desk" style={{ gap: 'var(--space-4)' }}>
          {/* Left Column: Cotton-Parchment Prompt Folio */}
          <div
            className="prompt-folio prompt-folio-pane"
            style={{
              padding: 'var(--space-3) min(var(--space-4), 3.5vw)',
              gap: 'var(--space-2)',
              minInlineSize: 0,
              maxInlineSize: '100%',
            }}
          >
            <div className="field-group" style={{ gap: '0.25rem' }}>
              <label
                htmlFor={`${baseId}-prompt-select`}
                className="field-label"
                style={{
                  fontSize: 'var(--text-micro)',
                  color: 'var(--fg-secondary)',
                }}
              >
                {wCopy.promptSelectLabel}
              </label>
              <select
                id={`${baseId}-prompt-select`}
                name="prompt_id"
                style={{ minHeight: '2.375rem', padding: '0.375rem 0.75rem' }}
                disabled={isSessionHydrating}
                data-hydrating={isSessionHydrating ? 'true' : undefined}
                value={selectDisplayValue}
                onChange={(e) => {
                  if (isSessionHydratingRef.current) return;
                  const picked = findWritingBankPrompt(e.target.value);
                  if (!picked) return;
                  if (fixedTask === 'task2' && picked.task !== 'task2') return;
                  const wasInvalid = destinationState.status === 'invalid';
                  const nextTask = fixedTask ?? picked.task;
                  const nextModule = picked.module;
                  pendingUrlModeOverrideRef.current = {
                    hasOverride: false,
                    mode: null,
                  };
                  draftRevisionRef.current += 1;
                  chartInspectGenRef.current += 1;
                  invalidatePendingFileRead();
                  setRawFileError(null);
                  setAnswerError(null);
                  setChartInfo(null);
                  if (wasInvalid) {
                    lastHydratedScopeKeyRef.current = '';
                    replaceInvalidUrlWithValidDestination(
                      `?task=${nextTask}&module=${nextModule}&prompt=${encodeURIComponent(picked.id)}`,
                    );
                    setDestinationState((prev) => ({
                      status: 'valid',
                      error: null,
                      navSeq: prev.navSeq + 1,
                    }));
                  }
                  setTaskKind(nextTask);
                  setModuleKind(nextModule);
                  setSelectedPromptId(picked.id);
                }}
                aria-describedby={[
                  showInvalidDestinationAlert
                    ? `${baseId}-invalid-dest-alert`
                    : null,
                  `${baseId}-prompt-select-micro`,
                ]
                  .filter(Boolean)
                  .join(' ')}
                data-testid="prompt-select"
              >
                {isInvalidDestination && (
                  <option value="" disabled>
                    {locale === 'vi'
                      ? '-- Chọn đề bài Writing hợp lệ để mở khóa bàn viết --'
                      : '-- Select a valid Writing prompt to unlock the desk --'}
                  </option>
                )}
                {matchingPrompts.map((p) => (
                  <option key={p.id} value={p.id}>
                    {locale === 'vi' ? p.titleVi : p.titleEn}
                  </option>
                ))}
              </select>
              <span id={`${baseId}-prompt-select-micro`} className="sr-only">
                {wCopy.promptSelectMicro}
              </span>
            </div>

            {!isInvalidDestination && (
              <div
                className="row-wrap"
                style={{ gap: '0.375rem', minInlineSize: 0 }}
              >
                {activeBankItem && (
                  <span className="status-badge status-badge--neutral">
                    {activeBankItem.topicTag}
                  </span>
                )}
                <span className="status-badge status-badge--spruce">
                  {taskMetadataChipText}
                </span>
              </div>
            )}

            <div className="field-group" style={{ gap: '0.25rem' }}>
              <div
                className="row-between"
                style={{ gap: 'var(--space-2)', minInlineSize: 0 }}
              >
                <label
                  htmlFor={`${baseId}-prompt-text`}
                  className="field-label"
                  style={{
                    fontSize: 'var(--text-micro)',
                    color: 'var(--fg-secondary)',
                  }}
                >
                  {wCopy.customPromptLabel}
                </label>
                {!isInvalidDestination && (
                  <small
                    style={{
                      fontSize: 'var(--text-micro)',
                      color: 'var(--fg-muted)',
                    }}
                  >
                    CC0 Synthetic
                  </small>
                )}
              </div>
              <textarea
                id={`${baseId}-prompt-text`}
                name="prompt_text"
                lang="en"
                rows={promptRows}
                className="folio-accent-rule"
                style={{
                  fontFamily: 'var(--font-serif)',
                  fontSize: '0.96875rem',
                  lineHeight: 1.6,
                  padding: '0.5rem 0.75rem',
                  borderInlineStartWidth: '3px',
                  borderInlineStartStyle: 'solid',
                  borderInlineStartColor: isDeskEditingLocked
                    ? 'var(--border-subtle)'
                    : 'var(--accent-structural)',
                }}
                disabled={isDeskEditingLocked}
                data-hydrating={isSessionHydrating ? 'true' : undefined}
                value={promptText}
                aria-invalid="false"
                aria-describedby={[
                  showInvalidDestinationAlert
                    ? `${baseId}-invalid-dest-alert`
                    : null,
                  `${baseId}-prompt-text-micro`,
                ]
                  .filter(Boolean)
                  .join(' ')}
                onChange={(e) => {
                  if (
                    isSessionHydratingRef.current ||
                    !isDestinationValidRef.current
                  ) {
                    return;
                  }
                  draftRevisionRef.current += 1;
                  invalidatePendingFileRead();
                  setRawFileError(null);
                  const reconciledPrompt = reconcileTextareaEditPreservingCrlf(
                    promptText,
                    e.target.value,
                  );
                  latestPromptRef.current = reconciledPrompt;
                  setPromptText(reconciledPrompt);
                  persistLocalEdit(reconciledPrompt, answerText, mode);
                }}
                data-testid="prompt-textarea"
              />
              <span id={`${baseId}-prompt-text-micro`} className="sr-only">
                {wCopy.customPromptMicro}
              </span>
            </div>

            {/* Academic Task 1 Visual Chart Legibility Preflight */}
            {!isInvalidDestination &&
              taskKind === 'task1' &&
              moduleKind === 'academic' && (
                <div
                  className="stack-sm"
                  style={{
                    padding: 'var(--space-3)',
                    borderRadius: 'var(--radius-card)',
                    border: '1px solid var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface)',
                  }}
                  data-testid="task1-chart-section"
                >
                  <div className="field-group">
                    <label
                      htmlFor={`${baseId}-chart-file`}
                      className="field-label"
                      style={{ fontSize: 'var(--text-caption)' }}
                    >
                      {locale === 'vi'
                        ? 'Ảnh biểu đồ / sơ đồ Task 1 (PNG, JPEG, WebP)'
                        : 'Task 1 chart or diagram image (PNG, JPEG, WebP)'}
                    </label>
                    <input
                      id={`${baseId}-chart-file`}
                      name="task1_chart_image"
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      disabled={isDeskEditingLocked}
                      aria-invalid={
                        chartInfo && !chartInfo.readable ? 'true' : 'false'
                      }
                      aria-describedby={
                        showTask1MissingChartNotice
                          ? `${baseId}-chart-micro ${baseId}-chart-warning`
                          : `${baseId}-chart-micro`
                      }
                      onChange={(e) => {
                        const inputEl = e.currentTarget;
                        const currentValidScope = activeScopeRef.current;
                        if (
                          !isMountedRef.current ||
                          !isDestinationValidRef.current ||
                          !currentValidScope ||
                          isSessionHydratingRef.current ||
                          sessionLoadingRef.current ||
                          !hasCompletedInitialHydrationRef.current
                        ) {
                          inputEl.value = '';
                          return;
                        }
                        const f = inputEl.files?.[0];
                        const myChartGen = ++chartInspectGenRef.current;
                        if (!f) {
                          setChartInfo(null);
                          return;
                        }
                        const capturedActorKey = activeActorKeyRef.current;
                        const capturedScope = { ...currentValidScope };
                        void inspectUploadedChartImage(
                          f,
                          localeRef.current,
                        ).then((res) => {
                          const latestScope = activeScopeRef.current;
                          if (
                            !isMountedRef.current ||
                            !isDestinationValidRef.current ||
                            !latestScope ||
                            isSessionHydratingRef.current ||
                            myChartGen !== chartInspectGenRef.current ||
                            activeActorKeyRef.current !== capturedActorKey ||
                            latestScope.userId !== capturedScope.userId ||
                            latestScope.task !== 'task1' ||
                            latestScope.promptId !== capturedScope.promptId
                          ) {
                            return;
                          }
                          setChartInfo(res);
                          if (!res.readable && res.warningReason) {
                            announceAssertive(res.warningReason);
                          }
                        });
                      }}
                      data-testid="task1-chart-upload"
                    />
                    <span id={`${baseId}-chart-micro`} className="field-hint">
                      {locale === 'vi'
                        ? 'Kiểm tra độ rõ của ảnh biểu đồ trên trình duyệt trước khi đối chiếu Task Achievement.'
                        : 'Checks chart legibility locally so unreadable or blank images are flagged before scoring.'}
                    </span>
                  </div>

                  {chartInfo && chartInfo.readable && (
                    <div
                      className="callout-banner callout-banner--success"
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 'var(--space-2)',
                        padding: 'var(--space-2) var(--space-3)',
                        fontSize: 'var(--text-caption)',
                      }}
                      role="status"
                    >
                      <IconCheck size={16} />
                      <span>
                        {locale === 'vi'
                          ? `Đã đính kèm ảnh biểu đồ rõ nét (${chartInfo.width}x${chartInfo.height}px).`
                          : `Legible chart image attached (${chartInfo.width}x${chartInfo.height}px).`}
                      </span>
                    </div>
                  )}

                  {showTask1MissingChartNotice && (
                    <div
                      id={`${baseId}-chart-warning`}
                      className="callout-banner callout-banner--warning"
                      style={{
                        padding: 'var(--space-2) var(--space-3)',
                        fontSize: 'var(--text-caption)',
                      }}
                      role="status"
                      data-testid="task1-unreadable-chart-warning"
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'flex-start',
                          gap: 'var(--space-2)',
                        }}
                      >
                        <IconAlert
                          size={16}
                          style={{
                            flexShrink: 0,
                            marginBlockStart: '0.125rem',
                          }}
                        />
                        <div>
                          <strong>
                            {locale === 'vi'
                              ? 'Thiếu ảnh biểu đồ rõ nét: '
                              : 'Missing or unreadable chart image: '}
                          </strong>
                          {chartInfo?.warningReason ??
                            (locale === 'vi'
                              ? 'Bạn chưa đính kèm ảnh biểu đồ rõ nét cho Academic Task 1. Nhận xét Task Achievement sẽ ghi rõ giới hạn thiếu dữ liệu gốc.'
                              : 'No readable chart image is attached for Academic Task 1. Task Achievement will note missing visual source evidence.')}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

            {/* Practice guidance is strictly hidden in Mock mode and when destination is invalid */}
            {mode !== 'mock' && !isInvalidDestination && activeBankItem && (
              <div
                style={{
                  padding: 'var(--space-2) var(--space-3)',
                  borderRadius: 'var(--radius-card)',
                  backgroundColor: 'var(--accent-soft)',
                  border: '1px solid var(--accent-soft-border)',
                  color: 'var(--fg-primary)',
                  fontSize: 'var(--text-micro)',
                  lineHeight: 1.45,
                }}
                data-testid="practice-guidance-box"
              >
                <p style={{ margin: 0 }}>
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '0.25rem',
                      fontWeight: 600,
                      color: 'var(--accent-ink)',
                      verticalAlign: 'bottom',
                      marginInlineEnd: '0.375rem',
                    }}
                  >
                    <IconInfo size={14} />
                    <span>
                      {locale === 'vi'
                        ? 'Gợi ý luyện tập:'
                        : 'Practice guidance:'}
                    </span>
                  </span>
                  {conciseGuidanceText}
                </p>
              </div>
            )}
          </div>

          {/* Right Column: Dominant Tactile Essay Sheet */}
          <div className="writing-sheet-frame" style={{ minInlineSize: 0 }}>
            {/* Top Sheet Utility Bar */}
            <div
              className="essay-sheet-toolbar"
              style={{ padding: 'var(--space-2) min(var(--space-4), 3.5vw)' }}
            >
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  minInlineSize: 0,
                }}
              >
                <label
                  htmlFor={`${baseId}-essay-editor`}
                  className="field-label"
                >
                  {wCopy.editorLabel}
                </label>
                {mode === 'mock' && (
                  <span className="status-badge status-badge--neutral">
                    {locale === 'vi'
                      ? 'Đã tắt tự kiểm tra chính tả'
                      : 'Spellcheck & auto-correct off'}
                  </span>
                )}
                <span id={`${baseId}-editor-micro`} className="sr-only">
                  {wCopy.editorMicro}
                  {mode === 'mock'
                    ? locale === 'vi'
                      ? ' Chế độ Thi thử tắt tự kiểm tra chính tả.'
                      : ' Exam Mock disables spellcheck and auto-correct.'
                    : ''}
                </span>
              </div>

              <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                <label
                  htmlFor={`${baseId}-raw-txt-file`}
                  className="btn btn-ghost btn-sm"
                  style={{
                    ...(isDeskEditingLocked
                      ? {
                          backgroundColor: 'var(--bg-disabled)',
                          color: 'var(--fg-secondary)',
                          borderColor: 'var(--border-subtle)',
                          cursor: 'not-allowed',
                        }
                      : null),
                    ...(isRawFileInputFocused
                      ? {
                          outline: '2px solid var(--focus-ring)',
                          outlineOffset: '2px',
                          borderColor: 'var(--accent-primary)',
                        }
                      : null),
                    ...(rawFileError
                      ? {
                          borderColor: 'var(--status-danger-border)',
                          color: 'var(--status-danger-fg)',
                        }
                      : null),
                  }}
                >
                  <IconUpload size={15} />
                  <span>{locale === 'vi' ? 'Nhập tệp .txt' : 'Import .txt'}</span>
                </label>
                <input
                  ref={rawTxtInputRef}
                  id={`${baseId}-raw-txt-file`}
                  type="file"
                  accept=".txt,text/plain"
                  className="sr-only"
                  disabled={isDeskEditingLocked}
                  aria-invalid={rawFileError ? 'true' : 'false'}
                  onFocus={() => setIsRawFileInputFocused(true)}
                  onBlur={() => setIsRawFileInputFocused(false)}
                  onChange={(e) => void handleLoadRawTxtFile(e)}
                  aria-describedby={[
                    isSessionHydrating ? `${baseId}-hydration-notice` : null,
                    showInvalidDestinationAlert
                      ? `${baseId}-invalid-dest-alert`
                      : null,
                    isRawFileReading ? `${baseId}-raw-txt-reading` : null,
                    `${baseId}-raw-txt-micro`,
                    rawFileError ? `${baseId}-raw-txt-err` : null,
                  ]
                    .filter(Boolean)
                    .join(' ')}
                  data-testid="load-raw-txt-input"
                />
                <span id={`${baseId}-raw-txt-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Đọc trực tiếp byte UTF-8 giữ nguyên CRLF và ký tự Unicode tổ hợp.'
                    : 'Reads raw UTF-8 bytes directly preserving exact CRLF and combining marks.'}
                </span>

                {adapterMode === 'fixture' && mode !== 'mock' && (
                  <>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      disabled={isDeskEditingLocked}
                      onClick={handleLoadSyntheticUnicodeFixture}
                      aria-describedby={`${baseId}-sample-unicode-micro`}
                      data-testid="load-unicode-crlf-sample-button"
                    >
                      <IconFileText size={15} />
                      <span>
                        {locale === 'vi'
                          ? 'Mẫu Unicode/CRLF'
                          : 'Unicode/CRLF sample'}
                      </span>
                    </button>
                    <span
                      id={`${baseId}-sample-unicode-micro`}
                      className="sr-only"
                    >
                      {locale === 'vi'
                        ? 'Nạp văn bản mẫu kiểm chứng Unicode NFD, Emoji và CRLF.'
                        : 'Loads synthetic Unicode NFD, Emoji, and CRLF sample text.'}
                    </span>
                  </>
                )}

                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={isDeskEditingLocked}
                  onClick={() => {
                    if (
                      isSessionHydratingRef.current ||
                      !isDestinationValidRef.current ||
                      !activeScopeRef.current
                    ) {
                      return;
                    }
                    draftRevisionRef.current += 1;
                    invalidatePendingFileRead();
                    setRawFileError(null);
                    setAnswerError(null);
                    if (rawTxtInputRef.current) {
                      rawTxtInputRef.current.value = '';
                    }
                    cancelInFlightAttempt({ clearAllResults: true });
                    latestAnswerRef.current = '';
                    setAnswerText('');
                    persistLocalEdit(promptText, '', mode);
                  }}
                  aria-describedby={[
                    showInvalidDestinationAlert
                      ? `${baseId}-invalid-dest-alert`
                      : null,
                    `${baseId}-clear-micro`,
                  ]
                    .filter(Boolean)
                    .join(' ')}
                  data-testid="clear-draft-button"
                >
                  {wCopy.clearDraftBtn}
                </button>
                <span id={`${baseId}-clear-micro`} className="sr-only">
                  {wCopy.clearDraftMicro}
                </span>
              </div>
            </div>

            {/* Inline File Reading / File Read Error Banners */}
            {isRawFileReading && (
              <div
                id={`${baseId}-raw-txt-reading`}
                role="status"
                className="callout-banner callout-banner--info"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  margin: 'var(--space-3) var(--space-4) 0',
                  padding: 'var(--space-2) var(--space-3)',
                  fontSize: 'var(--text-caption)',
                }}
                data-testid="raw-file-reading-status"
              >
                <IconInfo size={16} />
                <span>
                  {locale === 'vi'
                    ? 'Đang đọc tệp .txt... Nút nộp bài sẽ mở ngay khi nạp xong nội dung tệp.'
                    : 'Reading .txt file... Submit will unlock as soon as the file content finishes loading.'}
                </span>
              </div>
            )}

            {rawFileError && (
              <div
                id={`${baseId}-raw-txt-err`}
                role="alert"
                className="field-error"
                style={{ margin: 'var(--space-3) var(--space-4) 0' }}
                data-testid="raw-file-read-error"
              >
                <IconAlert
                  size={16}
                  style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
                />
                <span>{rawFileError}</span>
              </div>
            )}

            {/* Primary Tactile Essay Editor (68ch comfortable measure, Source Serif 4) */}
            <div
              className="essay-paper-body"
              style={{
                paddingBlock: 'var(--space-4)',
                paddingInline: 'min(var(--space-6), 4vw)',
                ...(isDeskEditingLocked
                  ? { backgroundColor: 'var(--bg-disabled)' }
                  : null),
              }}
            >
              <textarea
                ref={answerTextareaRef}
                id={`${baseId}-essay-editor`}
                name="essay_answer"
                lang="en"
                className="writing-sheet"
                style={{ minHeight: 'clamp(13rem, 37dvh, 21rem)' }}
                placeholder={
                  locale === 'vi'
                    ? 'Bắt đầu viết bài luận tiếng Anh của bạn tại đây...'
                    : 'Begin writing your English response here...'
                }
                required
                disabled={isDeskEditingLocked}
                data-hydrating={isSessionHydrating ? 'true' : undefined}
                spellCheck={mode === 'mock' ? false : undefined}
                autoCorrect={mode === 'mock' ? 'off' : undefined}
                autoCapitalize={mode === 'mock' ? 'off' : undefined}
                value={answerText}
                aria-invalid={answerError ? 'true' : 'false'}
                aria-describedby={[
                  isSessionHydrating ? `${baseId}-hydration-notice` : null,
                  showInvalidDestinationAlert
                    ? `${baseId}-invalid-dest-alert`
                    : null,
                  `${baseId}-editor-micro`,
                  answerError ? `${baseId}-editor-err` : null,
                ]
                  .filter(Boolean)
                  .join(' ')}
                onChange={(e) => {
                  if (
                    isSessionHydratingRef.current ||
                    !isDestinationValidRef.current
                  ) {
                    return;
                  }
                  draftRevisionRef.current += 1;
                  invalidatePendingFileRead();
                  setRawFileError(null);
                  const reconciled = reconcileTextareaEditPreservingCrlf(
                    answerText,
                    e.target.value,
                  );
                  latestAnswerRef.current = reconciled;
                  setAnswerText(reconciled);
                  if (answerError && reconciled.trim().length > 0) {
                    setAnswerError(null);
                  }
                  persistLocalEdit(promptText, reconciled, mode);
                }}
                onPaste={(e) => {
                  if (
                    isSessionHydratingRef.current ||
                    !isDestinationValidRef.current
                  ) {
                    e.preventDefault();
                    return;
                  }
                  // Preserve exact \r\n CRLF across both empty and mid-text pastes so 0-based code-point offsets stay exact
                  const rawClip = e.clipboardData?.getData('text/plain');
                  if (rawClip && rawClip.includes('\r\n')) {
                    e.preventDefault();
                    draftRevisionRef.current += 1;
                    invalidatePendingFileRead();
                    setRawFileError(null);
                    const el = e.currentTarget;
                    const selStart = el.selectionStart ?? answerText.length;
                    const selEnd = el.selectionEnd ?? selStart;
                    const nextRaw = spliceRawPastePreservingCrlf(
                      answerText,
                      selStart,
                      selEnd,
                      rawClip,
                    );
                    latestAnswerRef.current = nextRaw;
                    setAnswerText(nextRaw);
                    if (answerError && nextRaw.trim().length > 0) {
                      setAnswerError(null);
                    }
                    persistLocalEdit(promptText, nextRaw, mode);
                  }
                }}
                data-testid="essay-editor-textarea"
              />
            </div>

            {/* Validation & Network Submission Alerts */}
            {answerError && (
              <div
                id={`${baseId}-editor-err`}
                role="alert"
                className="field-error"
                style={{ margin: '0 var(--space-4) var(--space-3)' }}
                data-testid="essay-validation-error"
              >
                <IconAlert
                  size={16}
                  style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
                />
                <span>{answerError}</span>
              </div>
            )}

            {submitError && (
              <div
                className={
                  submitError.category === 'rate_limited'
                    ? 'callout-banner callout-banner--warning stack-xs'
                    : 'callout-banner callout-banner--danger stack-xs'
                }
                style={{ margin: '0 var(--space-4) var(--space-3)' }}
                role="alert"
                data-testid="submission-error-banner"
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 'var(--space-2)',
                  }}
                >
                  <IconAlert
                    size={18}
                    style={{ flexShrink: 0, marginBlockStart: '0.125rem' }}
                  />
                  <div className="stack-xs">
                    <strong>
                      {locale === 'vi'
                        ? 'Chưa thể hoàn tất gửi bài:'
                        : 'Submission could not be completed:'}{' '}
                      <code>[{submitError.code}]</code>
                    </strong>
                    <p>{localizeApiErrorMessage(submitError, locale)}</p>
                    {submitError.retryAfterSeconds !== null && (
                      <small style={{ color: 'inherit' }}>
                        Retry-After:{' '}
                        <strong className="tabular-readout">
                          {submitError.retryAfterSeconds}s
                        </strong>
                      </small>
                    )}
                    <small style={{ color: 'inherit' }}>
                      {locale === 'vi'
                        ? 'Bài viết của bạn vẫn được giữ nguyên trên thiết bị. Bạn có thể bấm gửi lại an toàn mà không lo tạo bản nộp trùng.'
                        : 'Your essay remains safely preserved on this device. You can retry safely without creating duplicate submissions.'}
                    </small>
                  </div>
                </div>
              </div>
            )}

            {/* Clean Bottom Submission Dock */}
            <div
              className="essay-submit-dock"
              style={{
                padding: 'var(--space-2) min(var(--space-4), 3.5vw)',
                minInlineSize: 0,
              }}
            >
              <label
                htmlFor={`${baseId}-cloud-consent`}
                style={{
                  display: 'inline-flex',
                  alignItems: 'flex-start',
                  gap: 'var(--space-2)',
                  flex: '1 1 12rem',
                  minInlineSize: 0,
                  maxInlineSize: '100%',
                  cursor: isDeskEditingLocked ? 'not-allowed' : 'pointer',
                  fontSize: 'var(--text-caption)',
                  lineHeight: 1.45,
                  color: isDeskEditingLocked
                    ? 'var(--fg-disabled)'
                    : 'var(--fg-secondary)',
                }}
              >
                <input
                  id={`${baseId}-cloud-consent`}
                  name="cloud_text_consent"
                  type="checkbox"
                  style={{ marginBlockStart: '0.125rem' }}
                  disabled={isDeskEditingLocked}
                  checked={cloudConsent}
                  onChange={(e) => setDefaultCloudConsent(e.target.checked)}
                  aria-describedby={`${baseId}-consent-micro`}
                  data-testid="cloud-consent-checkbox"
                />
                <span>{wCopy.consentLabel}</span>
              </label>
              <span id={`${baseId}-consent-micro`} className="sr-only">
                {wCopy.consentMicro}
              </span>

              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  marginInlineStart: 'auto',
                  minInlineSize: 0,
                  maxInlineSize: '100%',
                }}
              >
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={
                    isDeskEditingLocked ||
                    isRawFileReading ||
                    isCurrentDraftSubmitting ||
                    (mode === 'mock' && isMockBlockedByCapability) ||
                    isTaskCapabilityUnavailable ||
                    isTaskInitialGatePending
                  }
                  aria-describedby={[
                    isSessionHydrating ? `${baseId}-hydration-notice` : null,
                    showInvalidDestinationAlert
                      ? `${baseId}-invalid-dest-alert`
                      : null,
                    isRawFileReading ? `${baseId}-raw-txt-reading` : null,
                    isCurrentDraftSubmitting ? `${baseId}-submit-busy` : null,
                    `${baseId}-submit-micro`,
                  ]
                    .filter(Boolean)
                    .join(' ')}
                  data-testid="submit-essay-button"
                >
                  {isRawFileReading
                    ? locale === 'vi'
                      ? 'Đang đọc tệp .txt...'
                      : 'Reading .txt file...'
                    : isCurrentDraftSubmitting
                      ? wCopy.submittingBtn
                      : wCopy.submitBtn}
                </button>
                <span id={`${baseId}-submit-micro`} className="sr-only">
                  {wCopy.submitMicro}
                </span>
              </div>

              {isCurrentDraftSubmitting && (
                <p
                  id={`${baseId}-submit-busy`}
                  role="status"
                  className="field-hint"
                  style={{ flex: '1 1 100%' }}
                  data-testid="submit-busy-reason"
                >
                  {locale === 'vi'
                    ? 'Nút nộp bài tạm khóa trong khi đang gửi phiên bản này lên máy chủ để tránh tạo bản nộp trùng. Bạn vẫn có thể chỉnh sửa văn bản nếu muốn nộp phiên bản mới.'
                    : 'Submit is locked while this version is being sent to prevent duplicate submissions. You can continue editing the text if you wish to submit a revised version.'}
                </p>
              )}
            </div>
          </div>
        </div>
      </form>

      {/* Calm Job Progress Card (compacts to a slim 1-line confirmation strip once succeeded + assessment mounted) */}
      {boundAttempt?.job &&
        (boundAttempt.job.state === 'succeeded' && boundAttempt.assessment ? (
          <section
            className="callout-banner callout-banner--success"
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 'var(--space-2) var(--space-3)',
              padding: 'var(--space-2) min(var(--space-3), 3.5vw)',
              fontSize: 'var(--text-caption)',
              minInlineSize: 0,
            }}
            aria-label={copy.job.heading}
            data-testid="job-status-tracker"
          >
            <p
              role="status"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                margin: 0,
                minInlineSize: 0,
              }}
              data-testid="job-state-label"
            >
              <IconCheck size={16} />
              <strong>{copy.job.succeeded}</strong>
            </p>
            <small
              className="tabular-nums"
              style={{ color: 'inherit', fontSize: 'var(--text-micro)' }}
            >
              Job: <code>{boundAttempt.job.job_id}</code>
            </small>
          </section>
        ) : (
          <section
            className={jobBannerClassName}
            aria-labelledby={`${baseId}-job-heading`}
            data-testid="job-status-tracker"
          >
            <div className="row-between">
              <h2 id={`${baseId}-job-heading`}>{copy.job.heading}</h2>
              <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                {[
                  {
                    step: 1,
                    label:
                      locale === 'vi' ? '1. Đã nhận bài' : '1. Submission saved',
                  },
                  {
                    step: 2,
                    label:
                      locale === 'vi'
                        ? '2. Phân tích 4 tiêu chí'
                        : '2. Analyzing 4 criteria',
                  },
                  {
                    step: 3,
                    label:
                      locale === 'vi'
                        ? '3. Đối chiếu trích dẫn'
                        : '3. Verifying quotes',
                  },
                ].map((item) => (
                  <span
                    key={item.step}
                    className={
                      activeJobStep >= item.step
                        ? 'status-badge status-badge--spruce'
                        : 'status-badge status-badge--neutral'
                    }
                  >
                    {item.label}
                  </span>
                ))}
              </div>
            </div>

            <p role="status" data-testid="job-state-label">
              <strong>{copy.job[boundAttempt.job.state]}</strong>
              {boundAttempt.job.reason_code
                ? ` (reason: ${boundAttempt.job.reason_code})`
                : ''}
            </p>

            {boundAttempt.parkedHold && (
              <p
                className="field-hint"
                style={{ color: 'inherit' }}
                data-testid="job-parked-config-hold-note"
              >
                {locale === 'vi'
                  ? 'Đã dừng tự động hỏi lặp (parked hold): máy chủ chưa đủ khóa model hoặc dữ liệu hiệu chuẩn cho giao thức này (không tự suy đoán giờ mở lại).'
                  : 'Active polling is parked: server model credentials or calibration artifacts are currently unavailable for this protocol (no reset timestamp is fabricated).'}
              </p>
            )}

            <div className="row-between">
              <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                {boundAttempt.job.state === 'deferred' && (
                  <>
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={handleDeliberateDeferredRetry}
                      aria-describedby={`${baseId}-job-micro`}
                      data-testid="retry-deferred-job-button"
                    >
                      <IconRefresh size={16} />
                      <span>{copy.job.manualRetryDeferredBtn}</span>
                    </button>
                    <span id={`${baseId}-job-micro`} className="sr-only">
                      {copy.job.jobMicro}
                    </span>
                  </>
                )}

                {(boundAttempt.job.state === 'queued' ||
                  boundAttempt.job.state === 'processing') && (
                  <>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() =>
                        pollControllerRef.current?.triggerManualCheck()
                      }
                      aria-describedby={`${baseId}-job-poll-micro`}
                      data-testid="manual-poll-job-button"
                    >
                      <IconRefresh size={15} />
                      <span>{copy.job.manualPollBtn}</span>
                    </button>
                    <span id={`${baseId}-job-poll-micro`} className="sr-only">
                      {copy.job.jobMicro}
                    </span>
                  </>
                )}
              </div>

              <small
                className="tabular-nums"
                style={{ color: 'var(--fg-muted)', fontSize: 'var(--text-micro)' }}
              >
                Job: <code>{boundAttempt.job.job_id}</code> · Assessment:{' '}
                <code>{boundAttempt.job.assessment_id}</code>
              </small>
            </div>
          </section>
        ))}

      {/* Materialized Assessment Critique Sheet */}
      {boundAttempt?.assessment && (
        <AssessmentCritiqueSheet
          originalText={boundAttempt.context.rawAnswer}
          assessment={boundAttempt.assessment}
        />
      )}
    </div>
  );
}
