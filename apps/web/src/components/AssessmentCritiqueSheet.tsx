'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import {
  DisputeDialog,
  type DisputeDialogTarget,
} from '@/components/DisputeDialog';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconBank,
  IconCheck,
  IconInfo,
  IconQuote,
  IconRefresh,
} from '@/components/StudioIcons';
import {
  type AssessmentQuality,
  type AssessmentResponse,
  type AudioEvidence,
  type CriterionCode,
  type CriterionEvaluation,
  type LimitationItem,
  type TextEvidence,
} from '@/lib/contracts';
import { UI_COPY } from '@/lib/i18n';
import { segmentSubmissionWithEvidence } from '@/lib/unicode-evidence';

const CRITERION_NAMES: Record<
  CriterionCode,
  { en: string; vi: string; shortEn: string; shortVi: string }
> = {
  TR: {
    en: 'Task Response (TR)',
    vi: 'Đáp ứng yêu cầu đề bài (TR)',
    shortEn: 'Task Response',
    shortVi: 'Đáp ứng đề',
  },
  TA: {
    en: 'Task Achievement (TA)',
    vi: 'Hoàn thành yêu cầu mô tả (TA)',
    shortEn: 'Task Achievement',
    shortVi: 'Mô tả dữ liệu',
  },
  CC: {
    en: 'Coherence and Cohesion (CC)',
    vi: 'Mạch lạc và liên kết (CC)',
    shortEn: 'Coherence',
    shortVi: 'Mạch lạc',
  },
  LR: {
    en: 'Lexical Resource (LR)',
    vi: 'Vốn từ vựng và kết hợp từ (LR)',
    shortEn: 'Lexical Resource',
    shortVi: 'Từ vựng',
  },
  GRA: {
    en: 'Grammatical Range and Accuracy (GRA)',
    vi: 'Đa dạng và chính xác ngữ pháp (GRA)',
    shortEn: 'Grammar',
    shortVi: 'Ngữ pháp',
  },
  FC: {
    en: 'Fluency and Coherence (FC)',
    vi: 'Độ trôi chảy và mạch nói (FC)',
    shortEn: 'Fluency',
    shortVi: 'Trôi chảy',
  },
  P: {
    en: 'Pronunciation (P)',
    vi: 'Phát âm âm thanh (P)',
    shortEn: 'Pronunciation',
    shortVi: 'Phát âm',
  },
};

const QUALITY_META: Record<
  AssessmentQuality,
  { badgeClass: string; labelVi: string; labelEn: string }
> = {
  provisional: {
    badgeClass: 'status-badge status-badge--provisional',
    labelVi: 'Ước lượng sơ bộ',
    labelEn: 'Provisional estimate',
  },
  calibrated: {
    badgeClass: 'status-badge status-badge--calibrated',
    labelVi: 'Đã hiệu chuẩn',
    labelEn: 'Calibrated',
  },
  incomplete: {
    badgeClass: 'status-badge status-badge--incomplete',
    labelVi: 'Chưa đủ dữ liệu',
    labelEn: 'Incomplete inputs',
  },
  needs_human_review: {
    badgeClass: 'status-badge status-badge--review',
    labelVi: 'Cần giáo viên xem lại',
    labelEn: 'Tutor review advised',
  },
};

const LIMITATION_LABELS: Record<string, { vi: string; en: string }> = {
  single_task_scope_only: {
    vi: 'Phạm vi 1 bài lẻ',
    en: 'Single-task scope',
  },
  synthetic_fixture_non_examiner: {
    vi: 'Bản xem trước mô phỏng',
    en: 'Preview simulation',
  },
  single_speaking_practice_scope: {
    vi: 'Phạm vi lượt nói lẻ',
    en: 'Single speaking turn',
  },
  pronunciation_unassessed_without_audio_provider: {
    vi: 'Chưa chấm Phát âm âm thanh',
    en: 'Acoustic Pronunciation unscored',
  },
  missing_visual_chart_evidence: {
    vi: 'Thiếu ảnh biểu đồ rõ nét',
    en: 'Chart image required',
  },
  human_review_recommended: {
    vi: 'Khuyến nghị giáo viên xem lại',
    en: 'Tutor review advised',
  },
};

function formatLimitationLabel(code: string, locale: 'vi' | 'en'): string {
  const mapped = LIMITATION_LABELS[code];
  if (mapped) {
    return locale === 'vi' ? mapped.vi : mapped.en;
  }
  const words = code.replace(/_/g, ' ').trim();
  return words.length > 0
    ? words.charAt(0).toUpperCase() + words.slice(1)
    : code;
}

