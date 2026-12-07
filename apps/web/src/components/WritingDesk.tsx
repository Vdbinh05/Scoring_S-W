'use client';

import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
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
  DraftFileReadCoordinator,
  type DraftSaveStatus,
  type DraftScope,
  GUEST_STORAGE_ACTOR_ID,
  ScopedDraftAutosaveScheduler,
  computeStableElapsedSeconds,
  countWritingWords,
  formatMinutesSeconds,
} from '@/lib/draft-idempotency';
import {
  localizeApiErrorMessage,
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
} from '@/lib/i18n';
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

  const [moduleKind, setModuleKind] = useState<'academic' | 'general'>('academic');
  const [taskKind, setTaskKind] = useState<'task1' | 'task2'>(
    fixedTask ?? 'task2',
  );
  const [mode, setMode] = useState<PracticeMode>(initialMode ?? 'daily');

  const matchingPrompts = useMemo(
    () =>
      SYNTHETIC_QUESTION_BANK.filter(
        (p) =>
          p.skill === 'writing' &&
          p.task === taskKind &&
          (fixedTask ? true : p.module === moduleKind),
      ),
    [fixedTask, moduleKind, taskKind],
  );

  const [rawSelectedPromptId, setSelectedPromptId] = useState<string>(
    matchingPrompts[0]?.id ?? 'wt2-urban-transit-01',
  );

  const selectedPromptId = useMemo(
    () =>
      matchingPrompts.some((p) => p.id === rawSelectedPromptId)
        ? rawSelectedPromptId
        : (matchingPrompts[0]?.id ?? rawSelectedPromptId),
    [matchingPrompts, rawSelectedPromptId],
  );

  const activeBankItem = useMemo(
    () =>
      SYNTHETIC_QUESTION_BANK.find((p) => p.id === selectedPromptId) ??
      SYNTHETIC_QUESTION_BANK[0],
    [selectedPromptId],
  );

  const activeUserId = session?.user.user_id ?? GUEST_STORAGE_ACTOR_ID;
  const draftScope = useMemo<DraftScope>(
    () => ({
      userId: activeUserId,
      skill: 'writing' as const,
      task: taskKind,
      promptId: selectedPromptId,
    }),
    [activeUserId, selectedPromptId, taskKind],
  );

  const autosaveScheduler = useMemo(
    () => new ScopedDraftAutosaveScheduler({ store: draftStore }),
    [draftStore],
  );
  const fileReadCoordinator = useMemo(
    () => new DraftFileReadCoordinator(),
    [],
  );

  const [promptText, setPromptText] = useState<string>(activeBankItem.promptEn);
  const [answerText, setAnswerText] = useState<string>('');
  const latestPromptRef = useRef<string>(activeBankItem.promptEn);
  latestPromptRef.current = promptText;
  const latestAnswerRef = useRef<string>('');
  latestAnswerRef.current = answerText;
  const modeRef = useRef<PracticeMode>(mode);
  modeRef.current = mode;
  const pendingRawFileLoadRef = useRef<Promise<string | null> | null>(null);
  const rawTxtInputRef = useRef<HTMLInputElement | null>(null);
  const [submittedAnswerSnapshot, setSubmittedAnswerSnapshot] =
    useState<string>('');
  const [draftStatus, setDraftStatus] = useState<DraftSaveStatus>('unsaved');

  const [startedAtMs, setStartedAtMs] = useState<number>(() => Date.now());
  const [elapsedBeforePauseMs, setElapsedBeforePauseMs] = useState<number>(0);
  const [timerRunning, setTimerRunning] = useState<boolean>(true);
  const [nowTickMs, setNowTickMs] = useState<number>(() => Date.now());

  const [chartInfo, setChartInfo] = useState<ChartInspectionResult | null>(null);

  const [answerError, setAnswerError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<ClassifiedApiError | null>(null);
  const [inFlightSubmission, setInFlightSubmission] =
    useState<InFlightSubmissionState | null>(null);
  const [activeAttempt, setActiveAttempt] = useState<ActiveAttemptState | null>(
    null,
  );

  const invalidatePendingFileRead = useCallback(() => {
    fileReadCoordinator.invalidate();
    pendingRawFileLoadRef.current = null;
  }, [fileReadCoordinator]);

  const answerTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const preHydrationEditRef = useRef<{
    task: 'task1' | 'task2';
    promptId: string;
    promptText: string;
    answerText: string;
    mode: PracticeMode;
  } | null>(null);
  const hasCompletedInitialHydrationRef = useRef<boolean>(false);
  const lastHydratedScopeKeyRef = useRef<string>('');
  const pendingAuthExpiryErrorRef = useRef<ClassifiedApiError | null>(null);
  const submitGenerationRef = useRef<number>(0);
  const activeSubmitGenRef = useRef<number>(0);
  const sessionResetEpochRef = useRef<number>(0);
  const sessionLoadingRef = useRef<boolean>(sessionLoading);
  sessionLoadingRef.current = sessionLoading;
  const activeScopeRef = useRef<DraftScope>(draftScope);
  activeScopeRef.current = draftScope;
  const activeUserIdRef = useRef<string>(activeUserId);
  activeUserIdRef.current = activeUserId;
  const localeRef = useRef(locale);
  localeRef.current = locale;

  const matchesCurrentDeskContext = useCallback(
    (ctx: BoundAssessmentContext): boolean => {
      const cur = activeScopeRef.current;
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

  // Cancel active polls, timers, file reads, and in-flight submit promises on logout/session reset and unmount
  useEffect(() => {
    fileReadCoordinator.mount();
    const unsub = subscribeSessionReset((event) => {
      sessionResetEpochRef.current += 1;
      invalidatePendingFileRead();
      lastHydratedScopeKeyRef.current = '';
      preHydrationEditRef.current = null;
      submitGenerationRef.current += 1;
      activeSubmitGenRef.current = 0;
      setInFlightSubmission(null);
      pollControllerRef.current?.cancelActive();
      autosaveScheduler.cancelAll();
      setActiveAttempt(null);
      setAnswerError(null);

      if (event.kind === 'unauthorized') {
        if (activeScopeRef.current.userId !== GUEST_STORAGE_ACTOR_ID) {
          draftStore.markUnsyncedOnRetryableFailure(activeScopeRef.current);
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
      fileReadCoordinator.unmount();
      pendingRawFileLoadRef.current = null;
      sessionResetEpochRef.current += 1;
      pendingAuthExpiryErrorRef.current = null;
      preHydrationEditRef.current = null;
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

  // Hydrate user+prompt isolated draft once initial auth hydration settles or whenever user/task/prompt scope changes,
  // without wiping active results on a same-user background refreshSession()!
  useEffect(() => {
    let urlModeOverride: PracticeMode | null = null;
    if (typeof window !== 'undefined') {
      const qs = new URLSearchParams(window.location.search);
      const qMode = qs.get('mode');
      if (qMode === 'daily' || qMode === 'advanced' || qMode === 'mock') {
        urlModeOverride = qMode;
      }
      const qScenario = qs.get('fixture_scenario');
      if (
        adapterMode === 'fixture' &&
        qScenario &&
        fixtureEngine?.getScenario() !== qScenario
      ) {
        setFixtureScenario(qScenario as Parameters<typeof setFixtureScenario>[0]);
      }
    }

    if (sessionLoading && !hasCompletedInitialHydrationRef.current) {
      if (urlModeOverride) {
        setMode(urlModeOverride);
      }
      const pending = preHydrationEditRef.current;
      if (
        !pending ||
        pending.task !== draftScope.task ||
        pending.promptId !== draftScope.promptId
      ) {
        setPromptText(activeBankItem.promptEn);
        setAnswerText('');
        setDraftStatus('unsaved');
      }
      return;
    }

    if (sessionLoading && hasCompletedInitialHydrationRef.current) {
      // Background re-check (e.g. fixture scenario switch): wait for session check to settle before deciding if scope changed
      return;
    }

    hasCompletedInitialHydrationRef.current = true;
    const scopeKey = `${draftScope.userId}::${draftScope.task}::${draftScope.promptId}`;
    if (lastHydratedScopeKeyRef.current === scopeKey) {
      return;
    }
    lastHydratedScopeKeyRef.current = scopeKey;
    invalidatePendingFileRead();

    const preservedAuthExpiryError = pendingAuthExpiryErrorRef.current;
    pendingAuthExpiryErrorRef.current = null;

    submitGenerationRef.current += 1;
    activeSubmitGenRef.current = 0;
    setInFlightSubmission(null);
    pollControllerRef.current?.cancelActive();
    autosaveScheduler.cancelAll();
    setActiveAttempt(null);
    setAnswerError(null);
    setSubmitError(preservedAuthExpiryError);
    setChartInfo(null);
    setSubmittedAnswerSnapshot('');

    const pendingPreHydration = preHydrationEditRef.current;
    preHydrationEditRef.current = null;
    if (
      pendingPreHydration &&
      pendingPreHydration.task === draftScope.task &&
      pendingPreHydration.promptId === draftScope.promptId
    ) {
      const effectiveMode = urlModeOverride ?? pendingPreHydration.mode;
      const nextStatus: DraftSaveStatus =
        pendingPreHydration.answerText.length === 0 ? 'unsaved' : 'saved_local';
      setPromptText(pendingPreHydration.promptText);
      setAnswerText(pendingPreHydration.answerText);
      setMode(effectiveMode);
      setDraftStatus(nextStatus);
      autosaveScheduler.saveImmediate(draftScope, {
        mode: effectiveMode,
        module: moduleKind,
        promptText: pendingPreHydration.promptText,
        answerText: pendingPreHydration.answerText,
        status: nextStatus,
      });
      return;
    }

    const saved = draftStore.loadDraft(draftScope);
    if (saved) {
      setPromptText(saved.promptText);
      setAnswerText(saved.answerText);
      setMode(urlModeOverride ?? saved.mode);
      setDraftStatus(saved.answerText.length === 0 ? 'unsaved' : saved.status);
      setStartedAtMs(saved.startedAtMs);
      setElapsedBeforePauseMs(saved.elapsedBeforePauseMs);
      return;
    }

    setPromptText(activeBankItem.promptEn);
    setAnswerText('');
    if (urlModeOverride) {
      setMode(urlModeOverride);
    }
    setDraftStatus('unsaved');
    setStartedAtMs(Date.now());
    setElapsedBeforePauseMs(0);
  }, [
    activeBankItem.promptEn,
    adapterMode,
    autosaveScheduler,
    draftScope,
    draftStore,
    fixtureEngine,
    invalidatePendingFileRead,
    moduleKind,
    sessionLoading,
    setFixtureScenario,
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
      if (sessionLoading && !hasCompletedInitialHydrationRef.current) {
        // Hold pre-hydration edits in memory without polluting guest localStorage before /auth/me settles
        preHydrationEditRef.current = {
          task: taskKind,
          promptId: selectedPromptId,
          promptText: nextPrompt,
          answerText: nextAnswer,
          mode: nextMode,
        };
        setDraftStatus(nextAnswer.length === 0 ? 'unsaved' : 'saved_local');
        return;
      }
      if (nextAnswer.length === 0) {
        // L-01 & FE-005: Cancel any in-flight poll/attempt & persist empty cleared draft immediately!
        cancelInFlightAttempt({ clearAllResults: true });
        setDraftStatus('unsaved');
        setSubmittedAnswerSnapshot('');
        autosaveScheduler.saveImmediate(draftScope, {
          mode: nextMode,
          module: moduleKind,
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
      const existing = draftStore.loadDraft(draftScope);
      const hasPriorSubmission =
        draftStatus === 'submitted' ||
        draftStatus === 'unsynced' ||
        Boolean(existing?.submissionId);
      const nextStatus: DraftSaveStatus =
        hasPriorSubmission && nextAnswer !== submittedAnswerSnapshot
          ? 'unsynced'
          : 'saved_local';
      setDraftStatus(nextStatus);
      autosaveScheduler.saveImmediate(draftScope, {
        mode: nextMode,
        module: moduleKind,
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
      draftScope,
      draftStatus,
      draftStore,
      elapsedBeforePauseMs,
      moduleKind,
      selectedPromptId,
      sessionLoading,
      startedAtMs,
      submittedAnswerSnapshot,
      taskKind,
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

  const cloudConsent = sessionLoading ? false : defaultCloudConsent;
  const currentScopeKey = `${draftScope.userId}::${draftScope.task}::${draftScope.promptId}`;
  const isCurrentDraftSubmitting =
    inFlightSubmission !== null &&
    inFlightSubmission.scopeKey === currentScopeKey &&
    inFlightSubmission.mode === mode &&
    inFlightSubmission.promptText === promptText &&
    inFlightSubmission.answerText === answerText &&
    inFlightSubmission.cloudConsent === cloudConsent &&
    inFlightSubmission.locale === locale;

  // Render-time guard: never allow even 1 frame of Essay A / User A result to show in Essay B / User B!
  const boundAttempt =
    activeAttempt &&
    activeAttempt.context.sessionUserId === activeUserId &&
    activeAttempt.context.task === taskKind &&
    activeAttempt.context.promptId === selectedPromptId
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
    const file = e.target.files?.[0];
    if (!file) return;
    const token = fileReadCoordinator.beginRead(draftScope);
    cancelInFlightAttempt({ clearAllResults: true });

    const loadPromise = (async (): Promise<string | null> => {
      let rawBuffer: ArrayBuffer;
      try {
        rawBuffer = await file.arrayBuffer();
      } catch {
        return null;
      }
      if (!fileReadCoordinator.isCurrent(token, activeScopeRef.current)) {
        return null;
      }
      fileReadCoordinator.invalidate();
      cancelInFlightAttempt({ clearAllResults: true });
      const exactText = new TextDecoder('utf-8').decode(rawBuffer);
      latestAnswerRef.current = exactText;
      setAnswerText(exactText);
      persistLocalEdit(latestPromptRef.current, exactText, modeRef.current);
      announcePolite(
        localeRef.current === 'vi'
          ? 'Đã nạp nguyên văn tệp văn bản (giữ nguyên ký tự Unicode và CRLF).'
          : 'Loaded verbatim text file preserving exact Unicode and CRLF sequences.',
      );
      return exactText;
    })();

    pendingRawFileLoadRef.current = loadPromise;
    try {
      await loadPromise;
    } finally {
      if (pendingRawFileLoadRef.current === loadPromise) {
        pendingRawFileLoadRef.current = null;
      }
    }
  };

  const handleLoadSyntheticUnicodeFixture = () => {
    invalidatePendingFileRead();
    cancelInFlightAttempt({ clearAllResults: true });
    const rawPrompt =
      '[synthetic_input; not an accuracy measurement]\r\nMany planners argue that sustainable urban transit and bilingual civic education are vital for modern cities. Discuss this view and give your opinion.';
    const rawEssay =
      'Label: synthetic_input; not an accuracy measurement 🌍🚀\r\n\r\nIn rapidly modernizing societies such as Vie\u0323\u0302t Nam, investing in sustainable urban transit reduces commuter fatigue while cutting particulate pollution.\r\nFurthermore, cultivating ky\u0303 na\u0306ng tu\u031B duy pha\u0309n bie\u0323\u0302n in schools helps citizens evaluate municipal infrastructure budgets objectively 📊.\r\n\r\nCritics claim rail projects cost too much upfront; however, sustainable urban transit lowers household transport spending over decades and strengthens social mobility across metropolitan regions.';
    setPromptText(rawPrompt);
    setAnswerText(rawEssay);
    persistLocalEdit(rawPrompt, rawEssay, mode);
  };

  const handleSubmitEssay = async (e: React.FormEvent) => {
    e.preventDefault();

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

    let resolvedAnswer = answerText;
    if (pendingRawFileLoadRef.current) {
      const pendingLoaded = await pendingRawFileLoadRef.current;
      if (pendingLoaded !== null) {
        resolvedAnswer = pendingLoaded;
      }
    } else if (resolvedAnswer.length === 0 && latestAnswerRef.current.length > 0) {
      resolvedAnswer = latestAnswerRef.current;
    }

    if (resolvedAnswer.trim().length === 0) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng nhập nội dung bài viết trước khi nộp.'
          : 'Please enter your essay response before submitting.';
      setAnswerError(msg);
      answerTextareaRef.current?.focus();
      announceAssertive(msg);
      return;
    }

    setAnswerError(null);
    setSubmitError(null);

    const submitScope: DraftScope = { ...draftScope };
    const submitTask = taskKind;
    const submitMode = mode;
    const rawSubmittedPrompt = latestPromptRef.current;
    const rawSubmittedAnswer = resolvedAnswer;
    const effectiveConsent = sessionLoading ? false : defaultCloudConsent;
    const missingChartEvidence =
      submitTask === 'task1' &&
      moduleKind === 'academic' &&
      (!chartInfo || !chartInfo.readable);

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
      locale,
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

    const isStillActiveSubmitContext = () =>
      mySubmitGen === submitGenerationRef.current &&
      activeUserIdRef.current === submitScope.userId &&
      activeScopeRef.current.task === submitScope.task &&
      activeScopeRef.current.promptId === submitScope.promptId;

    setInFlightSubmission({
      gen: mySubmitGen,
      scopeKey: `${submitScope.userId}::${submitScope.task}::${submitScope.promptId}`,
      mode: submitMode,
      promptText: rawSubmittedPrompt,
      answerText: rawSubmittedAnswer,
      cloudConsent: effectiveConsent,
      locale,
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
            const subRes = await apiClient.createSubmission(
              wireSubmissionReq,
              intent.submissionKey,
            );
            if (!isStillActiveSubmitContext()) return;

            if (!subRes.ok) {
              setSubmitError(subRes.error);
              draftStore.markUnsyncedOnRetryableFailure(submitScope);
              setDraftStatus('unsynced');
              announceAssertive(localizeApiErrorMessage(subRes.error, locale));
              return;
            }

            submissionId = subRes.data.submission_id;
            idempotency.recordSubmissionAccepted(
              submitScope,
              submissionId,
              activeIntentHash,
            );
          }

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
                localizeApiErrorMessage(freshSubRes.error, locale),
              );
              return;
            }
            submissionId = freshSubRes.data.submission_id;
            idempotency.recordSubmissionAccepted(
              submitScope,
              submissionId,
              activeIntentHash,
            );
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
            announceAssertive(localizeApiErrorMessage(assRes.error, locale));
            return;
          }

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
          setInFlightSubmission((prev) =>
            prev?.gen === mySubmitGen ? null : prev,
          );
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
    taskKind === 'task1' &&
    moduleKind === 'academic' &&
    (!chartInfo || !chartInfo.readable);

  return (
    <div className="stack-lg">
      <header className="stack-sm">
        <h1>{fixedTask ? wCopy.pageTitleTask2 : wCopy.pageTitleFull}</h1>
        <p data-testid="single-task-scope-banner">{wCopy.singleTaskScopeNotice}</p>
      </header>

      <form onSubmit={(e) => void handleSubmitEssay(e)} noValidate className="stack-md">
        {!fixedTask && (
          <div className="row-wrap">
            <fieldset
              className="control-fieldset"
              aria-describedby={`${baseId}-module-micro`}
            >
              <legend>
                {locale === 'vi' ? 'Hình thức thi (Module)' : 'IELTS Module'}
              </legend>
              <div className="choice-row">
                <label className="choice-item">
                  <input
                    type="radio"
                    name="writing_module"
                    value="academic"
                    checked={moduleKind === 'academic'}
                    onChange={() => {
                      invalidatePendingFileRead();
                      setModuleKind('academic');
                    }}
                    aria-describedby={`${baseId}-module-micro`}
                  />
                  <span>Academic</span>
                </label>
                <label className="choice-item">
                  <input
                    type="radio"
                    name="writing_module"
                    value="general"
                    checked={moduleKind === 'general'}
                    onChange={() => {
                      invalidatePendingFileRead();
                      setModuleKind('general');
                    }}
                    aria-describedby={`${baseId}-module-micro`}
                  />
                  <span>General Training</span>
                </label>
              </div>
              <span id={`${baseId}-module-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Academic Task 1 yêu cầu mô tả biểu đồ/quy trình; General Task 1 viết thư tình huống.'
                  : 'Academic Task 1 summarizes visual data; General Training Task 1 writes a situational letter.'}
              </span>
            </fieldset>

            <fieldset
              className="control-fieldset"
              aria-describedby={`${baseId}-task-micro`}
            >
              <legend>
                {locale === 'vi' ? 'Chọn phần bài viết (Task)' : 'Select Task'}
              </legend>
              <div className="choice-row">
                <label className="choice-item">
                  <input
                    type="radio"
                    name="writing_task"
                    value="task1"
                    checked={taskKind === 'task1'}
                    onChange={() => {
                      invalidatePendingFileRead();
                      setTaskKind('task1');
                    }}
                    aria-describedby={`${baseId}-task-micro`}
                    data-testid="radio-task1"
                  />
                  <span>Task 1 (TA, CC, LR, GRA)</span>
                </label>
                <label className="choice-item">
                  <input
                    type="radio"
                    name="writing_task"
                    value="task2"
                    checked={taskKind === 'task2'}
                    onChange={() => {
                      invalidatePendingFileRead();
                      setTaskKind('task2');
                    }}
                    aria-describedby={`${baseId}-task-micro`}
                    data-testid="radio-task2"
                  />
                  <span>Task 2 (TR, CC, LR, GRA)</span>
                </label>
              </div>
              <span id={`${baseId}-task-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Task 1 chấm Task Achievement (TA, tối thiểu 150 từ); Task 2 chấm Task Response (TR, tối thiểu 250 từ).'
                  : 'Task 1 evaluates Task Achievement (150+ words); Task 2 evaluates Task Response (250+ words).'}
              </span>
            </fieldset>
          </div>
        )}

        <fieldset
          className="control-fieldset"
          aria-describedby={`${baseId}-mode-micro`}
        >
          <legend>{wCopy.modeLegend}</legend>
          <div className="choice-row">
            <label className="choice-item">
              <input
                type="radio"
                name="practice_mode"
                value="daily"
                checked={mode === 'daily'}
                onChange={() => {
                  invalidatePendingFileRead();
                  setMode('daily');
                  persistLocalEdit(promptText, answerText, 'daily');
                }}
                aria-describedby={`${baseId}-mode-micro`}
                data-testid="mode-radio-daily"
              />
              <span>{wCopy.modeDaily}</span>
            </label>
            <label className="choice-item">
              <input
                type="radio"
                name="practice_mode"
                value="advanced"
                checked={mode === 'advanced'}
                onChange={() => {
                  invalidatePendingFileRead();
                  setMode('advanced');
                  persistLocalEdit(promptText, answerText, 'advanced');
                }}
                aria-describedby={`${baseId}-mode-micro`}
                data-testid="mode-radio-advanced"
              />
              <span>{wCopy.modeAdvanced}</span>
            </label>
            <label className="choice-item">
              <input
                type="radio"
                name="practice_mode"
                value="mock"
                checked={mode === 'mock'}
                disabled={isMockBlockedByCapability}
                onChange={() => {
                  if (isMockBlockedByCapability) return;
                  invalidatePendingFileRead();
                  setMode('mock');
                  persistLocalEdit(promptText, answerText, 'mock');
                }}
                aria-describedby={`${baseId}-mode-micro`}
                data-testid="mode-radio-mock"
              />
              <span>{wCopy.modeMock}</span>
            </label>
          </div>
          <span id={`${baseId}-mode-micro`} className="microtext">
            {wCopy.modeMicrotext}
          </span>
        </fieldset>

        {showMockBlockedAlert && (
          <div
            className="callout-box"
            role="alert"
            data-testid="mock-capability-blocked-alert"
          >
            <strong>
              {locale === 'vi'
                ? `Chế độ Mock chưa sẵn sàng (${taskFeature?.status === 'ready' ? 'mock_closed' : (taskFeature?.status ?? 'unavailable')}): `
                : `Mock mode not ready (${taskFeature?.status === 'ready' ? 'mock_closed' : (taskFeature?.status ?? 'unavailable')}): `}
            </strong>
            {taskFeature?.reason ??
              (locale === 'vi'
                ? 'Theo hợp đồng sw-api-v1, tính năng ở trạng thái experimental hoặc unavailable không được mở chấm Mock.'
                : 'Per sw-api-v1, experimental or unavailable capabilities cannot run as Mock-ready.')}
          </div>
        )}

        {isTaskCapabilityUnavailable && (
          <div
            className="callout-box"
            role="status"
            data-testid="task-capability-blocked-alert"
          >
            <strong>
              {locale === 'vi'
                ? `Chấm trực tuyến ${taskKind.toUpperCase()} đang tạm khóa (${taskFeature?.status ?? 'unavailable'}): `
                : `Live scoring for ${taskKind.toUpperCase()} is currently gated (${taskFeature?.status ?? 'unavailable'}): `}
            </strong>
            {taskFeature?.reason ??
              (locale === 'vi'
                ? 'Bạn vẫn có thể luyện viết, đếm từ, bấm giờ và lưu bản nháp cục bộ trên thiết bị.'
                : 'You can continue local writing practice, word counting, timing, and local draft saving.')}
          </div>
        )}

        <div className="field-group">
          <label htmlFor={`${baseId}-prompt-select`} className="field-label">
            {wCopy.promptSelectLabel}
          </label>
          <select
            id={`${baseId}-prompt-select`}
            name="prompt_id"
            value={selectedPromptId}
            onChange={(e) => {
              invalidatePendingFileRead();
              setSelectedPromptId(e.target.value);
            }}
            aria-describedby={`${baseId}-prompt-select-micro`}
            data-testid="prompt-select"
          >
            {matchingPrompts.map((p) => (
              <option key={p.id} value={p.id}>
                {locale === 'vi' ? p.titleVi : p.titleEn} ({p.sourceLabel})
              </option>
            ))}
          </select>
          <span id={`${baseId}-prompt-select-micro`} className="microtext">
            {wCopy.promptSelectMicro}
          </span>
        </div>

        <div className="field-group">
          <label htmlFor={`${baseId}-prompt-text`} className="field-label">
            {wCopy.customPromptLabel}
          </label>
          <textarea
            id={`${baseId}-prompt-text`}
            name="prompt_text"
            lang="en"
            rows={4}
            value={promptText}
            aria-invalid="false"
            aria-describedby={`${baseId}-prompt-text-micro`}
            onChange={(e) => {
              invalidatePendingFileRead();
              const reconciledPrompt = reconcileTextareaEditPreservingCrlf(
                promptText,
                e.target.value,
              );
              setPromptText(reconciledPrompt);
              persistLocalEdit(reconciledPrompt, answerText, mode);
            }}
            data-testid="prompt-textarea"
          />
          <span id={`${baseId}-prompt-text-micro`} className="microtext">
            {wCopy.customPromptMicro}
          </span>
        </div>

        {/* Practice guidance is strictly hidden in Mock mode */}
        {mode !== 'mock' && (
          <div className="surface-box" data-testid="practice-guidance-box">
            <strong>
              {locale === 'vi' ? 'Gợi ý luyện tập:' : 'Practice guidance:'}
            </strong>{' '}
            {locale === 'vi'
              ? activeBankItem.guidanceVi
              : activeBankItem.guidanceEn}
          </div>
        )}

        {/* Academic Task 1 Chart/Visual Upload + Unreadable/Missing Evidence Check */}
        {taskKind === 'task1' && (
          <div className="surface-box stack-md" data-testid="task1-chart-section">
            <div className="field-group">
              <label htmlFor={`${baseId}-chart-file`} className="field-label">
                {locale === 'vi'
                  ? 'Tải lên biểu đồ / hình ảnh đề bài Task 1 (PNG, JPEG, WebP)'
                  : 'Upload Task 1 chart or diagram image (PNG, JPEG, WebP)'}
              </label>
              <input
                id={`${baseId}-chart-file`}
                name="task1_chart_image"
                type="file"
                accept="image/png,image/jpeg,image/webp"
                aria-invalid={
                  chartInfo && !chartInfo.readable ? 'true' : 'false'
                }
                aria-describedby={`${baseId}-chart-micro`}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (!f) {
                    setChartInfo(null);
                    return;
                  }
                  void inspectUploadedChartImage(f, locale).then((res) => {
                    setChartInfo(res);
                    if (!res.readable && res.warningReason) {
                      announceAssertive(res.warningReason);
                    }
                  });
                }}
                data-testid="task1-chart-upload"
              />
              <span id={`${baseId}-chart-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Hệ thống kiểm tra độ rõ của ảnh biểu đồ ngay trên trình duyệt trước khi đối chiếu Task Achievement.'
                  : 'Checks chart legibility locally so unreadable or blank images are flagged before scoring.'}
              </span>
            </div>

            {showTask1MissingChartNotice && (
              <div
                className="callout-box"
                role="status"
                data-testid="task1-unreadable-chart-warning"
              >
                <strong>
                  {locale === 'vi'
                    ? 'Cảnh báo thiếu bằng chứng biểu đồ (Missing/Unreadable Visual Evidence): '
                    : 'Missing or Unreadable Chart Evidence Warning: '}
                </strong>
                {chartInfo?.warningReason ??
                  (locale === 'vi'
                    ? 'Bạn chưa đính kèm ảnh biểu đồ rõ nét cho Academic Task 1. Nhận xét Task Achievement sẽ ghi rõ giới hạn thiếu dữ liệu gốc.'
                    : 'No readable chart image is attached for Academic Task 1. Task Achievement will note missing visual source evidence.')}
              </div>
            )}
          </div>
        )}

        {/* Word count, elapsed timer, and distinct autosave status bar */}
        <div
          className="surface-box row-wrap"
          style={{ justifyContent: 'space-between', alignItems: 'center' }}
        >
          <div className="row-wrap">
            <div>
              <span>{wCopy.wordCountLabel}: </span>
              <strong className="tabular-readout" data-testid="essay-word-count">
                {wordCount}
              </strong>
            </div>
            <div>
              <span>{wCopy.timerLabel}: </span>
              <strong className="tabular-readout" data-testid="essay-timer-readout">
                {formatMinutesSeconds(elapsedSeconds)}
              </strong>
            </div>
            <div role="status" data-testid="draft-save-status">
              <span>{locale === 'vi' ? 'Bản nháp:' : 'Draft state:'} </span>
              <strong>{copy.draftStatus[draftStatus]}</strong>
            </div>
          </div>

          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              onClick={handlePauseResumeTimer}
              aria-describedby={`${baseId}-timer-micro`}
              data-testid="timer-toggle-button"
            >
              {timerRunning ? wCopy.pauseTimerBtn : wCopy.resumeTimerBtn}
            </button>
            <span id={`${baseId}-timer-micro`} className="microtext">
              {wCopy.timerMicro}
            </span>
          </div>
        </div>

        <div className="field-group">
          <label htmlFor={`${baseId}-essay-editor`} className="field-label">
            {wCopy.editorLabel} *
          </label>
          <textarea
            ref={answerTextareaRef}
            id={`${baseId}-essay-editor`}
            name="essay_answer"
            className="writing-sheet"
            required
            value={answerText}
            aria-invalid={answerError ? 'true' : 'false'}
            aria-describedby={
              answerError
                ? `${baseId}-editor-micro ${baseId}-editor-err`
                : `${baseId}-editor-micro`
            }
            onChange={(e) => {
              invalidatePendingFileRead();
              const reconciled = reconcileTextareaEditPreservingCrlf(
                answerText,
                e.target.value,
              );
              setAnswerText(reconciled);
              if (answerError && reconciled.trim().length > 0) {
                setAnswerError(null);
              }
              persistLocalEdit(promptText, reconciled, mode);
            }}
            onPaste={(e) => {
              // Preserve exact \r\n CRLF across both empty and mid-text pastes so 0-based code-point offsets stay exact
              const rawClip = e.clipboardData?.getData('text/plain');
              if (rawClip && rawClip.includes('\r\n')) {
                e.preventDefault();
                invalidatePendingFileRead();
                const el = e.currentTarget;
                const selStart = el.selectionStart ?? answerText.length;
                const selEnd = el.selectionEnd ?? selStart;
                const nextRaw = spliceRawPastePreservingCrlf(
                  answerText,
                  selStart,
                  selEnd,
                  rawClip,
                );
                setAnswerText(nextRaw);
                if (answerError && nextRaw.trim().length > 0) {
                  setAnswerError(null);
                }
                persistLocalEdit(promptText, nextRaw, mode);
              }
            }}
            data-testid="essay-editor-textarea"
          />
          <span id={`${baseId}-editor-micro`} className="microtext">
            {wCopy.editorMicro}
          </span>
          {answerError && (
            <span
              id={`${baseId}-editor-err`}
              className="field-error"
              data-testid="essay-validation-error"
            >
              {answerError}
            </span>
          )}
        </div>

        <div className="row-wrap">
          <div className="field-group" style={{ flex: '1 1 18rem' }}>
            <label htmlFor={`${baseId}-raw-txt-file`} className="field-label">
              {locale === 'vi'
                ? 'Hoặc nạp tệp .txt nguyên bản (giữ nguyên CRLF / Unicode tổ hợp)'
                : 'Or load raw .txt file (preserves exact CRLF and combining marks)'}
            </label>
            <input
              ref={rawTxtInputRef}
              id={`${baseId}-raw-txt-file`}
              type="file"
              accept=".txt,text/plain"
              onChange={(e) => void handleLoadRawTxtFile(e)}
              aria-describedby={`${baseId}-raw-txt-micro`}
              data-testid="load-raw-txt-input"
            />
            <span id={`${baseId}-raw-txt-micro`} className="microtext">
              {locale === 'vi'
                ? 'Đọc trực tiếp byte UTF-8 không qua chuẩn hóa dòng của trình duyệt.'
                : 'Reads raw UTF-8 bytes directly without browser textarea newline conversion.'}
            </span>
          </div>

          {adapterMode === 'fixture' && mode !== 'mock' && (
            <div className="stack-sm" style={{ flex: '1 1 16rem' }}>
              <button
                type="button"
                className="btn"
                onClick={handleLoadSyntheticUnicodeFixture}
                aria-describedby={`${baseId}-sample-unicode-micro`}
                data-testid="load-unicode-crlf-sample-button"
              >
                {locale === 'vi'
                  ? 'Nạp mẫu kiểm thử Unicode NFD + Emoji + CRLF'
                  : 'Load Synthetic Unicode NFD + Emoji + CRLF Sample'}
              </button>
              <span id={`${baseId}-sample-unicode-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Dữ liệu synthetic từ hợp đồng sw-api-v1 để kiểm chứng độ chính xác offset ký tự.'
                  : 'Synthetic sw-api-v1 test vector for verifying 0-based Unicode code-point offsets.'}
              </span>
            </div>
          )}
        </div>

        <div className="field-group">
          <label className="choice-item" htmlFor={`${baseId}-cloud-consent`}>
            <input
              id={`${baseId}-cloud-consent`}
              name="cloud_text_consent"
              type="checkbox"
              disabled={sessionLoading}
              checked={cloudConsent}
              onChange={(e) => setDefaultCloudConsent(e.target.checked)}
              aria-describedby={`${baseId}-consent-micro`}
              data-testid="cloud-consent-checkbox"
            />
            <span>{wCopy.consentLabel}</span>
          </label>
          <span id={`${baseId}-consent-micro`} className="microtext">
            {wCopy.consentMicro}
          </span>
        </div>

        {submitError && (
          <div
            className="callout-box stack-sm"
            role="alert"
            data-testid="submission-error-banner"
          >
            <strong>
              {locale === 'vi'
                ? 'Chưa thể hoàn tất gửi bài:'
                : 'Submission could not be completed:'}{' '}
              [{submitError.code}]
            </strong>
            <p>{localizeApiErrorMessage(submitError, locale)}</p>
            {submitError.retryAfterSeconds !== null && (
              <small>
                Retry-After:{' '}
                <strong className="tabular-readout">
                  {submitError.retryAfterSeconds}s
                </strong>
              </small>
            )}
            <small>
              {locale === 'vi'
                ? 'Bài viết của bạn vẫn được giữ nguyên trên thiết bị. Khi bấm nộp lại, hệ thống tái sử dụng đúng khóa Idempotency-Key để không tạo bản ghi trùng.'
                : 'Your essay remains safely preserved locally. Retrying reuses the exact same Idempotency-Key so duplicate jobs are never created.'}
            </small>
          </div>
        )}

        <div className="row-wrap">
          <div className="stack-sm">
            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                sessionLoading ||
                isCurrentDraftSubmitting ||
                (mode === 'mock' && isMockBlockedByCapability) ||
                isTaskCapabilityUnavailable ||
                isTaskInitialGatePending
              }
              aria-describedby={
                isCurrentDraftSubmitting
                  ? `${baseId}-submit-busy ${baseId}-submit-micro`
                  : `${baseId}-submit-micro`
              }
              data-testid="submit-essay-button"
            >
              {isCurrentDraftSubmitting ? wCopy.submittingBtn : wCopy.submitBtn}
            </button>
            {isCurrentDraftSubmitting && (
              <span
                id={`${baseId}-submit-busy`}
                role="status"
                className="microtext"
                data-testid="submit-busy-reason"
              >
                {locale === 'vi'
                  ? 'Nút nộp bài tạm khóa trong khi đang gửi phiên bản này lên máy chủ để tránh tạo bản nộp trùng. Bạn vẫn có thể chỉnh sửa văn bản nếu muốn nộp phiên bản mới.'
                  : 'Submit is locked while this version is being sent to prevent duplicate submissions. You can continue editing the text if you wish to submit a revised version.'}
              </span>
            )}
            <span id={`${baseId}-submit-micro`} className="microtext">
              {wCopy.submitMicro}
            </span>
          </div>

          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              onClick={() => {
                invalidatePendingFileRead();
                if (rawTxtInputRef.current) {
                  rawTxtInputRef.current.value = '';
                }
                cancelInFlightAttempt({ clearAllResults: true });
                latestAnswerRef.current = '';
                setAnswerText('');
                persistLocalEdit(promptText, '', mode);
              }}
              aria-describedby={`${baseId}-clear-micro`}
              data-testid="clear-draft-button"
            >
              {wCopy.clearDraftBtn}
            </button>
            <span id={`${baseId}-clear-micro`} className="microtext">
              {wCopy.clearDraftMicro}
            </span>
          </div>
        </div>
      </form>

      {/* Job Status Tracker */}
      {boundAttempt?.job && (
        <section
          className="surface-box stack-md"
          aria-labelledby={`${baseId}-job-heading`}
          data-testid="job-status-tracker"
        >
          <h2 id={`${baseId}-job-heading`}>{copy.job.heading}</h2>
          <p role="status" data-testid="job-state-label">
            <strong>{copy.job[boundAttempt.job.state]}</strong>
            {boundAttempt.job.reason_code
              ? ` (reason: ${boundAttempt.job.reason_code})`
              : ''}
          </p>
          <small>
            Job ID: <code>{boundAttempt.job.job_id}</code> | Assessment ID:{' '}
            <code>{boundAttempt.job.assessment_id}</code>
          </small>

          {boundAttempt.parkedHold && (
            <small data-testid="job-parked-config-hold-note">
              {locale === 'vi'
                ? 'Đã dừng tự động hỏi lặp (parked hold): máy chủ chưa đủ khóa model hoặc artifact hiệu chuẩn cho giao thức này (không tự suy đoán giờ mở lại).'
                : 'Active polling is parked: backend credentials or calibration artifacts are currently unavailable for this protocol (no reset timestamp is fabricated).'}
            </small>
          )}

          {boundAttempt.job.state === 'deferred' && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleDeliberateDeferredRetry}
                aria-describedby={`${baseId}-job-micro`}
                data-testid="retry-deferred-job-button"
              >
                {copy.job.manualRetryDeferredBtn}
              </button>
              <span id={`${baseId}-job-micro`} className="microtext">
                {copy.job.jobMicro}
              </span>
            </div>
          )}

          {(boundAttempt.job.state === 'queued' ||
            boundAttempt.job.state === 'processing') && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={() => pollControllerRef.current?.triggerManualCheck()}
                aria-describedby={`${baseId}-job-poll-micro`}
                data-testid="manual-poll-job-button"
              >
                {copy.job.manualPollBtn}
              </button>
              <span id={`${baseId}-job-poll-micro`} className="microtext">
                {copy.job.jobMicro}
              </span>
            </div>
          )}
        </section>
      )}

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
