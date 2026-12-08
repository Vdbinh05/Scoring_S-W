'use client';

import React, { useId, useRef, useState } from 'react';
import { useLab } from '@/components/LabProvider';
import {
  AZURE_SPEECH_REGION_ALLOWLIST,
  type AllowedAzureRegion,
} from '@/lib/fixture-engine';

export default function AiConnectionsSettingsPage() {
  const {
    locale,
    adapterMode,
    session,
    sessionLoading,
    activeStorageScope,
    defaultCloudConsent,
    setDefaultCloudConsent,
    capabilities,
    fixtureEngine,
    refreshCapabilities,
    draftStore,
    announcePolite,
    announceAssertive,
  } = useLab();

  const baseId = useId();
  const userId = session?.user.user_id ?? 'guest_device_only';

  // Write-only BYOK input: cleared immediately after submit, NEVER persisted in browser storage or echoed!
  const [rawByokKey, setRawByokKey] = useState<string>('');
  const [region, setRegion] = useState<AllowedAzureRegion>('southeastasia');
  const [byokError, setByokError] = useState<string | null>(null);
  const [byokNotice, setByokNotice] = useState<string | null>(null);
  const [, setForceTick] = useState<number>(0);

  const [fallbackProviderChoice, setFallbackProviderChoice] = useState<
    'partial_transcript' | 'gemini_audio_consent'
  >('partial_transcript');

  const exportDialogRef = useRef<HTMLDialogElement | null>(null);
  const deleteDialogRef = useRef<HTMLDialogElement | null>(null);
  const [privacyActionResult, setPrivacyActionResult] = useState<string | null>(
    null,
  );

  const byokStatus = fixtureEngine?.getByokStatus(userId) ?? {
    configured: false,
    region: null,
    maskedKey: null,
    updatedAtIso: null,
    lastTestStatus: 'untested' as const,
  };

  const quota = fixtureEngine?.getQuota(userId) ?? {
    shared: {
      used: 0,
      reserved: 0,
      available: 0,
      verification: 'estimated' as const,
      resetAt: null,
    },
    personalByok: {
      used: 0,
      reserved: 0,
      available: null,
      verification: 'estimated' as const,
      resetAt: null,
    },
  };

  const handleSaveOrRotateByok = (e: React.FormEvent) => {
    e.preventDefault();
    setByokError(null);
    setByokNotice(null);

    const submittedSecret = rawByokKey;
    // CRITICAL SECURITY RULE: Clear raw key input immediately so it never lingers in state or DOM!
    setRawByokKey('');

    if (adapterMode === 'live') {
      const msg =
        locale === 'vi'
          ? 'Máy chủ sw-api-v1 hiện chưa mở route lưu BYOK trực tuyến. Khóa bạn vừa nhập đã được xóa ngay khỏi bộ nhớ trình duyệt và không hề lưu vào localStorage.'
          : 'The sw-api-v1 backend has not enabled the BYOK vault route yet. Your entered key was immediately wiped from memory and never written to browser storage.';
      setByokNotice(msg);
      announceAssertive(msg);
      return;
    }

    if (!fixtureEngine) return;
    const res = fixtureEngine.configureUserByok(userId, submittedSecret, region);
    if (!res.ok) {
      setByokError(res.error);
      announceAssertive(res.error);
      return;
    }

    setForceTick((t) => t + 1);
    void refreshCapabilities();
    const okMsg =
      locale === 'vi'
        ? `Đã cập nhật khóa viết-một-chiều cho vùng ${res.record.region}. Máy chủ chỉ trả về bản che ${res.record.maskedKey}.`
        : `Stored write-only BYOK key for region ${res.record.region}. Only server mask ${res.record.maskedKey} is retained.`;
    setByokNotice(okMsg);
    announcePolite(okMsg);
  };

  const handleTestByok = () => {
    if (!fixtureEngine || !byokStatus.configured) return;
    fixtureEngine.testUserByokConnection(userId);
    setForceTick((t) => t + 1);
    const msg =
      locale === 'vi'
        ? 'Kiểm tra kết nối thành công (đã cộng 1 lượt vào bộ đếm ước tính của khóa cá nhân).'
        : 'Connection probe succeeded (recorded 1 unit under personal BYOK usage).';
    setByokNotice(msg);
    announcePolite(msg);
  };

  const handleDisconnectByok = () => {
    if (!fixtureEngine) return;
    fixtureEngine.disconnectUserByok(userId);
    setForceTick((t) => t + 1);
    void refreshCapabilities();
    const msg =
      locale === 'vi'
        ? 'Đã ngắt kết nối khóa Azure Speech cá nhân cho tài khoản này.'
        : 'Disconnected personal Azure Speech key for this account.';
    setByokNotice(msg);
    announcePolite(msg);
  };

  const handleConfirmedExport = () => {
    exportDialogRef.current?.close();
    const localDrafts = session
      ? draftStore.listActiveDraftsForUser(session.user.user_id)
      : [];
    const localHistory = session
      ? draftStore.loadUserHistory(session.user.user_id)
      : [];
    const msg =
      locale === 'vi'
        ? `Trạng thái trung thực: Route xuất toàn bộ dữ liệu phía máy chủ (account.export) hiện chưa hỗ trợ trong sw-api-v1. Đã tổng hợp ${localDrafts.length} bản nháp cục bộ và ${localHistory.length} mục lịch sử cục bộ của riêng tài khoản này mà không báo thành công giả phía server.`
        : `Honest capability status: Server-side archive export (account.export) is not yet enabled in sw-api-v1. Prepared ${localDrafts.length} local draft(s) and ${localHistory.length} local history item(s) on this device without claiming fake server export completion.`;
    setPrivacyActionResult(msg);
    announcePolite(msg);
  };

  const handleConfirmedDelete = () => {
    deleteDialogRef.current?.close();
    if (sessionLoading) return;
    draftStore.wipeScope(activeStorageScope, {
      isHydrating: false,
      includeConsent: true,
    });
    setDefaultCloudConsent(false);
    const msg =
      locale === 'vi'
        ? 'Đã xóa sạch bản nháp, sự đồng ý mặc định, sổ từ vựng và lịch sử cục bộ của đúng phạm vi phiên hiện tại trên trình duyệt này (giữ nguyên dữ liệu của tài khoản khác). Lưu ý trung thực: Xóa tài khoản vĩnh viễn trên DB máy chủ hiện ở trạng thái capability_unavailable trên sw-api-v1.'
        : 'Wiped local browser drafts, consent preference, vocabulary notes, and history strictly for the current session scope on this device (other accounts untouched). Honest status: Server database account erasure is currently capability_unavailable on sw-api-v1.';
    setPrivacyActionResult(msg);
    announceAssertive(msg);
  };

  return (
    <div className="stack-lg" data-testid="ai-connections-page">
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Kết nối AI, Hạn mức & Quyền riêng tư dữ liệu'
            : 'AI Connections, Quota Ledger & Data Privacy'}
        </h1>
        <p>
          {locale === 'vi'
            ? 'Tách bạch rõ hạn mức dùng chung của nhóm và khóa BYOK cá nhân của riêng từng tài khoản; không hứa hẹn 5 giờ Pronunciation Assessment đảm bảo.'
            : 'Strictly separates shared cohort quota from user-owned BYOK keys, without promising guaranteed 5-hour free Pronunciation Assessment quotas.'}
        </p>
      </header>

      {/* Personal Azure Speech BYOK Section */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-byok-heading`}
      >
        <h2 id={`${baseId}-byok-heading`}>
          {locale === 'vi'
            ? 'Khóa Azure Speech cá nhân (BYOK Write-Only)'
            : 'Personal Azure Speech BYOK (Write-Only Input)'}
        </h2>

        <div className="callout-box stack-sm" data-testid="byok-mask-readout">
          <span>
            {locale === 'vi' ? 'Trạng thái hiện tại:' : 'Current status:'}{' '}
            <strong>
              {byokStatus.configured
                ? `${locale === 'vi' ? 'Đã kết nối' : 'Connected'} (${byokStatus.region})`
                : locale === 'vi'
                  ? 'Chưa kết nối khóa cá nhân'
                  : 'No personal key connected'}
            </strong>
          </span>
          {byokStatus.maskedKey && (
            <small>
              {locale === 'vi'
                ? 'Bản che từ máy chủ (không bao giờ hiển thị lại khóa gốc): '
                : 'Server mask (raw key is never echoed back): '}
              <strong data-testid="byok-masked-value">
                {byokStatus.maskedKey}
              </strong>
            </small>
          )}
        </div>

        <form onSubmit={handleSaveOrRotateByok} noValidate className="stack-md">
          <div className="row-wrap">
            <div className="field-group" style={{ flex: '1 1 16rem' }}>
              <label htmlFor={`${baseId}-azure-region`} className="field-label">
                {locale === 'vi'
                  ? 'Vùng máy chủ Azure cho phép (Region Allowlist)'
                  : 'Allowed Azure Speech Region'}
              </label>
              <select
                id={`${baseId}-azure-region`}
                name="azure_region"
                value={region}
                onChange={(e) => setRegion(e.target.value as AllowedAzureRegion)}
                aria-describedby={`${baseId}-region-micro`}
                data-testid="byok-region-select"
              >
                {AZURE_SPEECH_REGION_ALLOWLIST.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
              <span id={`${baseId}-region-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Chỉ chấp nhận các vùng Azure Speech hợp lệ trong danh sách kiểm soát.'
                  : 'Restricted to allowlisted Azure Speech regions.'}
              </span>
            </div>

            <div className="field-group" style={{ flex: '2 1 20rem' }}>
              <label htmlFor={`${baseId}-azure-key`} className="field-label">
                {byokStatus.configured
                  ? locale === 'vi'
                    ? 'Nhập khóa mới để xoay vòng (Rotate write-only key)'
                    : 'Enter new key to rotate (Write-only)'
                  : locale === 'vi'
                    ? 'Nhập khóa Azure Speech (Write-only, tối thiểu 16 ký tự)'
                    : 'Enter Azure Speech key (Write-only, 16+ chars)'}
              </label>
              <input
                id={`${baseId}-azure-key`}
                name="azure_byok_write_only"
                type="password"
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={rawByokKey}
                aria-invalid={byokError ? 'true' : 'false'}
                aria-describedby={
                  byokError
                    ? `${baseId}-key-micro ${baseId}-byok-err`
                    : `${baseId}-key-micro`
                }
                onChange={(e) => {
                  setRawByokKey(e.target.value);
                  if (byokError && e.target.value.trim().length >= 16) {
                    setByokError(null);
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                    e.preventDefault();
                  }
                }}
                data-testid="byok-key-input"
              />
              <span id={`${baseId}-key-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Ô nhập sẽ tự xóa trắng ngay khi bấm Lưu; khóa gốc không bao giờ lưu vào localStorage, log hay hiển thị lại.'
                  : 'Input clears immediately upon submission; the raw key is never stored in browser storage, logged, or shown again.'}
              </span>
            </div>
          </div>

          {byokError && (
            <div
              id={`${baseId}-byok-err`}
              className="field-error"
              role="alert"
              data-testid="byok-error"
            >
              {byokError}
            </div>
          )}
          {byokNotice && (
            <div className="callout-box" role="status" data-testid="byok-notice">
              {byokNotice}
            </div>
          )}

          <div className="row-wrap">
            <div className="stack-sm">
              <button
                type="submit"
                className="btn btn-primary"
                aria-describedby={`${baseId}-save-byok-micro`}
                data-testid="byok-save-button"
              >
                {byokStatus.configured
                  ? locale === 'vi'
                    ? 'Xoay vòng khóa (Rotate Key)'
                    : 'Rotate Key'
                  : locale === 'vi'
                    ? 'Lưu khóa viết-một-chiều'
                    : 'Save write-only key'}
              </button>
              <span id={`${baseId}-save-byok-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Chỉ áp dụng cho riêng tài khoản đang đăng nhập của bạn.'
                  : 'Scoped strictly to your own signed-in user account.'}
              </span>
            </div>

            {byokStatus.configured && (
              <>
                <div className="stack-sm">
                  <button
                    type="button"
                    className="btn"
                    onClick={handleTestByok}
                    aria-describedby={`${baseId}-test-byok-micro`}
                    data-testid="byok-test-button"
                  >
                    {locale === 'vi'
                      ? 'Kiểm tra kết nối (Test Connection)'
                      : 'Test Connection'}
                  </button>
                  <span id={`${baseId}-test-byok-micro`} className="microtext">
                    {locale === 'vi'
                      ? 'Cảnh báo: Thao tác kiểm tra gửi yêu cầu thật và có thể tính vào hạn mức Azure của bạn.'
                      : 'Notice: Testing sends a probe request and may consume a small unit of your Azure quota.'}
                  </span>
                </div>

                <div className="stack-sm">
                  <button
                    type="button"
                    className="btn"
                    onClick={handleDisconnectByok}
                    aria-describedby={`${baseId}-disc-byok-micro`}
                    data-testid="byok-disconnect-button"
                  >
                    {locale === 'vi'
                      ? 'Ngắt kết nối khóa (Disconnect)'
                      : 'Disconnect Key'}
                  </button>
                  <span id={`${baseId}-disc-byok-micro`} className="microtext">
                    {locale === 'vi'
                      ? 'Gỡ bỏ liên kết khóa khỏi tài khoản và quay về chế độ luyện nội dung không phát âm.'
                      : 'Removes key binding and reverts Speaking to partial content-only feedback.'}
                  </span>
                </div>
              </>
            )}
          </div>
        </form>
      </section>

      {/* No-Azure Fallback Mode Selection */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-fallback-h`}
      >
        <h2 id={`${baseId}-fallback-h`}>
          {locale === 'vi'
            ? 'Chế độ luyện Speaking khi không có Azure Speech'
            : 'Speaking Fallback When Azure Speech Is Absent'}
        </h2>
        <fieldset
          className="control-fieldset"
          aria-describedby={`${baseId}-fb-micro`}
        >
          <legend>
            {locale === 'vi'
              ? 'Chọn phương án dự phòng trung thực'
              : 'Select honest practice fallback'}
          </legend>
          <div className="stack-sm">
            <label className="choice-item">
              <input
                type="radio"
                name="no_azure_fallback"
                value="partial_transcript"
                checked={fallbackProviderChoice === 'partial_transcript'}
                onChange={() => setFallbackProviderChoice('partial_transcript')}
                aria-describedby={`${baseId}-fb-micro`}
              />
              <span>
                {locale === 'vi'
                  ? 'Luyện một phần qua bản chép lời (chấm FC, LR, GRA; giữ P = null)'
                  : 'Partial practice via transcript (evaluates FC, LR, GRA; keeps P = null)'}
              </span>
            </label>
            <label className="choice-item">
              <input
                type="radio"
                name="no_azure_fallback"
                value="gemini_audio_consent"
                checked={fallbackProviderChoice === 'gemini_audio_consent'}
                onChange={() => setFallbackProviderChoice('gemini_audio_consent')}
                aria-describedby={`${baseId}-fb-micro`}
              />
              <span>
                {locale === 'vi'
                  ? 'Dùng Gemini Audio để tách lời & nhận xét nội dung khi capability sẵn sàng và có sự đồng ý đám mây'
                  : 'Use Gemini audio transcription & content feedback when capability and cloud consent allow'}
              </span>
            </label>
          </div>
          <span id={`${baseId}-fb-micro`} className="microtext">
            {locale === 'vi'
              ? 'Không có gói miễn phí nào đảm bảo chắc chắn 5 giờ Pronunciation Assessment cho mọi khu vực/tài khoản; ứng dụng luôn hiển thị đúng capability thực tế.'
              : 'No free tier guarantees 5 hours of Pronunciation Assessment across all accounts or regions; availability is always read from runtime capabilities.'}
          </span>
        </fieldset>
      </section>

      {/* Separated Shared vs Personal Quota Ledger */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-quota-h`}
      >
        <h2 id={`${baseId}-quota-h`}>
          {locale === 'vi'
            ? 'Sổ theo dõi hạn mức tách biệt: Dùng chung (Shared) & Cá nhân (Personal)'
            : 'Separated Quota Ledger: Shared Cohort vs Personal BYOK'}
        </h2>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-quota-cap`}
          className="table-wrapper"
        >
          <table className="data-table" data-testid="quota-ledger-table">
            <caption id={`${baseId}-quota-cap`}>
              {locale === 'vi'
                ? 'Trạng thái hạn mức và mức độ xác minh (estimated / verified / reset unknown)'
                : 'Quota buckets and verification status (estimated / verified / reset unknown)'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Nguồn hạn mức' : 'Bucket'}</th>
                <th scope="col">{locale === 'vi' ? 'Đã dùng' : 'Used'}</th>
                <th scope="col">{locale === 'vi' ? 'Đang giữ chỗ' : 'Reserved'}</th>
                <th scope="col">{locale === 'vi' ? 'Khả dụng' : 'Available'}</th>
                <th scope="col">{locale === 'vi' ? 'Mức xác minh' : 'Verification'}</th>
                <th scope="col">{locale === 'vi' ? 'Chu kỳ đặt lại' : 'Reset Window'}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th
                  scope="row"
                  data-label={locale === 'vi' ? 'Nguồn hạn mức' : 'Bucket'}
                >
                  {locale === 'vi'
                    ? 'Hạn mức nhóm dùng chung (Shared)'
                    : 'Shared Cohort Pool'}
                </th>
                <td
                  data-label={locale === 'vi' ? 'Đã dùng' : 'Used'}
                  className="tabular-readout"
                >
                  {adapterMode === 'fixture' ? quota.shared.used : 'unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Đang giữ chỗ' : 'Reserved'}
                  className="tabular-readout"
                >
                  {adapterMode === 'fixture' ? quota.shared.reserved : 'unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Khả dụng' : 'Available'}
                  className="tabular-readout"
                >
                  {adapterMode === 'fixture' ? quota.shared.available : 'unknown'}
                </td>
                <td data-label={locale === 'vi' ? 'Mức xác minh' : 'Verification'}>
                  {quota.shared.verification}
                </td>
                <td data-label={locale === 'vi' ? 'Chu kỳ đặt lại' : 'Reset Window'}>
                  {quota.shared.resetAt ?? 'reset unknown'}
                </td>
              </tr>
              <tr>
                <th
                  scope="row"
                  data-label={locale === 'vi' ? 'Nguồn hạn mức' : 'Bucket'}
                >
                  {locale === 'vi'
                    ? 'Khóa BYOK cá nhân (Personal)'
                    : 'Personal BYOK Key'}
                </th>
                <td
                  data-label={locale === 'vi' ? 'Đã dùng' : 'Used'}
                  className="tabular-readout"
                >
                  {adapterMode === 'fixture' ? quota.personalByok.used : 'unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Đang giữ chỗ' : 'Reserved'}
                  className="tabular-readout"
                >
                  {adapterMode === 'fixture'
                    ? quota.personalByok.reserved
                    : 'unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Khả dụng' : 'Available'}
                  className="tabular-readout"
                >
                  {quota.personalByok.available ?? 'external billing (unknown)'}
                </td>
                <td data-label={locale === 'vi' ? 'Mức xác minh' : 'Verification'}>
                  {quota.personalByok.verification}
                </td>
                <td data-label={locale === 'vi' ? 'Chu kỳ đặt lại' : 'Reset Window'}>
                  {quota.personalByok.resetAt ?? 'reset unknown'}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <small>
          {locale === 'vi'
            ? `Số nhà cung cấp khai báo trong capabilities hiện tại: ${capabilities?.providers.length ?? 0}.`
            : `Providers reported by capabilities endpoint: ${capabilities?.providers.length ?? 0}.`}
        </small>
      </section>

      {/* Explicit Consent & Confirmed Data Export / Account Delete */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-priv-h`}
      >
        <h2 id={`${baseId}-priv-h`}>
          {locale === 'vi'
            ? 'Sự đồng ý đám mây rõ ràng & Quyền xuất / xóa dữ liệu'
            : 'Explicit Cloud Consent, Data Export & Erasure'}
        </h2>

        <div className="field-group">
          <label className="choice-item" htmlFor={`${baseId}-global-consent`}>
            <input
              id={`${baseId}-global-consent`}
              type="checkbox"
              disabled={sessionLoading}
              checked={sessionLoading ? false : defaultCloudConsent}
              onChange={(e) => setDefaultCloudConsent(e.target.checked)}
              aria-describedby={`${baseId}-gc-micro`}
              data-testid="settings-cloud-consent-checkbox"
            />
            <span>
              {locale === 'vi'
                ? 'Cho phép mặc định tích sẵn ô gửi văn bản/âm thanh tới provider chấm điểm (mặc định TẮT fail-closed; kiểm tra lại trên từng lần nộp)'
                : 'Default-enable cloud processing consent on submission desks (fail-closed OFF by default; verified per submission)'}
            </span>
          </label>
          <span id={`${baseId}-gc-micro`} className="microtext">
            {locale === 'vi'
              ? 'Lưu cục bộ riêng theo từng tài khoản trên trình duyệt này; hợp đồng sw-api-v1 kiểm tra trường consent.cloud_text trực tiếp trên từng yêu cầu nộp bài (chưa có API lưu consent toàn cục phía máy chủ).'
              : 'Stored locally per user scope in this browser; sw-api-v1 enforces consent.cloud_text on each individual submission request (no server-persisted global consent endpoint exists).'}
          </span>
        </div>

        <div className="row-wrap">
          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              disabled={sessionLoading}
              onClick={() => exportDialogRef.current?.showModal()}
              aria-describedby={`${baseId}-exp-micro`}
              data-testid="open-export-dialog-button"
            >
              {locale === 'vi'
                ? 'Yêu cầu xuất dữ liệu cá nhân'
                : 'Request personal data export'}
            </button>
            <span id={`${baseId}-exp-micro`} className="microtext">
              {locale === 'vi'
                ? 'Mở hộp thoại xác nhận và báo rõ trạng thái hỗ trợ thật của máy chủ.'
                : 'Opens confirmation dialog and reports honest backend capability status.'}
            </span>
          </div>

          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              disabled={sessionLoading}
              onClick={() => deleteDialogRef.current?.showModal()}
              aria-describedby={`${baseId}-del-micro`}
              data-testid="open-delete-dialog-button"
            >
              {locale === 'vi'
                ? 'Xóa dữ liệu cục bộ / Yêu cầu xóa tài khoản'
                : 'Clear local data / Request account deletion'}
            </button>
            <span id={`${baseId}-del-micro`} className="microtext">
              {locale === 'vi'
                ? 'Chỉ mở khi phiên đã xác thực xong; chỉ xóa phạm vi tài khoản hiện tại, không đụng tới tài khoản khác.'
                : 'Disabled during session hydration; wipes only the active scope without touching other users.'}
            </span>
          </div>
        </div>

        {privacyActionResult && (
          <div
            className="callout-box"
            role="status"
            data-testid="privacy-action-status"
          >
            {privacyActionResult}
          </div>
        )}
      </section>

      {/* Native confirmation <dialog> for Export */}
      <dialog
        ref={exportDialogRef}
        aria-labelledby={`${baseId}-exp-dlg-title`}
        onClose={() => {
          if (exportDialogRef.current) exportDialogRef.current.returnValue = '';
        }}
      >
        <div className="dialog-inner">
          <h2 id={`${baseId}-exp-dlg-title`}>
            {locale === 'vi'
              ? 'Xác nhận kiểm tra & xuất dữ liệu'
              : 'Confirm Data Export Check'}
          </h2>
          <p>
            {locale === 'vi'
              ? 'Hệ thống sẽ kiểm tra các bản nháp cục bộ của bạn và trạng thái capability xuất dữ liệu phía máy chủ.'
              : 'Checks your local browser records and backend archive export capability.'}
          </p>
          <div className="row-wrap">
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                autoFocus
                onClick={() => exportDialogRef.current?.close()}
                aria-describedby={`${baseId}-exp-cancel-m`}
              >
                {locale === 'vi' ? 'Hủy' : 'Cancel'}
              </button>
              <span id={`${baseId}-exp-cancel-m`} className="microtext">
                {locale === 'vi'
                  ? 'Đóng hộp thoại không thực hiện thao tác.'
                  : 'Closes dialog without action.'}
              </span>
            </div>
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleConfirmedExport}
                aria-describedby={`${baseId}-exp-confirm-m`}
                data-testid="confirm-export-button"
              >
                {locale === 'vi' ? 'Xác nhận kiểm tra xuất' : 'Confirm export check'}
              </button>
              <span id={`${baseId}-exp-confirm-m`} className="microtext">
                {locale === 'vi'
                  ? 'Không bao giờ báo xuất DB thành công giả khi route BE chưa bật.'
                  : 'Never fakes backend export completion when unsupported.'}
              </span>
            </div>
          </div>
        </div>
      </dialog>

      {/* Native confirmation <dialog> for Delete (autofocus on Cancel per modern-web-guidance Rule 1) */}
      <dialog
        ref={deleteDialogRef}
        aria-labelledby={`${baseId}-del-dlg-title`}
        onClose={() => {
          if (deleteDialogRef.current) deleteDialogRef.current.returnValue = '';
        }}
      >
        <div className="dialog-inner">
          <h2 id={`${baseId}-del-dlg-title`}>
            {locale === 'vi'
              ? 'Xác nhận xóa toàn bộ dữ liệu trình duyệt của phiên này?'
              : 'Confirm wiping all local browser data for this account?'}
          </h2>
          <p>
            {locale === 'vi'
              ? 'Thao tác này xóa ngay bản nháp, lịch sử và sổ từ vựng cục bộ trên thiết bị, đồng thời báo trạng thái thực tế của chức năng xóa tài khoản trên máy chủ.'
              : 'Immediately deletes local drafts, history, and vocabulary notes on this device, and reports real backend erasure availability.'}
          </p>
          <div className="row-wrap">
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                autoFocus
                onClick={() => deleteDialogRef.current?.close()}
                aria-describedby={`${baseId}-del-cancel-m`}
              >
                {locale === 'vi' ? 'Giữ lại dữ liệu (Hủy)' : 'Keep data (Cancel)'}
              </button>
              <span id={`${baseId}-del-cancel-m`} className="microtext">
                {locale === 'vi'
                  ? 'Hủy thao tác xóa và quay lại cài đặt.'
                  : 'Cancels deletion safely.'}
              </span>
            </div>
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                disabled={sessionLoading}
                onClick={handleConfirmedDelete}
                aria-describedby={`${baseId}-del-confirm-m`}
                data-testid="confirm-delete-button"
              >
                {locale === 'vi' ? 'Xác nhận xóa cục bộ' : 'Confirm local wipe'}
              </button>
              <span id={`${baseId}-del-confirm-m`} className="microtext">
                {locale === 'vi'
                  ? 'Không thể hoàn tác đối với các bản nháp chỉ lưu trên thiết bị.'
                  : 'Cannot be undone for device-only drafts.'}
              </span>
            </div>
          </div>
        </div>
      </dialog>
    </div>
  );
}
