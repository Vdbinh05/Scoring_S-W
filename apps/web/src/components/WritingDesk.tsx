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
  type AssessmentResponse,
  type ClassifiedApiError,
  type JobStatusResponse,
  type PracticeMode,
  findFeatureCapability,
  isFeatureMockReady,
  resolveSubmissionProviderId,
  shouldAutoPollJob,
} from '@/lib/contracts';
import {
  type DraftSaveStatus,
  computeStableElapsedSeconds,
  countWritingWords,
  formatMinutesSeconds,
} from '@/lib/draft-idempotency';
import {
  localizeApiErrorMessage,
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
} from '@/lib/i18n';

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
    capabilities,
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

  const [selectedPromptId, setSelectedPromptId] = useState<string>(
    matchingPrompts[0]?.id ?? 'wt2-urban-transit-01',
  );

  useEffect(() => {
    if (
      matchingPrompts.length > 0 &&
      !matchingPrompts.some((p) => p.id === selectedPromptId)
    ) {
      setSelectedPromptId(matchingPrompts[0].id);
    }
  }, [matchingPrompts, selectedPromptId]);

  const activeBankItem = useMemo(
    () =>
      SYNTHETIC_QUESTION_BANK.find((p) => p.id === selectedPromptId) ??
      SYNTHETIC_QUESTION_BANK[0],
    [selectedPromptId],
  );

  const activeUserId = session?.user.user_id ?? 'guest_device_only';
  const draftScope = useMemo(
    () => ({
      userId: activeUserId,
      skill: 'writing' as const,
      task: taskKind,
      promptId: selectedPromptId,
    }),
    [activeUserId, selectedPromptId, taskKind],
  );

  const [promptText, setPromptText] = useState<string>(activeBankItem.promptEn);
  const [answerText, setAnswerText] = useState<string>('');
  const [submittedAnswerSnapshot, setSubmittedAnswerSnapshot] =
    useState<string>('');
  const [draftStatus, setDraftStatus] = useState<DraftSaveStatus>('unsaved');

  const [startedAtMs, setStartedAtMs] = useState<number>(() => Date.now());
  const [elapsedBeforePauseMs, setElapsedBeforePauseMs] = useState<number>(0);
  const [timerRunning, setTimerRunning] = useState<boolean>(true);
  const [nowTickMs, setNowTickMs] = useState<number>(() => Date.now());

  const [cloudConsent, setCloudConsent] = useState<boolean>(true);
  const [chartInfo, setChartInfo] = useState<ChartInspectionResult | null>(null);

  const [answerError, setAnswerError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<ClassifiedApiError | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);

  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null);
  const [assessment, setAssessment] = useState<AssessmentResponse | null>(null);

  const answerTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const missingChartAtSubmitRef = useRef<boolean>(false);
  const prevScopeRef = useRef<{ userId: string; task: string; promptId: string } | null>(
    null,
  );
  const latestDraftValuesRef = useRef<{
    promptText: string;
    answerText: string;
    mode: PracticeMode;
  }>({ promptText, answerText, mode });
  latestDraftValuesRef.current = { promptText, answerText, mode };

  // Hydrate user+prompt isolated draft whenever user or prompt changes,
  // honoring ?mode=mock|daily|advanced and ?fixture_scenario=... query params!
  useEffect(() => {
    let urlModeOverride: PracticeMode | null = null;
    if (typeof window !== 'undefined') {
      const qs = new URLSearchParams(window.location.search);
      const qMode = qs.get('mode');
      if (qMode === 'daily' || qMode === 'advanced' || qMode === 'mock') {
        urlModeOverride = qMode;
      }
      const qScenario = qs.get('fixture_scenario');
      if (adapterMode === 'fixture' && qScenario) {
        setFixtureScenario(qScenario as Parameters<typeof setFixtureScenario>[0]);
      }
    }

    const prev = prevScopeRef.current;
    prevScopeRef.current = draftScope;

    const saved = draftStore.loadDraft(draftScope);
    if (saved) {
      setPromptText(saved.promptText);
      setAnswerText(saved.answerText);
      setMode(urlModeOverride ?? saved.mode);
      setDraftStatus(saved.status);
      setStartedAtMs(saved.startedAtMs);
      setElapsedBeforePauseMs(saved.elapsedBeforePauseMs);
      setAnswerError(null);
      setSubmitError(null);
      setActiveJob(null);
      setAssessment(null);
      setChartInfo(null);
      return;
    }

    const isInitialBootstrapPromotion =
      prev !== null &&
      prev.userId === 'guest_device_only' &&
      draftScope.userId !== 'guest_device_only' &&
      prev.task === draftScope.task &&
      prev.promptId === draftScope.promptId &&
      latestDraftValuesRef.current.answerText.length > 0;

    if (isInitialBootstrapPromotion) {
      const migrated = latestDraftValuesRef.current;
      const effectiveMode = urlModeOverride ?? migrated.mode;
      draftStore.wipeOnLogout('guest_device_only');
      draftStore.saveDraft(draftScope, {
        mode: effectiveMode,
        module: moduleKind,
        promptText: migrated.promptText,
        answerText: migrated.answerText,
        status: 'saved_local',
      });
      setMode(effectiveMode);
      setDraftStatus('saved_local');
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
    setAnswerError(null);
    setSubmitError(null);
    setActiveJob(null);
    setAssessment(null);
    setChartInfo(null);
  }, [
    activeBankItem.promptEn,
    adapterMode,
    draftScope,
    draftStore,
    moduleKind,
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

  const persistLocalEdit = useCallback(
    (nextPrompt: string, nextAnswer: string, nextMode: PracticeMode) => {
      if (nextAnswer.length === 0) {
        setDraftStatus('unsaved');
        return;
      }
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
      draftStore.saveDraft(draftScope, {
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
      draftScope,
      draftStatus,
      draftStore,
      elapsedBeforePauseMs,
      moduleKind,
      startedAtMs,
      submittedAnswerSnapshot,
    ],
  );

  // Job auto-polling: runs ONLY for 'queued' or 'processing'; halts immediately on 'deferred'!
  const pollJobOnce = useCallback(
    async (jobId: string, submittedRawText: string) => {
      const jobRes = await apiClient.getJobStatus(jobId);
      if (!jobRes.ok) {
        setSubmitError(jobRes.error);
        draftStore.markUnsyncedOnRetryableFailure(draftScope);
        setDraftStatus('unsynced');
        announceAssertive(localizeApiErrorMessage(jobRes.error, locale));
        return;
      }

      setActiveJob(jobRes.data);

      if (jobRes.data.state === 'deferred') {
        announceAssertive(copy.job.deferred);
        return;
      }

      if (jobRes.data.state === 'succeeded') {
        const assRes = await apiClient.getAssessmentResult(
          jobRes.data.assessment_id,
        );
        if (assRes.ok) {
          let materialized = assRes.data;
          if (missingChartAtSubmitRef.current) {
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
            materialized = {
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
          setAssessment(materialized);
          setSubmittedAnswerSnapshot(submittedRawText);
          if (session) {
            draftStore.appendUserHistory(session.user.user_id, {
              assessmentId: materialized.assessment_id,
              submissionId: materialized.submission_id,
              jobId: jobRes.data.job_id,
              skill: 'writing',
              task: taskKind,
              mode,
              protocol: materialized.versions.protocol ?? `writing-${mode}`,
              promptTitle:
                locale === 'vi'
                  ? activeBankItem.titleVi
                  : activeBankItem.titleEn,
              rawPrompt: promptText,
              rawAnswer: submittedRawText,
              overallEstimate: materialized.overall_estimate,
              quality: materialized.quality,
              createdAtIso: new Date().toISOString(),
            });
          }
          announcePolite(copy.job.succeeded);
        } else if (assRes.error.category !== 'result_not_ready') {
          setSubmitError(assRes.error);
        }
      }
    },
    [
      activeBankItem.titleEn,
      activeBankItem.titleVi,
      announceAssertive,
      announcePolite,
      apiClient,
      copy.job.deferred,
      copy.job.succeeded,
      draftScope,
      draftStore,
      locale,
      mode,
      promptText,
      session,
      taskKind,
    ],
  );

  useEffect(() => {
    if (!activeJob || !shouldAutoPollJob(activeJob.state)) {
      return;
    }
    const timer = setTimeout(() => {
      void pollJobOnce(
        activeJob.job_id,
        submittedAnswerSnapshot || answerText,
      );
    }, 350);
    return () => clearTimeout(timer);
  }, [activeJob, answerText, pollJobOnce, submittedAnswerSnapshot]);

  const featureId =
    taskKind === 'task1' ? 'writing.task1.scoring' : 'writing.task2.scoring';
  const taskFeature = findFeatureCapability(
    capabilities,
    featureId,
    'writing',
    taskKind,
  );
  const mockReady = isFeatureMockReady(taskFeature);
  const isMockBlockedByCapability = capabilities !== null && !mockReady;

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
    const rawBuffer = await file.arrayBuffer();
    const exactText = new TextDecoder('utf-8').decode(rawBuffer);
    setAnswerText(exactText);
    persistLocalEdit(promptText, exactText, mode);
    announcePolite(
      locale === 'vi'
        ? 'Đã nạp nguyên văn tệp văn bản (giữ nguyên ký tự Unicode và CRLF).'
        : 'Loaded verbatim text file preserving exact Unicode and CRLF sequences.',
    );
  };

  const handleLoadSyntheticUnicodeFixture = () => {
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

    if (answerText.trim().length === 0) {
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
    missingChartAtSubmitRef.current =
      taskKind === 'task1' &&
      moduleKind === 'academic' &&
      (!chartInfo || !chartInfo.readable);

    await idempotency.runSingleFlight(draftScope, async () => {
      setIsSubmitting(true);
      try {
        const rawSubmittedAnswer = answerText;
        setSubmittedAnswerSnapshot(rawSubmittedAnswer);
        const resolvedProviderId = resolveSubmissionProviderId({
          adapterMode,
          cloudConsent,
          capabilities,
        });
        const providerForIntent =
          resolvedProviderId ?? (cloudConsent ? 'auto_cloud' : 'auto_local');

        let intent = idempotency.getOrMintIntent(draftScope, {
          mode,
          prompt: promptText,
          answer: rawSubmittedAnswer,
          providerId: providerForIntent,
        });
        const hadCachedSubId = Boolean(intent.submissionId);

        let submissionId = intent.submissionId;
        if (!submissionId) {
          const subRes = await apiClient.createSubmission(
            {
              skill: 'writing',
              task: taskKind,
              mode,
              prompt: promptText,
              answer: rawSubmittedAnswer,
              consent: { cloud_text: cloudConsent },
              provider_id: resolvedProviderId,
              locale,
            },
            intent.submissionKey,
          );

          if (!subRes.ok) {
            setSubmitError(subRes.error);
            draftStore.markUnsyncedOnRetryableFailure(draftScope);
            setDraftStatus('unsynced');
            announceAssertive(localizeApiErrorMessage(subRes.error, locale));
            return;
          }

          submissionId = subRes.data.submission_id;
          idempotency.recordSubmissionAccepted(draftScope, submissionId);
        }

        let assRes = await apiClient.createAssessment(
          { submission_id: submissionId },
          intent.assessmentKey,
        );

        // FE-QA-002: If cached submissionId became stale (404 not_found after reload / server reset),
        // invalidate stale intent once and cleanly re-create submission + assessment.
        if (!assRes.ok && assRes.error.category === 'not_found' && hadCachedSubId) {
          idempotency.invalidateIntent(draftScope);
          intent = idempotency.getOrMintIntent(draftScope, {
            mode,
            prompt: promptText,
            answer: rawSubmittedAnswer,
            providerId: providerForIntent,
          });
          const freshSubRes = await apiClient.createSubmission(
            {
              skill: 'writing',
              task: taskKind,
              mode,
              prompt: promptText,
              answer: rawSubmittedAnswer,
              consent: { cloud_text: cloudConsent },
              provider_id: resolvedProviderId,
              locale,
            },
            intent.submissionKey,
          );
          if (!freshSubRes.ok) {
            setSubmitError(freshSubRes.error);
            draftStore.markUnsyncedOnRetryableFailure(draftScope);
            setDraftStatus('unsynced');
            announceAssertive(localizeApiErrorMessage(freshSubRes.error, locale));
            return;
          }
          submissionId = freshSubRes.data.submission_id;
          idempotency.recordSubmissionAccepted(draftScope, submissionId);
          assRes = await apiClient.createAssessment(
            { submission_id: submissionId },
            intent.assessmentKey,
          );
        }

        if (!assRes.ok) {
          setSubmitError(assRes.error);
          draftStore.markUnsyncedOnRetryableFailure(draftScope);
          setDraftStatus('unsynced');
          announceAssertive(localizeApiErrorMessage(assRes.error, locale));
          return;
        }

        idempotency.recordAssessmentAccepted(draftScope, {
          assessmentId: assRes.data.assessment_id,
          jobId: assRes.data.job_id,
        });
        draftStore.markSubmitted(draftScope, {
          submissionId,
          assessmentId: assRes.data.assessment_id,
          jobId: assRes.data.job_id,
        });
        setDraftStatus('submitted');
        setAssessment(null);

        // Immediately inspect initial job status
        await pollJobOnce(assRes.data.job_id, rawSubmittedAnswer);
      } finally {
        setIsSubmitting(false);
      }
    });
  };

  const handleDeliberateDeferredRetry = async () => {
    if (!activeJob) return;
    if (fixtureEngine) {
      const retryRes = fixtureEngine.retryDeferredJob(activeJob.job_id);
      if (retryRes.ok) {
        setActiveJob(retryRes.data);
        if (retryRes.data.state === 'succeeded') {
          await pollJobOnce(
            retryRes.data.job_id,
            submittedAnswerSnapshot || answerText,
          );
        }
      } else {
        setSubmitError(retryRes.error);
      }
      return;
    }
    await pollJobOnce(activeJob.job_id, submittedAnswerSnapshot || answerText);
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
                    onChange={() => setModuleKind('academic')}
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
                    onChange={() => setModuleKind('general')}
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
                    onChange={() => setTaskKind('task1')}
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
                    onChange={() => setTaskKind('task2')}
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

        {isMockBlockedByCapability && (
          <div
            className="callout-box"
            role="alert"
            data-testid="mock-capability-blocked-alert"
          >
            <strong>
              {locale === 'vi'
                ? `Chế độ Mock chưa sẵn sàng (${taskFeature?.status ?? 'unavailable'}): `
                : `Mock mode not ready (${taskFeature?.status ?? 'unavailable'}): `}
            </strong>
            {taskFeature?.reason ??
              (locale === 'vi'
                ? 'Theo hợp đồng sw-api-v1, tính năng ở trạng thái experimental hoặc unavailable không được mở chấm Mock.'
                : 'Per sw-api-v1, experimental or unavailable capabilities cannot run as Mock-ready.')}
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
            onChange={(e) => setSelectedPromptId(e.target.value)}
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
            rows={4}
            value={promptText}
            aria-invalid="false"
            aria-describedby={`${baseId}-prompt-text-micro`}
            onChange={(e) => {
              setPromptText(e.target.value);
              persistLocalEdit(e.target.value, answerText, mode);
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
              const val = e.target.value;
              setAnswerText(val);
              if (answerError && val.trim().length > 0) {
                setAnswerError(null);
              }
              persistLocalEdit(promptText, val, mode);
            }}
            onPaste={(e) => {
              // Preserve exact \r\n CRLF if pasting into an empty editor so CRLF test vectors stay verbatim in state
              const rawClip = e.clipboardData?.getData('text/plain');
              if (rawClip && rawClip.includes('\r\n') && answerText.length === 0) {
                e.preventDefault();
                setAnswerText(rawClip);
                if (answerError) setAnswerError(null);
                persistLocalEdit(promptText, rawClip, mode);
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
              checked={cloudConsent}
              onChange={(e) => setCloudConsent(e.target.checked)}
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
                isSubmitting || (mode === 'mock' && isMockBlockedByCapability)
              }
              aria-describedby={`${baseId}-submit-micro`}
              data-testid="submit-essay-button"
            >
              {isSubmitting ? wCopy.submittingBtn : wCopy.submitBtn}
            </button>
            <span id={`${baseId}-submit-micro`} className="microtext">
              {wCopy.submitMicro}
            </span>
          </div>

          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              onClick={() => {
                setAnswerText('');
                setDraftStatus('unsaved');
                draftStore.saveDraft(draftScope, {
                  mode,
                  module: moduleKind,
                  promptText,
                  answerText: '',
                  status: 'unsaved',
                });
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
      {activeJob && (
        <section
          className="surface-box stack-md"
          aria-labelledby={`${baseId}-job-heading`}
          data-testid="job-status-tracker"
        >
          <h2 id={`${baseId}-job-heading`}>{copy.job.heading}</h2>
          <p role="status" data-testid="job-state-label">
            <strong>{copy.job[activeJob.state]}</strong>
            {activeJob.reason_code ? ` (reason: ${activeJob.reason_code})` : ''}
          </p>
          <small>
            Job ID: <code>{activeJob.job_id}</code> | Assessment ID:{' '}
            <code>{activeJob.assessment_id}</code>
          </small>

          {activeJob.state === 'deferred' && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleDeliberateDeferredRetry()}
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

          {(activeJob.state === 'queued' || activeJob.state === 'processing') && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={() =>
                  void pollJobOnce(
                    activeJob.job_id,
                    submittedAnswerSnapshot || answerText,
                  )
                }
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
      {assessment && (
        <AssessmentCritiqueSheet
          originalText={submittedAnswerSnapshot || answerText}
          assessment={assessment}
        />
      )}
    </div>
  );
}