function formatLimitationMessage(
  lim: LimitationItem,
  locale: 'vi' | 'en',
): string {
  const raw =
    locale === 'vi' && lim.message_vi ? lim.message_vi : lim.message;
  return raw
    .replace(/\boverall_estimate\b/g, 'This single-task estimate')
    .replace(/Ước lượng tổng thể để null/g, 'Điểm tổng hợp được để trống')
    .replace(
      /Overall Speaking estimate is null/g,
      'The overall Speaking estimate is left blank',
    );
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

function scrollElementCalmly(
  el: HTMLElement | null | undefined,
  block: ScrollLogicalPosition = 'nearest',
): void {
  if (!el || typeof el.scrollIntoView !== 'function') return;
  el.scrollIntoView({
    behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    block,
  });
}

export function AssessmentCritiqueSheet({
  originalText,
  assessment,
  audioObjectUrl,
  onPracticeAgain,
  practiceAgainHref,
}: {
  originalText: string;
  assessment: AssessmentResponse;
  audioObjectUrl?: string | null;
  onPracticeAgain?: () => void;
  practiceAgainHref?: string | null;
}) {
  const { locale, announcePolite } = useLab();
  const copy = UI_COPY[locale].result;
  const baseId = useId();

  const [focusedEvidenceId, setFocusedEvidenceId] = useState<string | null>(
    null,
  );
  const [activeCriterionCode, setActiveCriterionCode] =
    useState<CriterionCode | null>(null);
  const [disputeTarget, setDisputeTarget] =
    useState<DisputeDialogTarget | null>(null);

  const markRefs = useRef<Map<string, HTMLElement>>(new Map());
  const criterionCardRefs = useRef<Map<CriterionCode, HTMLElement>>(new Map());
  const verbatimSheetRef = useRef<HTMLDivElement | null>(null);
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

  const isSpeakingAssessment = useMemo(
    () =>
      assessment.criteria.some((c) => c.code === 'FC' || c.code === 'P'),
    [assessment.criteria],
  );

  const textEvidences = useMemo(
    () =>
      assessment.evidence.filter(
        (ev): ev is TextEvidence => ev.kind === 'text',
      ),
    [assessment.evidence],
  );

  const audioEvidences = useMemo(
    () =>
      assessment.evidence.filter(
        (ev): ev is AudioEvidence => ev.kind === 'audio',
      ),
    [assessment.evidence],
  );

  const segmented = useMemo(
    () =>
      segmentSubmissionWithEvidence(
        originalText,
        textEvidences,
        focusedEvidenceId,
      ),
    [focusedEvidenceId, originalText, textEvidences],
  );

  useEffect(() => {
    for (const failure of segmented.failures) {
      console.warn('[IELTS-AI-Lab][evidence-verification-failure]', {
        evidenceId: failure.evidenceId,
        criterion: failure.criterion,
        errorCode: failure.errorCode,
        start: failure.start,
        end: failure.end,
      });
    }
  }, [segmented.failures]);

  // Derive real earned strengths honestly from highest scored (>= 6.5 or top relative) valid criteria
  const earnedStrengths = useMemo(() => {
    const scored = assessment.criteria.filter(
      (c): c is CriterionEvaluation & { band: number } => c.band !== null,
    );
    if (scored.length === 0) {
      return {
        items: [] as Array<CriterionEvaluation & { band: number }>,
        isHighBand: false,
      };
    }
    const sorted = [...scored].sort((a, b) => b.band - a.band);
    const highBand = sorted.filter((c) => c.band >= 6.5);
    if (highBand.length > 0) {
      return { items: highBand.slice(0, 3), isHighBand: true };
    }
    const topScore = sorted[0].band;
    const topRelative = sorted.filter((c) => c.band === topScore).slice(0, 2);
    return { items: topRelative, isHighBand: false };
  }, [assessment.criteria]);

  const handleSelectQuote = (evId: string, criterionCode?: CriterionCode) => {
    setFocusedEvidenceId(evId);
    if (criterionCode) {
      setActiveCriterionCode(criterionCode);
    }
    const el = markRefs.current.get(evId);
    if (el) {
      scrollElementCalmly(el, 'center');
    } else if (verbatimSheetRef.current) {
      scrollElementCalmly(verbatimSheetRef.current, 'nearest');
    }
    announcePolite(
      locale === 'vi'
        ? 'Đã tô sáng đoạn trích nguyên văn trong bài làm gốc.'
        : 'Highlighted verbatim quote in original submission.',
    );
  };

  const handleSelectCriterionTile = (code: CriterionCode) => {
    setActiveCriterionCode(code);
    const firstValidQuote = segmented.validSpans.find(
      (s) => s.criterion === code,
    );
    if (firstValidQuote) {
      setFocusedEvidenceId(firstValidQuote.id);
    }
    const cardEl = criterionCardRefs.current.get(code);
    scrollElementCalmly(cardEl, 'nearest');
    announcePolite(
      locale === 'vi'
        ? `Đã chuyển tới nhận xét tiêu chí ${code}.`
        : `Focused criterion ${code} coaching card.`,
    );
  };

  const handleMarkClick = (evId: string, criteriaList: string[]) => {
    setFocusedEvidenceId(evId);
    const firstCode = criteriaList[0] as CriterionCode | undefined;
    if (firstCode) {
      setActiveCriterionCode(firstCode);
      const cardEl = criterionCardRefs.current.get(firstCode);
      scrollElementCalmly(cardEl, 'nearest');
    }
  };

  const handleSeekAudio = (ev: AudioEvidence) => {
    const player = audioPlayerRef.current;
    if (!player) return;
    player.currentTime = ev.start_ms / 1000;
    void player.play().catch(() => {
      // Autoplay/play rejection handled silently; learner can press native play
    });
  };

  const clearHighlightMicroId = `${baseId}-clear-hl-micro`;
  const practiceAgainMicroId = `${baseId}-practice-again-micro`;
  const openBankMicroId = `${baseId}-open-bank-micro`;
  const subbandStripMicroId = `${baseId}-subband-strip-micro`;

  const practiceAgainBtnLabel = isSpeakingAssessment
    ? locale === 'vi'
      ? 'Luyện nói lại trên bàn học'
      : 'Practice speaking again'
    : copy.practiceAgainBtn;

  const practiceAgainHintLabel = isSpeakingAssessment
    ? locale === 'vi'
      ? 'Quay lại phòng thu để luyện nói lại dựa trên gợi ý của từng tiêu chí.'
      : 'Return to the recording booth to practice again using the criterion suggestions above.'
    : copy.practiceAgainMicro;

  const handlePracticeAgainClick = () => {
    if (onPracticeAgain) {
      onPracticeAgain();
      return;
    }
    if (typeof document !== 'undefined') {
      const deskEditor = document.querySelector<HTMLElement>(
        '[data-testid="essay-editor-textarea"], [data-testid="speaking-transcript-textarea"]',
      );
      if (deskEditor) {
        deskEditor.focus();
        scrollElementCalmly(deskEditor, 'nearest');
      }
    }
  };

  const qualityInfo = QUALITY_META[assessment.quality];

  return (
    <section
      className="stack-md"
      style={{
        scrollMarginTop: '4.5rem',
        minInlineSize: 0,
        maxInlineSize: '100%',
      }}
      aria-labelledby={`${baseId}-result-heading`}
      data-testid="assessment-critique-sheet"
    >
      {/* Step 1: Honest Status & Single-Task Scoped Band Header */}
      <div className="sheet-card stack-md">
        <div className="row-between" style={{ alignItems: 'flex-start' }}>
          <div className="stack-xs" style={{ flex: '1 1 12rem' }}>
            <h2 id={`${baseId}-result-heading`}>{copy.heading}</h2>
            <p
              className="field-hint"
              data-testid="assessment-quality-explanation"
            >
              {copy.qualityExplanations[assessment.quality]}
            </p>
          </div>

          <span className={qualityInfo.badgeClass}>
            {locale === 'vi' ? `${qualityInfo.labelVi} · ` : ''}
            <span data-testid="assessment-quality">{assessment.quality}</span>
          </span>
        </div>

        <div
          className="parchment-card folio-accent-rule stack-sm"
          style={{ padding: 'var(--space-4)' }}
        >
          <span
            style={{
              fontSize: 'var(--text-caption)',
              fontWeight: 600,
              color: 'var(--fg-secondary)',
            }}
          >
            {copy.overallLabel}
          </span>
          {assessment.overall_estimate === null ? (
            <div className="stack-xs">
              <p
                className="tabular-nums"
                style={{
                  fontSize: 'var(--text-heading)',
                  fontWeight: 600,
                  color: 'var(--fg-primary)',
                }}
                data-testid="overall-estimate-value"
              >
                {copy.overallNullBadge}
              </p>
              <p className="field-hint" data-testid="overall-null-explanation">
                {copy.overallNullExplanation}
              </p>
            </div>
          ) : (
            <div className="stack-xs">
              <p
                className="band-hero-number tabular-nums"
                data-testid="overall-estimate-value"
              >
                Band {assessment.overall_estimate.toFixed(1)}
              </p>
              <p className="field-hint" data-testid="overall-scope-explanation">
                {copy.overallNumericExplanation}
              </p>
            </div>
          )}
        </div>

        {/* Interactive 4-Criterion Sub-Band Summary Strip (4-col desktop/tablet, 2x2 on 390/320px mobile, 1-col on 320px@200% zoom) */}
        <div className="stack-xs">
          <span id={subbandStripMicroId} className="sr-only">
            {locale === 'vi'
              ? 'Bấm vào một tiêu chí để tô sáng trích dẫn đầu tiên và cuộn tới thẻ nhận xét tương ứng.'
              : 'Select a criterion tile to highlight its first verified quote and scroll to its coaching card.'}
          </span>
          <div
            className="subband-grid"
            style={{
              gridTemplateColumns:
                'repeat(auto-fit, minmax(min(100%, 7.25rem), 1fr))',
            }}
          >
            {assessment.criteria.map((crit) => {
              const meta = CRITERION_NAMES[crit.code];
              const shortTitle = meta
                ? locale === 'vi'
                  ? meta.shortVi
                  : meta.shortEn
                : crit.code;
              const isSelected = activeCriterionCode === crit.code;
              return (
                <button
                  key={crit.code}
                  type="button"
                  onClick={() => handleSelectCriterionTile(crit.code)}
                  aria-pressed={isSelected}
                  aria-describedby={subbandStripMicroId}
                  className="btn"
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'flex-start',
                    justifyContent: 'space-between',
                    gap: 'var(--space-1)',
                    padding: 'var(--space-2) var(--space-3)',
                    minHeight: '3.375rem',
                    minInlineSize: 0,
                    maxInlineSize: '100%',
                    textAlign: 'start',
                    backgroundColor: isSelected
                      ? 'var(--accent-soft)'
                      : 'var(--bg-parchment)',
                    borderColor: isSelected
                      ? 'var(--accent-primary)'
                      : 'var(--border-control)',
                  }}
                  data-testid={`subband-tile-${crit.code}`}
                >
                  <span
                    style={{
                      fontSize: 'var(--text-micro)',
                      fontWeight: 600,
                      color: isSelected
                        ? 'var(--accent-ink)'
                        : 'var(--fg-muted)',
                      overflowWrap: 'break-word',
                    }}
                  >
                    {crit.code} · {shortTitle}
                  </span>
                  <span
                    className="tabular-nums"
                    style={{
                      fontSize: 'var(--text-subhead)',
                      fontWeight: 700,
                      color:
                        crit.band === null
                          ? 'var(--fg-secondary)'
                          : 'var(--fg-primary)',
                    }}
                  >
                    {crit.band === null
                      ? locale === 'vi'
                        ? 'Chưa chấm'
                        : 'Unscored'
                      : `Band ${crit.band.toFixed(1)}`}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Scope & Capability Limitations (Humanized labels with sr-only code preservation) */}
        {assessment.limitations.length > 0 && (
          <div className="stack-xs">
            <h3
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                fontSize: 'var(--text-caption)',
                color: 'var(--fg-secondary)',
              }}
            >
              <IconInfo size={16} />
              <span>{copy.limitationsHeading}</span>
            </h3>
            <ul
              className="stack-xs"
              style={{
                listStyle: 'none',
                padding: 0,
                fontSize: 'var(--text-caption)',
                color: 'var(--fg-secondary)',
              }}
            >
              {assessment.limitations.map((lim) => (
                <li
                  key={lim.code}
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    alignItems: 'baseline',
                    gap: 'var(--space-2)',
                    minInlineSize: 0,
                  }}
                >
                  <span className="status-badge status-badge--neutral">
                    {formatLimitationLabel(lim.code, locale)}
                  </span>
                  <span className="sr-only">{lim.code}</span>
                  <span style={{ minInlineSize: 0 }}>
                    {formatLimitationMessage(lim, locale)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Quiet technical metadata caption kept mounted & visible for E2E checks */}
        <div
          className="row-between"
          style={{
            paddingBlockStart: 'var(--space-2)',
            borderBlockStart: '1px solid var(--border-hairline)',
            fontSize: 'var(--text-micro)',
            color: 'var(--fg-muted)',
            overflowWrap: 'anywhere',
          }}
        >
          <small
            style={{
              fontSize: 'var(--text-micro)',
              color: 'var(--fg-muted)',
              overflowWrap: 'anywhere',
            }}
            data-testid="assessment-versions"
          >
            {copy.versionsLabel}: rubric={assessment.versions.rubric ?? 'null'}{' '}
            · protocol={assessment.versions.protocol ?? 'null'} · model=
            {assessment.versions.model ?? 'null'} · calibration=
            {assessment.versions.calibration ?? 'null'}
          </small>
          <small
            style={{
              fontSize: 'var(--text-micro)',
              color: 'var(--fg-muted)',
              overflowWrap: 'anywhere',
            }}
          >
            ID: <code>{assessment.assessment_id}</code>
          </small>
        </div>
      </div>

      {/* Deterministic Unicode Quote-Mismatch Guard Alert */}
      {segmented.failures.length > 0 && (
        <div
          className="callout-banner callout-banner--danger stack-sm"
          role="region"
          aria-labelledby={`${baseId}-mismatch-heading`}
          data-testid="evidence-mismatch-alert"
        >
          <div
            className="row-wrap"
            style={{ gap: 'var(--space-2)', alignItems: 'center' }}
          >
            <IconAlert size={18} />
            <h3
              id={`${baseId}-mismatch-heading`}
              style={{ color: 'var(--status-danger-fg)' }}
            >
              {copy.evidenceMismatchAlertTitle}
            </h3>
          </div>
          <p style={{ fontSize: 'var(--text-body)' }}>
            {copy.evidenceMismatchAlertBody}
          </p>
          <ul
            className="stack-sm"
            style={{ listStyle: 'none', padding: 0, margin: 0 }}
          >
            {segmented.failures.map((f) => {
              const failBtnMicroId = `${baseId}-fail-micro-${f.evidenceId}`;
              return (
                <li
                  key={f.evidenceId}
                  className="row-between"
                  style={{
                    padding: 'var(--space-3)',
                    borderRadius: 'var(--radius-control)',
                    backgroundColor: 'var(--bg-surface)',
                    border: '1px solid var(--status-danger-border)',
                    color: 'var(--fg-primary)',
                  }}
                >
                  <div className="stack-xs">
                    <span
                      className="status-badge status-badge--danger"
                      style={{ alignSelf: 'flex-start' }}
                    >
                      {f.criterion} · {f.errorCode}
                    </span>
                    <span
                      lang="en"
                      className="font-serif"
                      style={{ fontSize: 'var(--text-body)' }}
                    >
                      &ldquo;{f.expectedQuote}&rdquo;
                    </span>
                  </div>
                  <div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() =>
                        setDisputeTarget({
                          assessmentId: assessment.assessment_id,
                          criterion: f.criterion as CriterionCode,
                          defaultReferenceKind: 'observable_error',
                          defaultEvidenceId: f.evidenceId,
                          defaultReason: `quote_mismatch_${f.criterion.toLowerCase()}`,
                        })
                      }
                      aria-describedby={failBtnMicroId}
                      data-testid={`report-mismatch-${f.criterion}`}
                    >
                      {copy.reportWrongBtn} ({f.criterion})
                    </button>
                    <span id={failBtnMicroId} className="sr-only">
                      {copy.reportWrongMicro}
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Step 2: Earned Strengths Summary (Strengths-first on mobile & desktop) */}
      {earnedStrengths.items.length > 0 && (
        <div
          className="strengths-sheet stack-sm"
          data-testid="critique-strengths-sheet"
        >
          <div className="row-between">
            <h3
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                color: 'var(--status-success-fg)',
              }}
            >
              <IconCheck size={18} />
              <span>
                {locale === 'vi' ? 'Điểm bạn đã làm tốt' : 'What you did well'}
              </span>
            </h3>
            <span className="status-badge status-badge--calibrated">
              {earnedStrengths.isHighBand
                ? locale === 'vi'
                  ? 'Thế mạnh đạt chuẩn tốt'
                  : 'Strong rubric performance'
                : locale === 'vi'
                  ? 'Tiêu chí nổi bật nhất bài này'
                  : 'Strongest relative area'}
            </span>
          </div>
          <ul
            className="stack-sm"
            style={{ listStyle: 'none', padding: 0, margin: 0 }}
          >
            {earnedStrengths.items.map((item) => {
              const labelPair = CRITERION_NAMES[item.code];
              const title = labelPair
                ? locale === 'vi'
                  ? labelPair.vi
                  : labelPair.en
                : item.code;
              return (
                <li
                  key={item.code}
                  className="stack-xs"
                  style={{
                    paddingBlockStart: 'var(--space-2)',
                    borderBlockStart: '1px solid var(--status-success-border)',
                  }}
                >
                  <div
                    className="row-wrap"
                    style={{ gap: 'var(--space-2)', alignItems: 'center' }}
                  >
                    <IconCheck size={16} />
                    <strong>{title}</strong>
                    <span className="status-badge status-badge--calibrated tabular-nums">
                      Band {item.band.toFixed(1)}
                    </span>
                  </div>
                  <p
                    lang={
                      locale === 'vi' && item.rationale_vi ? undefined : 'en'
                    }
                    style={{ fontSize: 'var(--text-body)' }}
                  >
                    {locale === 'vi' && item.rationale_vi
                      ? item.rationale_vi
                      : item.rationale}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Steps 3 & 4: Synchronized Two-Column Desktop Split (.critique-grid) */}
      <div className="critique-grid">
        {/* Left column: Sticky Verbatim Learner Submission Reader (Zero-Mutation <mark>) */}
        <div
          className="verbatim-sticky stack-sm"
          style={{ scrollMarginTop: '4.5rem', minInlineSize: 0 }}
          ref={verbatimSheetRef}
        >
          <div className="row-between">
            <h3>{copy.submissionHeading}</h3>
            {focusedEvidenceId && (
              <div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setFocusedEvidenceId(null)}
                  aria-describedby={clearHighlightMicroId}
                  data-testid="clear-highlight-button"
                >
                  {copy.clearHighlightBtn}
                </button>
                <span id={clearHighlightMicroId} className="sr-only">
                  {copy.clearHighlightMicro}
                </span>
              </div>
            )}
          </div>

          {audioObjectUrl && (
            <div
              className="sheet-card stack-xs"
              style={{ padding: 'var(--space-4)' }}
            >
              <label htmlFor={`${baseId}-audio`} className="field-label">
                {locale === 'vi'
                  ? 'Bản ghi âm gốc của bạn'
                  : 'Your original recorded audio'}
              </label>
              <audio
                ref={audioPlayerRef}
                id={`${baseId}-audio`}
                controls
                src={audioObjectUrl}
                aria-describedby={`${baseId}-audio-micro`}
              />
              <span id={`${baseId}-audio-micro`} className="field-hint">
                {locale === 'vi'
                  ? 'Chọn mốc thời gian ở thẻ tiêu chí để nghe lại đúng đoạn ghi âm.'
                  : 'Select a timestamp on a criterion card to jump directly to that audio segment.'}
              </span>
            </div>
          )}

          <div
            className="verbatim-sheet"
            style={{ lineHeight: 1.78, scrollMarginTop: '4.5rem' }}
            lang="en"
            data-testid="verbatim-submission-sheet"
          >
            {segmented.segments.length === 0
              ? originalText
              : segmented.segments.map((seg) => {
                  const key = `${seg.startCp}-${seg.endCp}`;
                  if (seg.evidenceIds.length === 0) {
                    return <span key={key}>{seg.text}</span>;
                  }
                  const primaryEvId =
                    focusedEvidenceId &&
                    seg.evidenceIds.includes(focusedEvidenceId)
                      ? focusedEvidenceId
                      : seg.evidenceIds[0];
                  return (
                    <mark
                      key={key}
                      ref={(node) => {
                        if (node) {
                          for (const id of seg.evidenceIds) {
                            if (
                              !markRefs.current.has(id) ||
                              id === primaryEvId
                            ) {
                              markRefs.current.set(id, node);
                            }
                          }
                        }
                      }}
                      className={
                        seg.isFocused
                          ? 'evidence-mark evidence-mark-focused'
                          : 'evidence-mark'
                      }
                      style={{ scrollMarginTop: '4.5rem' }}
                      data-evidence-ids={seg.evidenceIds.join(',')}
                      data-criteria={seg.criteria.join('/')}
                      data-focused={seg.isFocused ? 'true' : 'false'}
                      onClick={() => handleMarkClick(primaryEvId, seg.criteria)}
                    >
                      {seg.text}
                    </mark>
                  );
                })}
          </div>
        </div>

        {/* Right column: 4 Criterion Coaching Cards */}
        <div className="stack-md">
          {assessment.criteria.map((crit) => {
            const labelPair = CRITERION_NAMES[crit.code] ?? {
              en: crit.code,
              vi: crit.code,
              shortEn: crit.code,
              shortVi: crit.code,
            };
            const validCritQuotes = segmented.validSpans.filter(
              (s) => s.criterion === crit.code,
            );
            const failedCritQuotes = segmented.failures.filter(
              (f) => f.criterion === crit.code,
            );
            const critAudioQuotes = audioEvidences.filter(
              (a) => a.criterion === crit.code,
            );

            const disputeBtnMicroId = `${baseId}-dispute-micro-${crit.code}`;
            const isCardActive = activeCriterionCode === crit.code;
            const activeRationale =
              locale === 'vi' && crit.rationale_vi
                ? crit.rationale_vi
                : crit.rationale;
            const rationaleAlreadyExplainsNull =
              /\bnull\b|không gán 0|never 0/i.test(activeRationale);

            const withheldGuidanceText =
              crit.code === 'P'
                ? locale === 'vi'
                  ? 'Gợi ý: Bạn có thể gắn khóa Azure Speech cá nhân trong Cài đặt bất cứ khi nào muốn chấm thêm Phát âm từ tệp ghi âm.'
                  : 'Tip: Connect a personal Azure Speech key in Settings whenever you want acoustic Pronunciation feedback on recorded audio.'
                : rationaleAlreadyExplainsNull
                  ? locale === 'vi'
                    ? 'Bạn có thể hoàn thiện thêm bài làm hoặc chia sẻ bài nộp này để giáo viên xem trực tiếp.'
                    : 'You can revise your response further or share this submission with a tutor for direct review.'
                  : copy.criterionWithheldNote;

            return (
              <article
                key={crit.code}
                ref={(node) => {
                  if (node) {
                    criterionCardRefs.current.set(crit.code, node);
                  }
                }}
                className="sheet-card stack-sm"
                style={{
                  scrollMarginTop: '4.5rem',
                  ...(isCardActive
                    ? { borderColor: 'var(--accent-primary)' }
                    : {}),
                }}
                data-testid={`criterion-card-${crit.code}`}
              >
                <div className="row-between">
                  <h3>{locale === 'vi' ? labelPair.vi : labelPair.en}</h3>
                  <strong
                    className={
                      crit.band === null
                        ? 'status-badge status-badge--neutral tabular-nums'
                        : 'status-badge status-badge--spruce tabular-nums'
                    }
                    style={{ fontSize: 'var(--text-caption)' }}
                    data-testid={`criterion-band-${crit.code}`}
                  >
                    {crit.band === null
                      ? locale === 'vi'
                        ? 'Chưa chấm (null)'
                        : 'Withheld (null)'
                      : `Band ${crit.band.toFixed(1)}`}
                  </strong>
                </div>

                <p
                  lang={locale === 'vi' && crit.rationale_vi ? undefined : 'en'}
                  style={{ color: 'var(--fg-primary)' }}
                >
                  {activeRationale}
                </p>

                {locale === 'vi' &&
                  crit.rationale_vi &&
                  crit.rationale &&
                  crit.rationale !== crit.rationale_vi && (
                    <details className="tech-metadata-drawer">
                      <summary>Nhận xét tiếng Anh (English rationale)</summary>
                      <p
                        lang="en"
                        style={{
                          marginBlockStart: 'var(--space-2)',
                          color: 'var(--fg-secondary)',
                        }}
                      >
                        EN: {crit.rationale}
                      </p>
                    </details>
                  )}

                {crit.band === null && (
                  <p
                    className="field-hint"
                    data-testid={`criterion-withheld-note-${crit.code}`}
                  >
                    {withheldGuidanceText}
                  </p>
                )}

                {validCritQuotes.map((vq) => {
                  const qMicroId = `${baseId}-quote-micro-${vq.id}`;
                  const isActive = focusedEvidenceId === vq.id;
                  return (
                    <div key={vq.id} className="stack-xs">
                      <blockquote className="folio-quote" lang="en">
                        &ldquo;{vq.quote}&rdquo;
                      </blockquote>
                      <div>
                        <button
                          type="button"
                          className={
                            isActive
                              ? 'btn btn-primary btn-sm'
                              : 'btn btn-secondary btn-sm'
                          }
                          aria-pressed={isActive}
                          onClick={() => handleSelectQuote(vq.id, crit.code)}
                          aria-describedby={qMicroId}
                          data-testid={`focus-quote-${vq.id}`}
                        >
                          <IconQuote size={15} />
                          <span>{copy.evidenceSelectBtn}</span>
                        </button>
                        <span id={qMicroId} className="sr-only">
                          {copy.evidenceSelectMicro}
                        </span>
                      </div>
                    </div>
                  );
                })}

                {failedCritQuotes.map((fq) => (
                  <div
                    key={fq.evidenceId}
                    className="callout-banner callout-banner--danger stack-xs"
                    data-testid={`blocked-quote-${fq.evidenceId}`}
                  >
                    <strong
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 'var(--space-1)',
                      }}
                    >
                      <IconAlert size={16} />
                      <span>
                        {locale === 'vi'
                          ? 'Đã chặn trích dẫn không khớp bài gốc'
                          : 'Blocked mismatched quote'}
                      </span>
                    </strong>
                    <p lang="en" className="font-serif">
                      &ldquo;{fq.expectedQuote}&rdquo;
                    </p>
                  </div>
                ))}

                {critAudioQuotes.map((aq) => {
                  const aMicroId = `${baseId}-audio-ev-micro-${aq.id}`;
                  const rangeLabel = `${(aq.start_ms / 1000).toFixed(2)}s - ${(
                    aq.end_ms / 1000
                  ).toFixed(2)}s`;
                  return (
                    <div key={aq.id} className="stack-xs">
                      <small>
                        {locale === 'vi'
                          ? 'Mốc âm thanh trên bản thu:'
                          : 'Audio segment on recording:'}{' '}
                        <strong className="tabular-readout">{rangeLabel}</strong>
                      </small>
                      {aq.transcript_quote && (
                        <blockquote className="folio-quote" lang="en">
                          &ldquo;{aq.transcript_quote}&rdquo;
                        </blockquote>
                      )}
                      {audioObjectUrl && (
                        <div>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => handleSeekAudio(aq)}
                            aria-describedby={aMicroId}
                          >
                            {locale === 'vi'
                              ? `Nghe đoạn ${rangeLabel}`
                              : `Play ${rangeLabel}`}
                          </button>
                          <span id={aMicroId} className="sr-only">
                            {locale === 'vi'
                              ? 'Tua trực tiếp trình phát tới đúng mốc thời gian trên tệp gốc.'
                              : 'Seeks the audio player directly to this segment on your recording.'}
                          </span>
                        </div>
                      )}
                    </div>
                  );
                })}

                <div
                  style={{
                    paddingBlockStart: 'var(--space-2)',
                    borderBlockStart: '1px solid var(--border-hairline)',
                    display: 'flex',
                    justifyContent: 'flex-end',
                  }}
                >
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() =>
                      setDisputeTarget({
                        assessmentId: assessment.assessment_id,
                        criterion: crit.code,
                        defaultReferenceKind:
                          failedCritQuotes.length > 0
                            ? 'observable_error'
                            : 'self_report',
                        defaultEvidenceId:
                          failedCritQuotes[0]?.evidenceId ??
                          validCritQuotes[0]?.id ??
                          null,
                      })
                    }
                    aria-describedby={disputeBtnMicroId}
                    data-testid={`report-wrong-${crit.code}`}
                  >
                    {copy.reportWrongBtn} ({crit.code})
                  </button>
                  <span id={disputeBtnMicroId} className="sr-only">
                    {copy.reportWrongMicro}
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      </div>

      {/* Step 5: Skill-Aware Actionable Next Revision Loop */}
      <div
        className="revision-loop-sheet row-between"
        data-testid="critique-next-steps-bar"
      >
        <div className="stack-xs">
          <h3>{copy.nextStepsHeading}</h3>
          <p className="field-hint">{practiceAgainHintLabel}</p>
        </div>

        <div className="row-wrap">
          {practiceAgainHref ? (
            <Link
              href={practiceAgainHref}
              className="btn btn-primary"
              aria-describedby={practiceAgainMicroId}
              data-testid="critique-practice-again-link"
            >
              <IconRefresh size={16} />
              <span>{practiceAgainBtnLabel}</span>
            </Link>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              onClick={handlePracticeAgainClick}
              aria-describedby={practiceAgainMicroId}
              data-testid="critique-practice-again-button"
            >
              <IconRefresh size={16} />
              <span>{practiceAgainBtnLabel}</span>
            </button>
          )}
          <span id={practiceAgainMicroId} className="sr-only">
            {practiceAgainHintLabel}
          </span>

          <Link
            href="/bank"
            className="btn btn-secondary"
            aria-describedby={openBankMicroId}
            data-testid="critique-open-bank-link"
          >
            <IconBank size={16} />
            <span>{copy.openBankBtn}</span>
          </Link>
          <span id={openBankMicroId} className="sr-only">
            {copy.openBankMicro}
          </span>
        </div>
      </div>

      <DisputeDialog
        target={disputeTarget}
        onClose={() => setDisputeTarget(null)}
      />
    </section>
  );
}
