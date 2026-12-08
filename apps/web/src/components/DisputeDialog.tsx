'use client';

import React, { useEffect, useId, useRef, useState } from 'react';
import { useLab } from '@/components/LabProvider';
import {
  type BandScoreOrNull,
  type CreateDisputeResponse,
  type CriterionCode,
  type DisputeReferenceKind,
  findFeatureCapability,
  parseBandScoreOrNull,
} from '@/lib/contracts';
import { localizeApiErrorMessage, UI_COPY } from '@/lib/i18n';

export interface DisputeDialogTarget {
  assessmentId: string;
  criterion: CriterionCode;
  defaultReferenceKind?: DisputeReferenceKind;
  defaultEvidenceId?: string | null;
  defaultReason?: string;
}

export function DisputeDialog({
  target,
  onClose,
}: {
  target: DisputeDialogTarget | null;
  onClose: () => void;
}) {
  const {
    locale,
    apiClient,
    session,
    capabilities,
    idempotency,
    announcePolite,
    announceAssertive,
  } = useLab();
  const copy = UI_COPY[locale].dispute;

  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const firstInvalidRef = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const reasonInputRef = useRef<HTMLInputElement | null>(null);
  const descInputRef = useRef<HTMLTextAreaElement | null>(null);

  const baseId = useId();
  const titleId = `${baseId}-title`;
  const kindMicroId = `${baseId}-kind-micro`;
  const reasonId = `${baseId}-reason`;
  const reasonMicroId = `${baseId}-reason-micro`;
  const reasonErrId = `${baseId}-reason-err`;
  const bandId = `${baseId}-band`;
  const bandMicroId = `${baseId}-band-micro`;
  const bandErrId = `${baseId}-band-err`;
  const descId = `${baseId}-desc`;
  const descMicroId = `${baseId}-desc-micro`;
  const descErrId = `${baseId}-desc-err`;
  const submitMicroId = `${baseId}-submit-micro`;
  const cancelMicroId = `${baseId}-cancel-micro`;

  const [referenceKind, setReferenceKind] =
    useState<DisputeReferenceKind>('observable_error');
  const [reason, setReason] = useState<string>('');
  const [reportedBandRaw, setReportedBandRaw] = useState<string>('');
  const [description, setDescription] = useState<string>('');

  const [reasonErr, setReasonErr] = useState<string | null>(null);
  const [bandErr, setBandErr] = useState<string | null>(null);
  const [descErr, setDescErr] = useState<string | null>(null);

  const [submitting, setSubmitting] = useState<boolean>(false);
  const [confirmedReceipt, setConfirmedReceipt] =
    useState<CreateDisputeResponse | null>(null);
  const [submitError, setSubmitError] = useState<{
    kind: 'blocked' | 'duplicate' | 'error';
    message: string;
  } | null>(null);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;

    if (target) {
      setReferenceKind(target.defaultReferenceKind ?? 'observable_error');
      setReason(target.defaultReason ?? '');
      setReportedBandRaw('');
      setDescription('');
      setReasonErr(null);
      setBandErr(null);
      setDescErr(null);
      setSubmitting(false);
      setConfirmedReceipt(null);
      setSubmitError(null);

      if (!dlg.open) {
        dlg.showModal();
      }
    } else if (dlg.open) {
      dlg.returnValue = '';
      dlg.close();
    }
  }, [target]);

  const disputeCap = findFeatureCapability(capabilities, 'disputes.intake');
  const isCapabilityBlocked = disputeCap?.status === 'unavailable';

  const validateFields = (): {
    valid: boolean;
    parsedBand: BandScoreOrNull | undefined;
  } => {
    let valid = true;
    firstInvalidRef.current = null;

    if (reason.trim().length < 3) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng nhập tóm tắt lý do báo lỗi (ít nhất 3 ký tự).'
          : 'Please enter a short reason (at least 3 characters).';
      setReasonErr(msg);
      firstInvalidRef.current = reasonInputRef.current;
      valid = false;
    } else {
      setReasonErr(null);
    }

    let parsedBand: BandScoreOrNull | undefined;
    if (reportedBandRaw.trim().length > 0) {
      const num = Number(reportedBandRaw.trim());
      const check = parseBandScoreOrNull(num, 'reported_band');
      if (!check.ok) {
        const msg =
          locale === 'vi'
            ? 'Band đối chiếu phải từ 1.0 đến 9.0 theo bước 0.5 (không dùng 0).'
            : 'Reference band must be between 1.0 and 9.0 in 0.5 steps (never 0).';
        setBandErr(msg);
        valid = false;
      } else {
        setBandErr(null);
        parsedBand = check.data;
      }
    } else {
      setBandErr(null);
    }

    if (description.trim().length < 8) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng mô tả cụ thể nhận xét hoặc câu trích dẫn cần kiểm tra (ít nhất 8 ký tự).'
          : 'Please describe the feedback or quote issue (at least 8 characters).';
      setDescErr(msg);
      if (!firstInvalidRef.current) {
        firstInvalidRef.current = descInputRef.current;
      }
      valid = false;
    } else {
      setDescErr(null);
    }

    return { valid, parsedBand };
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!target || submitting) return;

    if (isCapabilityBlocked) {
      setSubmitError({
        kind: 'blocked',
        message: copy.blockedCapabilityMsg,
      });
      announceAssertive(copy.blockedCapabilityMsg);
      return;
    }

    const check = validateFields();
    if (!check.valid) {
      firstInvalidRef.current?.focus();
      announceAssertive(
        locale === 'vi'
          ? 'Biểu mẫu báo lỗi còn trường chưa hợp lệ.'
          : 'Please fix the highlighted dispute form fields.',
      );
      return;
    }

    setSubmitting(true);
    setSubmitError(null);

    const userId = session?.user.user_id ?? 'guest_local';
    const wirePayload = {
      criterion: target.criterion,
      reason: reason.trim(),
      description: description.trim(),
      evidence_id: target.defaultEvidenceId ?? null,
      reference_kind: referenceKind,
      ...(check.parsedBand !== undefined
        ? { reported_band: check.parsedBand }
        : {}),
    };
    const idempKey = idempotency.getOrMintDisputeKey({
      userId,
      assessmentId: target.assessmentId,
      payload: wirePayload,
    });

    const res = await apiClient.createDispute(
      target.assessmentId,
      wirePayload,
      idempKey,
    );

    setSubmitting(false);

    if (res.ok && res.status === 201) {
      setConfirmedReceipt(res.data);
      announcePolite(`${copy.receiptConfirmedPrefix} ${res.data.dispute_id}`);
      return;
    }

    if (!res.ok) {
      if (res.error.category === 'capability_blocked' || res.error.category === 'provider_unavailable') {
        setSubmitError({
          kind: 'blocked',
          message: `${copy.blockedCapabilityMsg} (${res.error.code})`,
        });
      } else if (res.error.category === 'conflict') {
        setSubmitError({
          kind: 'duplicate',
          message: res.error.message,
        });
      } else {
        setSubmitError({
          kind: 'error',
          message: `${res.error.message} (${res.error.code})`,
        });
      }
      announceAssertive(localizeApiErrorMessage(res.error, locale));
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = '';
        onClose();
      }}
      data-testid="dispute-dialog"
    >
      <div className="dialog-inner">
        <h2 id={titleId}>
          {copy.dialogTitle} {target ? `(${target.criterion})` : ''}
        </h2>

        {isCapabilityBlocked && (
          <div className="callout-box" data-testid="dispute-capability-blocked">
            <strong>
              {locale === 'vi' ? 'Chưa hỗ trợ gửi:' : 'Capability unavailable:'}
            </strong>{' '}
            {copy.blockedCapabilityMsg} ({disputeCap?.reason})
          </div>
        )}

        {confirmedReceipt ? (
          <div className="callout-box stack-sm" data-testid="dispute-receipt-box">
            <strong>{copy.receiptConfirmedPrefix}</strong>
            <p className="tabular-readout" data-testid="dispute-receipt-id">
              {confirmedReceipt.dispute_id}
            </p>
            <small>
              {locale === 'vi' ? 'Trạng thái:' : 'Status:'}{' '}
              <strong>{confirmedReceipt.status}</strong>
              {confirmedReceipt.classification
                ? ` (${confirmedReceipt.classification})`
                : ''}
            </small>
            <p className="microtext">{copy.submitMicro}</p>
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                autoFocus
                onClick={() => dialogRef.current?.close()}
                aria-describedby={cancelMicroId}
                data-testid="dispute-close-after-receipt"
              >
                {copy.cancelBtn}
              </button>
              <span id={cancelMicroId} className="microtext">
                {locale === 'vi'
                  ? 'Đóng hộp thoại và giữ nguyên điểm hiển thị ban đầu trên phiếu nhận xét.'
                  : 'Closes the dialog while leaving the displayed assessment bands unchanged.'}
              </span>
            </div>
          </div>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} noValidate>
            <fieldset className="control-fieldset" aria-describedby={kindMicroId}>
              <legend>{copy.referenceKindLegend}</legend>
              <div className="stack-sm">
                <label className="choice-item">
                  <input
                    type="radio"
                    name="reference_kind"
                    value="observable_error"
                    checked={referenceKind === 'observable_error'}
                    onChange={() => setReferenceKind('observable_error')}
                    aria-describedby={kindMicroId}
                  />
                  <span>{copy.kindObservable}</span>
                </label>
                <label className="choice-item">
                  <input
                    type="radio"
                    name="reference_kind"
                    value="human_same_submission"
                    checked={referenceKind === 'human_same_submission'}
                    onChange={() => setReferenceKind('human_same_submission')}
                    aria-describedby={kindMicroId}
                  />
                  <span>{copy.kindHumanSame}</span>
                </label>
                <label className="choice-item">
                  <input
                    type="radio"
                    name="reference_kind"
                    value="self_report"
                    checked={referenceKind === 'self_report'}
                    onChange={() => setReferenceKind('self_report')}
                    aria-describedby={kindMicroId}
                  />
                  <span>{copy.kindSelfReport}</span>
                </label>
              </div>
              <span id={kindMicroId} className="microtext">
                {copy.kindMicrotext}
              </span>
            </fieldset>

            <div className="field-group">
              <label htmlFor={reasonId} className="field-label">
                {copy.reasonLabel} *
              </label>
              <input
                ref={reasonInputRef}
                id={reasonId}
                name="dispute_reason"
                type="text"
                required
                autoFocus
                value={reason}
                aria-invalid={reasonErr ? 'true' : 'false'}
                aria-describedby={
                  reasonErr ? `${reasonMicroId} ${reasonErrId}` : reasonMicroId
                }
                onChange={(e) => {
                  setReason(e.target.value);
                  if (reasonErr && e.target.value.trim().length >= 3) {
                    setReasonErr(null);
                  }
                }}
                onBlur={() => {
                  if (reason.length > 0 && reason.trim().length < 3) {
                    setReasonErr(
                      locale === 'vi'
                        ? 'Lý do cần ít nhất 3 ký tự.'
                        : 'Reason must be at least 3 characters.',
                    );
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                    e.preventDefault();
                  }
                }}
                data-testid="dispute-reason-input"
              />
              <span id={reasonMicroId} className="microtext">
                {copy.reasonMicro}
              </span>
              {reasonErr && (
                <span id={reasonErrId} className="field-error">
                  {reasonErr}
                </span>
              )}
            </div>

            <div className="field-group">
              <label htmlFor={bandId} className="field-label">
                {copy.reportedBandLabel}
              </label>
              <select
                id={bandId}
                name="reported_band"
                value={reportedBandRaw}
                aria-invalid={bandErr ? 'true' : 'false'}
                aria-describedby={bandErr ? `${bandMicroId} ${bandErrId}` : bandMicroId}
                onChange={(e) => {
                  setReportedBandRaw(e.target.value);
                  setBandErr(null);
                }}
                data-testid="dispute-band-select"
              >
                <option value="">
                  {locale === 'vi' ? 'Không đính kèm mức band' : 'None specified'}
                </option>
                {[
                  '1.0',
                  '1.5',
                  '2.0',
                  '2.5',
                  '3.0',
                  '3.5',
                  '4.0',
                  '4.5',
                  '5.0',
                  '5.5',
                  '6.0',
                  '6.5',
                  '7.0',
                  '7.5',
                  '8.0',
                  '8.5',
                  '9.0',
                ].map((b) => (
                  <option key={b} value={b}>
                    Band {b}
                  </option>
                ))}
              </select>
              <span id={bandMicroId} className="microtext">
                {copy.reportedBandMicro}
              </span>
              {bandErr && (
                <span id={bandErrId} className="field-error">
                  {bandErr}
                </span>
              )}
            </div>

            <div className="field-group">
              <label htmlFor={descId} className="field-label">
                {copy.descriptionLabel} *
              </label>
              <textarea
                ref={descInputRef}
                id={descId}
                name="dispute_description"
                rows={4}
                required
                value={description}
                aria-invalid={descErr ? 'true' : 'false'}
                aria-describedby={
                  descErr ? `${descMicroId} ${descErrId}` : descMicroId
                }
                onChange={(e) => {
                  setDescription(e.target.value);
                  if (descErr && e.target.value.trim().length >= 8) {
                    setDescErr(null);
                  }
                }}
                onBlur={() => {
                  if (description.length > 0 && description.trim().length < 8) {
                    setDescErr(
                      locale === 'vi'
                        ? 'Mô tả cần ít nhất 8 ký tự.'
                        : 'Description must be at least 8 characters.',
                    );
                  }
                }}
                data-testid="dispute-description-input"
              />
              <span id={descMicroId} className="microtext">
                {copy.descriptionMicro}
              </span>
              {descErr && (
                <span id={descErrId} className="field-error">
                  {descErr}
                </span>
              )}
            </div>

            {submitError && (
              <div
                className="field-error"
                data-testid={`dispute-error-${submitError.kind}`}
              >
                <strong>
                  {submitError.kind === 'duplicate'
                    ? locale === 'vi'
                      ? 'Báo cáo trùng lặp (409): '
                      : 'Duplicate report (409): '
                    : submitError.kind === 'blocked'
                      ? locale === 'vi'
                        ? 'Chưa hỗ trợ gửi: '
                        : 'Capability unavailable: '
                      : locale === 'vi'
                        ? 'Lỗi gửi báo cáo: '
                        : 'Submission error: '}
                </strong>
                {submitError.message}
              </div>
            )}

            <div className="row-wrap" style={{ marginTop: '1rem' }}>
              <div className="stack-sm">
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={submitting || isCapabilityBlocked}
                  aria-describedby={submitMicroId}
                  data-testid="dispute-submit-button"
                >
                  {submitting
                    ? locale === 'vi'
                      ? 'Đang gửi...'
                      : 'Sending...'
                    : copy.submitBtn}
                </button>
                <span id={submitMicroId} className="microtext">
                  {copy.submitMicro}
                </span>
              </div>

              <div className="stack-sm">
                <button
                  type="button"
                  className="btn"
                  onClick={() => dialogRef.current?.close()}
                  aria-describedby={cancelMicroId}
                  data-testid="dispute-cancel-button"
                >
                  {copy.cancelBtn}
                </button>
                <span id={cancelMicroId} className="microtext">
                  {locale === 'vi'
                    ? 'Hủy thao tác báo lỗi và quay lại phiếu nhận xét.'
                    : 'Cancels this report and returns focus to the criterion card.'}
                </span>
              </div>
            </div>
          </form>
        )}
      </div>
    </dialog>
  );
}
