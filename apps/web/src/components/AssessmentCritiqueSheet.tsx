'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import {
  DisputeDialog,
  type DisputeDialogTarget,
} from '@/components/DisputeDialog';
import { useLab } from '@/components/LabProvider';
import {
  type AssessmentResponse,
  type AudioEvidence,
  type CriterionCode,
  type TextEvidence,
} from '@/lib/contracts';
import { UI_COPY } from '@/lib/i18n';
import { segmentSubmissionWithEvidence } from '@/lib/unicode-evidence';

const CRITERION_NAMES: Record<
  CriterionCode,
  { en: string; vi: string }
> = {
  TR: {
    en: 'Task Response (TR)',
    vi: 'Mức độ đáp ứng yêu cầu đề bài (TR)',
  },
  TA: {
    en: 'Task Achievement (TA)',
    vi: 'Mức độ hoàn thành yêu cầu mô tả (TA)',
  },
  CC: {
    en: 'Coherence and Cohesion (CC)',
    vi: 'Mạch lạc và liên kết câu đoạn (CC)',
  },
  LR: {
    en: 'Lexical Resource (LR)',
    vi: 'Vốn từ vựng và kết hợp từ (LR)',
  },
  GRA: {
    en: 'Grammatical Range and Accuracy (GRA)',
    vi: 'Độ đa dạng và chính xác ngữ pháp (GRA)',
  },
  FC: {
    en: 'Fluency and Coherence (FC)',
    vi: 'Độ trôi chảy và mạch lạc khi nói (FC)',
  },
  P: {
    en: 'Pronunciation (P)',
    vi: 'Phát âm âm thanh (P)',
  },
};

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

  const [focusedEvidenceId, setFocusedEvidenceId] = useState<string | null>(null);
  const [disputeTarget, setDisputeTarget] =
    useState<DisputeDialogTarget | null>(null);

  const markRefs = useRef<Map<string, HTMLElement>>(new Map());
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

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

  const handleSelectQuote = (evId: string) => {
    setFocusedEvidenceId(evId);
    const el = markRefs.current.get(evId);
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest' });
    }
    announcePolite(
      locale === 'vi'
        ? 'Đã tô sáng đoạn trích nguyên văn trong bài làm gốc.'
        : 'Highlighted verbatim quote in original submission.',
    );
  };

  const handleSeekAudio = (ev: AudioEvidence) => {
    const player = audioPlayerRef.current;
    if (!player) return;
    player.currentTime = ev.start_ms / 1000;
    void player.play().catch(() => {
      // Autoplay/play rejection handled silently; user can press native play
    });
  };

  const clearHighlightMicroId = `${baseId}-clear-hl-micro`;
  const practiceAgainMicroId = `${baseId}-practice-again-micro`;
  const openBankMicroId = `${baseId}-open-bank-micro`;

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
        if (typeof deskEditor.scrollIntoView === 'function') {
          deskEditor.scrollIntoView({ block: 'nearest' });
        }
      }
    }
  };

  return (
    <section
      className="stack-lg"
      aria-labelledby={`${baseId}-result-heading`}
      data-testid="assessment-critique-sheet"
    >
      <div className="surface-box stack-md">
        <h2 id={`${baseId}-result-heading`}>{copy.heading}</h2>

        <div className="row-wrap" style={{ justifyContent: 'space-between' }}>
          <div className="stack-sm">
            <small>{copy.overallLabel}</small>
            {assessment.overall_estimate === null ? (
              <>
                <p
                  className="band-hero-number"
                  data-testid="overall-estimate-value"
                >
                  {copy.overallNullBadge}
                </p>
                <p data-testid="overall-null-explanation">
                  {copy.overallNullExplanation}
                </p>
              </>
            ) : (
              <>
                <p
                  className="band-hero-number"
                  data-testid="overall-estimate-value"
                >
                  Band {assessment.overall_estimate.toFixed(1)}
                </p>
                <p data-testid="overall-scope-explanation">
                  {copy.overallNumericExplanation}
                </p>
              </>
            )}
          </div>

          <div className="stack-sm">
            <small>
              {copy.qualityLabel}:{' '}
              <strong data-testid="assessment-quality">{assessment.quality}</strong>
            </small>
            <small data-testid="assessment-quality-explanation">
              {copy.qualityExplanations[assessment.quality]}
            </small>
            <small data-testid="assessment-versions">
              {copy.versionsLabel}: rubric={assessment.versions.rubric ?? 'null'} |
              protocol={assessment.versions.protocol ?? 'null'} | model=
              {assessment.versions.model ?? 'null'} | calibration=
              {assessment.versions.calibration ?? 'null'}
            </small>
            <small>
              ID: <code>{assessment.assessment_id}</code>
            </small>
          </div>
        </div>

        <div className="stack-sm">
          <h3>{copy.limitationsHeading}</h3>
          <ul>
            {assessment.limitations.map((lim) => (
              <li key={lim.code}>
                <strong>[{lim.code}]</strong>{' '}
                {locale === 'vi' && lim.message_vi ? lim.message_vi : lim.message}
              </li>
            ))}
          </ul>
        </div>
      </div>

      {segmented.failures.length > 0 && (
        <div
          className="callout-box stack-md"
          role="region"
          aria-labelledby={`${baseId}-mismatch-heading`}
          data-testid="evidence-mismatch-alert"
        >
          <h3 id={`${baseId}-mismatch-heading`}>
            {copy.evidenceMismatchAlertTitle}
          </h3>
          <p>{copy.evidenceMismatchAlertBody}</p>
          <ul>
            {segmented.failures.map((f) => {
              const failBtnMicroId = `${baseId}-fail-micro-${f.evidenceId}`;
              return (
                <li key={f.evidenceId} className="stack-sm">
                  <span>
                    <strong>
                      [{f.criterion} / {f.errorCode}]
                    </strong>{' '}
                    Offset [{f.start}, {f.end}): &quot;{f.expectedQuote}&quot;
                  </span>
                  <div className="stack-sm">
                    <button
                      type="button"
                      className="btn"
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
                    <span id={failBtnMicroId} className="microtext">
                      {copy.reportWrongMicro}
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="critique-grid">
        {/* Left column: Verbatim learner submission rendered with safe React text nodes */}
        <div className="stack-md">
          <h3>{copy.submissionHeading}</h3>

          {audioObjectUrl && (
            <div className="surface-box stack-sm">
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
              <span id={`${baseId}-audio-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Bấm mốc thời gian ở tiêu chí bên cạnh để nghe lại đúng đoạn ghi âm.'
                  : 'Select an audio timestamp beside a criterion to jump to that segment.'}
              </span>
            </div>
          )}

          <div
            className="verbatim-sheet"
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
                    focusedEvidenceId && seg.evidenceIds.includes(focusedEvidenceId)
                      ? focusedEvidenceId
                      : seg.evidenceIds[0];
                  return (
                    <mark
                      key={key}
                      ref={(node) => {
                        if (node) {
                          for (const id of seg.evidenceIds) {
                            if (!markRefs.current.has(id) || id === primaryEvId) {
                              markRefs.current.set(id, node);
                            }
                          }
                        }
                      }}
                      className={
                        seg.isFocused
                          ? 'evidence-mark-focused'
                          : 'evidence-mark'
                      }
                      data-evidence-ids={seg.evidenceIds.join(',')}
                      data-focused={seg.isFocused ? 'true' : 'false'}
                    >
                      [{seg.criteria.join('/')}] {seg.text}
                    </mark>
                  );
                })}
          </div>

          {focusedEvidenceId && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={() => setFocusedEvidenceId(null)}
                aria-describedby={clearHighlightMicroId}
                data-testid="clear-highlight-button"
              >
                {copy.clearHighlightBtn}
              </button>
              <span id={clearHighlightMicroId} className="microtext">
                {copy.clearHighlightMicro}
              </span>
            </div>
          )}
        </div>

        {/* Right column: 4 analytical criteria + quote jump + dispute triggers */}
        <div className="stack-md">
          {assessment.criteria.map((crit) => {
            const labelPair = CRITERION_NAMES[crit.code] ?? {
              en: crit.code,
              vi: crit.code,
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

            return (
              <article
                key={crit.code}
                className="surface-box stack-md"
                data-testid={`criterion-card-${crit.code}`}
              >
                <div
                  className="row-wrap"
                  style={{ justifyContent: 'space-between' }}
                >
                  <h3>{locale === 'vi' ? labelPair.vi : labelPair.en}</h3>
                  <strong
                    className="tabular-readout"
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
                >
                  {locale === 'vi' && crit.rationale_vi
                    ? crit.rationale_vi
                    : crit.rationale}
                </p>
                {locale === 'vi' && crit.rationale_vi && (
                  <small lang="en">EN: {crit.rationale}</small>
                )}

                {crit.band === null &&
                  validCritQuotes.length === 0 &&
                  failedCritQuotes.length === 0 &&
                  critAudioQuotes.length === 0 && (
                    <small data-testid={`criterion-withheld-note-${crit.code}`}>
                      {copy.criterionWithheldNote}
                    </small>
                  )}

                {validCritQuotes.map((vq) => {
                  const qMicroId = `${baseId}-quote-micro-${vq.id}`;
                  const isActive = focusedEvidenceId === vq.id;
                  return (
                    <div key={vq.id} className="stack-sm">
                      <blockquote lang="en">
                        &quot;{vq.quote}&quot;{' '}
                        <small>
                          (code points [{vq.start}, {vq.end}))
                        </small>
                      </blockquote>
                      <button
                        type="button"
                        className={isActive ? 'btn btn-primary' : 'btn'}
                        aria-pressed={isActive}
                        onClick={() => handleSelectQuote(vq.id)}
                        aria-describedby={qMicroId}
                        data-testid={`focus-quote-${vq.id}`}
                      >
                        {copy.evidenceSelectBtn}
                      </button>
                      <span id={qMicroId} className="microtext">
                        {copy.evidenceSelectMicro}
                      </span>
                    </div>
                  );
                })}

                {failedCritQuotes.map((fq) => (
                  <div
                    key={fq.evidenceId}
                    className="callout-box stack-sm"
                    data-testid={`blocked-quote-${fq.evidenceId}`}
                  >
                    <strong>
                      {locale === 'vi'
                        ? 'Đã chặn trích dẫn không khớp bài gốc:'
                        : 'Blocked mismatched quote:'}
                    </strong>
                    <small>
                      [{fq.errorCode}] &quot;{fq.expectedQuote}&quot; ([{fq.start},{' '}
                      {fq.end}))
                    </small>
                  </div>
                ))}

                {critAudioQuotes.map((aq) => {
                  const aMicroId = `${baseId}-audio-ev-micro-${aq.id}`;
                  const rangeLabel = `${(aq.start_ms / 1000).toFixed(2)}s -> ${(
                    aq.end_ms / 1000
                  ).toFixed(2)}s`;
                  return (
                    <div key={aq.id} className="stack-sm">
                      <small>
                        {locale === 'vi'
                          ? 'Bằng chứng âm thanh trên tệp gốc:'
                          : 'Audio timestamp on raw recording:'}{' '}
                        <strong className="tabular-readout">{rangeLabel}</strong>
                      </small>
                      {aq.transcript_quote && (
                        <blockquote lang="en">
                          &quot;{aq.transcript_quote}&quot;
                        </blockquote>
                      )}
                      {audioObjectUrl && (
                        <>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => handleSeekAudio(aq)}
                            aria-describedby={aMicroId}
                          >
                            {locale === 'vi'
                              ? `Nghe đoạn ${rangeLabel}`
                              : `Play ${rangeLabel}`}
                          </button>
                          <span id={aMicroId} className="microtext">
                            {locale === 'vi'
                              ? 'Tua trực tiếp trình phát tới đúng mốc mili-giây trên tệp gốc.'
                              : 'Seeks the audio player to exact milliseconds on your raw file.'}
                          </span>
                        </>
                      )}
                    </div>
                  );
                })}

                <div className="stack-sm">
                  <button
                    type="button"
                    className="btn"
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
                  <span id={disputeBtnMicroId} className="microtext">
                    {copy.reportWrongMicro}
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      </div>

      <div
        className="surface-box stack-md"
        data-testid="critique-next-steps-bar"
      >
        <h3>{copy.nextStepsHeading}</h3>
        <div className="row-wrap">
          <div className="stack-sm">
            {practiceAgainHref ? (
              <Link
                href={practiceAgainHref}
                className="btn btn-primary"
                aria-describedby={practiceAgainMicroId}
                data-testid="critique-practice-again-link"
              >
                {copy.practiceAgainBtn}
              </Link>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                onClick={handlePracticeAgainClick}
                aria-describedby={practiceAgainMicroId}
                data-testid="critique-practice-again-button"
              >
                {copy.practiceAgainBtn}
              </button>
            )}
            <span id={practiceAgainMicroId} className="microtext">
              {copy.practiceAgainMicro}
            </span>
          </div>

          <div className="stack-sm">
            <Link
              href="/bank"
              className="btn"
              aria-describedby={openBankMicroId}
              data-testid="critique-open-bank-link"
            >
              {copy.openBankBtn}
            </Link>
            <span id={openBankMicroId} className="microtext">
              {copy.openBankMicro}
            </span>
          </div>
        </div>
      </div>

      <DisputeDialog
        target={disputeTarget}
        onClose={() => setDisputeTarget(null)}
      />
    </section>
  );
}
