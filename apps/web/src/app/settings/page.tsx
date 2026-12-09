'use client';

import React, { useId, useRef, useState } from 'react';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconCheck,
  IconClose,
  IconEye,
  IconEyeOff,
  IconInfo,
} from '@/components/StudioIcons';
import {
  AZURE_SPEECH_REGION_ALLOWLIST,
  type AllowedAzureRegion,
} from '@/lib/fixture-engine';
import { type UiLocale } from '@/lib/i18n';

const AZURE_REGION_LABELS: Record<
  AllowedAzureRegion,
  { vi: string; en: string }
> = {
  southeastasia: {
    vi: 'Đông Nam Á · southeastasia',
    en: 'Southeast Asia · southeastasia',
  },
  eastasia: {
    vi: 'Đông Á · eastasia',
    en: 'East Asia · eastasia',
  },
  eastus: {
    vi: 'Miền Đông Hoa Kỳ · eastus',
    en: 'East US · eastus',
  },
  westus2: {
    vi: 'Miền Tây Hoa Kỳ 2 · westus2',
    en: 'West US 2 · westus2',
  },
  westeurope: {
    vi: 'Tây Âu · westeurope',
    en: 'West Europe · westeurope',
  },
  northeurope: {
    vi: 'Bắc Âu · northeurope',
    en: 'North Europe · northeurope',
  },
  australiaeast: {
    vi: 'Miền Đông Úc · australiaeast',
    en: 'Australia East · australiaeast',
  },
};

function formatVerificationLabel(
  verification: 'estimated' | 'verified',
  locale: UiLocale,
): string {
  if (verification === 'verified') {
    return locale === 'vi' ? 'Đã xác minh' : 'Verified';
  }
  return locale === 'vi' ? 'Ước tính' : 'Estimated';
}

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
  const [showByokKey, setShowByokKey] = useState<boolean>(false);
  const [region, setRegion] = useState<AllowedAzureRegion>('southeastasia');
  const [byokError, setByokError] = useState<string | null>(null);
  const [byokNotice, setByokNotice] = useState<string | null>(null);
  const [, setForceTick] = useState<number>(0);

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
    setShowByokKey(false);

    if (adapterMode === 'live') {
      const msg =
        locale === 'vi'
          ? 'Dịch vụ lưu khóa BYOK trực tuyến hiện chưa mở trên máy chủ sw-api-v1. Khóa bạn vừa nhập đã được xóa ngay khỏi bộ nhớ trình duyệt và không ghi vào bộ nhớ thiết bị.'
          : 'The sw-api-v1 backend has not enabled the online BYOK vault route yet. Your entered key was immediately wiped from memory and never written to browser storage.';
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
        ? `Đã lưu khóa Azure Speech một chiều cho vùng ${res.record.region}. Hệ thống chỉ giữ bản che ${res.record.maskedKey}.`
        : `Saved write-only Azure Speech key for region ${res.record.region}. Only server mask ${res.record.maskedKey} is retained.`;
    setByokNotice(okMsg);
    announcePolite(okMsg);
  };

  const handleTestByok = () => {
    if (!fixtureEngine || !byokStatus.configured) return;
    fixtureEngine.testUserByokConnection(userId);
    setForceTick((t) => t + 1);
    const msg =
      locale === 'vi'
        ? 'Kiểm tra kết nối thành công (đã ghi nhận 1 lượt vào bộ đếm ước tính của khóa cá nhân).'
        : 'Connection check succeeded (recorded 1 unit under personal key usage).';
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
        ? 'Đã ngắt kết nối khóa Azure Speech cá nhân. Phòng luyện Speaking tự động quay về chế độ nhận xét nội dung qua bản chép lời.'
        : 'Disconnected personal Azure Speech key. Speaking Studio automatically returns to transcript-based content feedback.';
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
        ? `Trạng thái thực tế: Cổng xuất hồ sơ lưu trữ phía máy chủ (account.export) hiện chưa mở trong sw-api-v1. Đã kiểm kê ${localDrafts.length} bản nháp và ${localHistory.length} mục lịch sử lưu trên trình duyệt này của tài khoản hiện tại (không báo hoàn tất giả phía máy chủ).`
        : `Capability status: Server-side archive export (account.export) is not enabled in sw-api-v1. Counted ${localDrafts.length} local draft(s) and ${localHistory.length} local history record(s) on this device without claiming fake server export completion.`;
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
        ? 'Đã xóa sạch bản nháp, tùy chọn đồng ý, sổ từ vựng và lịch sử cục bộ của tài khoản hiện tại trên trình duyệt này (dữ liệu của tài khoản khác vẫn nguyên vẹn). Lưu ý: Chức năng xóa tài khoản trên cơ sở dữ liệu máy chủ hiện chưa mở (capability_unavailable) trong sw-api-v1.'
        : 'Cleared local browser drafts, consent preference, vocabulary notes, and history strictly for the active session scope on this device (other accounts untouched). Note: Server database account erasure is currently capability_unavailable in sw-api-v1.';
    setPrivacyActionResult(msg);
    announceAssertive(msg);
  };

  return (
    <div
      className="stack-lg"
      style={{ width: '100%', maxWidth: '64rem', minInlineSize: 0 }}
      data-testid="ai-connections-page"
    >
      <header className="stack-xs">
        <h1>
          {locale === 'vi'
            ? 'Kết nối & Quyền riêng tư'
            : 'Connections & Privacy'}
        </h1>
        <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
          {locale === 'vi'
            ? 'Mọi bản nháp và sổ từ vựng đều nằm riêng trên thiết bị cho tới khi bạn bấm gửi bài chấm. Quản lý sự đồng ý gửi dữ liệu, kết nối khóa Azure Speech tùy chọn và hạn mức tại đây.'
            : 'Your drafts and vocabulary notes stay private on this device until you submit a response for feedback. Manage scoring consent, optional Azure Speech audio, and usage below.'}
        </p>
      </header>

      {/* 1. Privacy & Cloud Scoring Consent */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-priv-consent-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-priv-consent-h`}>
            {locale === 'vi'
              ? 'Quyền riêng tư & Sự đồng ý gửi bài chấm'
              : 'Privacy & Cloud Scoring Consent'}
          </h2>
          <p className="field-hint">
            {locale === 'vi'
              ? 'Trong lúc bạn đang gõ bài viết hoặc ghi chú từ khóa Speaking, dữ liệu chỉ lưu cục bộ trên trình duyệt này. Nội dung bài làm chỉ được gửi tới dịch vụ phân tích khi bạn xác nhận nộp bài.'
              : 'While you compose an essay or jot down Speaking notes, your work stays locally saved in this browser. Submissions are sent for rubric analysis only when you explicitly confirm.'}
          </p>
        </div>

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
                ? 'Cho phép mặc định tích sẵn ô đồng ý gửi bài chấm trên bàn học (luôn kiểm tra lại trên từng lần nộp)'
                : 'Default-enable cloud processing consent on practice desks (always verified on each submission)'}
            </span>
          </label>
          <span id={`${baseId}-gc-micro`} className="field-hint">
            {locale === 'vi'
              ? 'Mặc định tắt để bạn chủ động kiểm soát; tùy chọn này chỉ lưu riêng cho tài khoản của bạn trên thiết bị hiện tại.'
              : 'Off by default so you stay in control; stored privately per account in this browser.'}
          </span>
        </div>
      </section>

      {/* 2. Optional Personal Azure Speech Connection */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-byok-heading`}
      >
        <div className="row-between">
          <div className="stack-xs">
            <h2 id={`${baseId}-byok-heading`}>
              {locale === 'vi'
                ? 'Kết nối Azure Speech cá nhân'
                : 'Personal Azure Speech Connection'}
            </h2>
            <small>
              {locale === 'vi'
                ? 'Tiện ích bổ sung dành cho phân tích Phát âm (Pronunciation) từ âm thanh; không bắt buộc khi luyện Writing hoặc luyện nội dung Speaking.'
                : 'Optional add-on for acoustic Pronunciation assessment; never required for Writing or transcript-based Speaking practice.'}
            </small>
          </div>
          <span className="status-badge status-badge--neutral">
            {locale === 'vi' ? 'Tùy chọn · Optional' : 'Optional Add-On'}
          </span>
        </div>

        <div
          className="parchment-card stack-xs"
          style={{ padding: 'var(--space-4)' }}
          data-testid="byok-mask-readout"
        >
          <div className="row-between">
            <span style={{ fontWeight: 500 }}>
              {locale === 'vi' ? 'Trạng thái kết nối:' : 'Connection status:'}
            </span>
            <span
              className={
                byokStatus.configured
                  ? 'status-badge status-badge--success'
                  : 'status-badge status-badge--neutral'
              }
            >
              {byokStatus.configured ? (
                <>
                  <IconCheck size={14} />
                  <span>
                    {locale === 'vi'
                      ? `Đã kết nối (${byokStatus.region})`
                      : `Connected (${byokStatus.region})`}
                  </span>
                </>
              ) : (
                <span>
                  {locale === 'vi'
                    ? 'Chưa gắn khóa cá nhân'
                    : 'No personal key connected'}
                </span>
              )}
            </span>
          </div>

          {byokStatus.maskedKey ? (
            <small>
              {locale === 'vi'
                ? 'Bản che xác nhận (khóa gốc không bao giờ hiển thị lại): '
                : 'Confirmed mask (raw key is never shown again): '}
              <strong
                className="tabular-nums"
                data-testid="byok-masked-value"
              >
                {byokStatus.maskedKey}
              </strong>
            </small>
          ) : (
            <small>
              {locale === 'vi'
                ? 'Khi chưa gắn khóa Azure Speech, phòng luyện Speaking vẫn chấm đầy đủ Độ trôi chảy (FC), Từ vựng (LR) và Ngữ pháp (GRA) qua bản chép lời và để trống trung thực tiêu chí Phát âm (P).'
                : 'Without a personal Azure Speech key, Speaking Studio still evaluates Fluency (FC), Vocabulary (LR), and Grammar (GRA) via transcript while leaving Pronunciation (P) honestly unscored.'}
            </small>
          )}
        </div>

        <form onSubmit={handleSaveOrRotateByok} noValidate className="stack-md">
          <div
            style={{
              display: 'grid',
              gridTemplateColumns:
                'repeat(auto-fit, minmax(min(100%, 15rem), 1fr))',
              gap: 'var(--space-3)',
              alignItems: 'start',
            }}
          >
            <div className="field-group">
              <label htmlFor={`${baseId}-azure-region`} className="field-label">
                {locale === 'vi'
                  ? 'Vùng máy chủ Azure Speech'
                  : 'Azure Speech Region'}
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
                    {AZURE_REGION_LABELS[r][locale]}
                  </option>
                ))}
              </select>
              <span id={`${baseId}-region-micro`} className="field-hint">
                {locale === 'vi'
                  ? 'Chọn đúng vùng tài nguyên Speech trên cổng Azure của bạn.'
                  : 'Match the region of your Speech resource in Azure.'}
              </span>
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-azure-key`} className="field-label">
                {byokStatus.configured
                  ? locale === 'vi'
                    ? 'Đổi khóa Azure Speech mới (nhập một chiều)'
                    : 'Rotate Azure Speech key (write-only)'
                  : locale === 'vi'
                    ? 'Khóa Azure Speech (nhập một chiều, từ 16 ký tự)'
                    : 'Azure Speech key (write-only, 16+ characters)'}
              </label>
              <div className="input-with-action">
                <input
                  id={`${baseId}-azure-key`}
                  name="azure_byok_write_only"
                  type={showByokKey ? 'text' : 'password'}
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
                <button
                  type="button"
                  className="input-inline-btn"
                  onClick={() => setShowByokKey((prev) => !prev)}
                  aria-label={
                    showByokKey
                      ? locale === 'vi'
                        ? 'Ẩn ký tự khóa đang nhập'
                        : 'Hide entered key characters'
                      : locale === 'vi'
                        ? 'Hiện ký tự khóa đang nhập'
                        : 'Show entered key characters'
                  }
                  aria-describedby={`${baseId}-toggle-key-m`}
                >
                  {showByokKey ? (
                    <IconEyeOff size={16} />
                  ) : (
                    <IconEye size={16} />
                  )}
                  <span>
                    {showByokKey
                      ? locale === 'vi'
                        ? 'Ẩn'
                        : 'Hide'
                      : locale === 'vi'
                        ? 'Hiện'
                        : 'Show'}
                  </span>
                </button>
                <span id={`${baseId}-toggle-key-m`} className="sr-only">
                  {locale === 'vi'
                    ? 'Chỉ hiện tạm thời nội dung bạn đang gõ trước khi bấm Lưu.'
                    : 'Temporarily reveals characters being typed before saving.'}
                </span>
              </div>
              <span id={`${baseId}-key-micro`} className="field-hint">
                {locale === 'vi'
                  ? 'Ô nhập tự xóa trắng ngay khi bấm Lưu; khóa gốc không bao giờ ghi vào bộ nhớ trình duyệt hay hiển thị lại.'
                  : 'Clears immediately on save; your raw key is never stored in browser storage, logged, or echoed back.'}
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
              <IconAlert size={16} />
              <span>{byokError}</span>
            </div>
          )}

          {byokNotice && (
            <div
              className="callout-banner callout-banner--info"
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 'var(--space-2)',
              }}
              role="status"
              data-testid="byok-notice"
            >
              <IconInfo size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
              <span>{byokNotice}</span>
            </div>
          )}

          <div className="row-wrap">
            <button
              type="submit"
              className="btn btn-primary"
              aria-describedby={`${baseId}-save-byok-micro`}
              data-testid="byok-save-button"
            >
              {byokStatus.configured
                ? locale === 'vi'
                  ? 'Cập nhật khóa mới'
                  : 'Rotate key'
                : locale === 'vi'
                  ? 'Lưu khóa một chiều'
                  : 'Save write-only key'}
            </button>
            <span id={`${baseId}-save-byok-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Áp dụng riêng cho tài khoản đang đăng nhập của bạn.'
                : 'Applies strictly to your signed-in account.'}
            </span>

            {byokStatus.configured && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleTestByok}
                  aria-describedby={`${baseId}-test-byok-micro`}
                  data-testid="byok-test-button"
                >
                  {locale === 'vi' ? 'Kiểm tra kết nối' : 'Test connection'}
                </button>
                <span id={`${baseId}-test-byok-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Gửi một yêu cầu kiểm tra ngắn và có thể tính vào hạn mức Azure của bạn.'
                    : 'Sends a lightweight check that may count toward your Azure quota.'}
                </span>

                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={handleDisconnectByok}
                  aria-describedby={`${baseId}-disc-byok-micro`}
                  data-testid="byok-disconnect-button"
                >
                  {locale === 'vi' ? 'Ngắt kết nối khóa' : 'Disconnect key'}
                </button>
                <span id={`${baseId}-disc-byok-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Gỡ khóa khỏi tài khoản và chuyển Speaking về chế độ chấm nội dung qua bản chép lời.'
                    : 'Removes the key binding and returns Speaking to transcript content feedback.'}
                </span>
              </>
            )}
          </div>
        </form>
      </section>

      {/* 3. Usage & Quota Overview */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-quota-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-quota-h`}>
            {locale === 'vi'
              ? 'Tổng quan hạn mức sử dụng'
              : 'Usage & Quota Overview'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Tách bạch rõ hạn mức nhóm dùng chung và lượt gọi qua khóa cá nhân của bạn; hạn mức Azure thực tế phụ thuộc gói dịch vụ riêng trên tài khoản đám mây của từng người.'
              : 'Separates shared cohort capacity from your personal key usage; external Azure Speech quotas vary by subscription and region without guaranteed free hours.'}
          </small>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-quota-cap`}
          className="table-wrapper"
          style={{
            width: '100%',
            maxInlineSize: '100%',
            minInlineSize: 0,
            overflowX: 'auto',
          }}
        >
          <table className="data-table" data-testid="quota-ledger-table">
            <caption id={`${baseId}-quota-cap`}>
              {locale === 'vi'
                ? 'Hạn mức nhóm dùng chung và khóa cá nhân'
                : 'Shared cohort pool vs personal key usage'}
            </caption>
            <thead>
              <tr>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Nguồn hạn mức' : 'Quota Source'}
                </th>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Đã dùng' : 'Used'}
                </th>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Đang xử lý' : 'Reserved'}
                </th>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Khả dụng' : 'Available'}
                </th>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Xác minh' : 'Verification'}
                </th>
                <th scope="col" style={{ paddingInline: 'var(--space-3)' }}>
                  {locale === 'vi' ? 'Chu kỳ làm mới' : 'Reset Window'}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th
                  scope="row"
                  data-label={
                    locale === 'vi' ? 'Nguồn hạn mức' : 'Quota Source'
                  }
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {locale === 'vi'
                    ? 'Nhóm dùng chung (Shared)'
                    : 'Shared Cohort Pool'}
                </th>
                <td
                  data-label={locale === 'vi' ? 'Đã dùng' : 'Used'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {adapterMode === 'fixture'
                    ? quota.shared.used
                    : locale === 'vi'
                      ? 'Chưa rõ'
                      : 'Unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Đang xử lý' : 'Reserved'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {adapterMode === 'fixture'
                    ? quota.shared.reserved
                    : locale === 'vi'
                      ? 'Chưa rõ'
                      : 'Unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Khả dụng' : 'Available'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {adapterMode === 'fixture'
                    ? quota.shared.available
                    : locale === 'vi'
                      ? 'Chưa rõ'
                      : 'Unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Xác minh' : 'Verification'}
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  <span
                    className="status-badge status-badge--neutral"
                    style={{ whiteSpace: 'nowrap' }}
                  >
                    {formatVerificationLabel(quota.shared.verification, locale)}
                  </span>
                </td>
                <td
                  data-label={
                    locale === 'vi' ? 'Chu kỳ làm mới' : 'Reset Window'
                  }
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {quota.shared.resetAt ??
                    (locale === 'vi' ? 'Chưa công bố' : 'Not reported')}
                </td>
              </tr>

              <tr>
                <th
                  scope="row"
                  data-label={
                    locale === 'vi' ? 'Nguồn hạn mức' : 'Quota Source'
                  }
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {locale === 'vi'
                    ? 'Khóa cá nhân (Personal)'
                    : 'Personal Azure Key'}
                </th>
                <td
                  data-label={locale === 'vi' ? 'Đã dùng' : 'Used'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {adapterMode === 'fixture'
                    ? quota.personalByok.used
                    : locale === 'vi'
                      ? 'Chưa rõ'
                      : 'Unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Đang xử lý' : 'Reserved'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {adapterMode === 'fixture'
                    ? quota.personalByok.reserved
                    : locale === 'vi'
                      ? 'Chưa rõ'
                      : 'Unknown'}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Khả dụng' : 'Available'}
                  className="tabular-readout"
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {quota.personalByok.available ??
                    (locale === 'vi'
                      ? 'Theo tài khoản Azure riêng'
                      : 'Managed in Azure portal')}
                </td>
                <td
                  data-label={locale === 'vi' ? 'Xác minh' : 'Verification'}
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  <span
                    className="status-badge status-badge--neutral"
                    style={{ whiteSpace: 'nowrap' }}
                  >
                    {formatVerificationLabel(
                      quota.personalByok.verification,
                      locale,
                    )}
                  </span>
                </td>
                <td
                  data-label={
                    locale === 'vi' ? 'Chu kỳ làm mới' : 'Reset Window'
                  }
                  style={{ paddingInline: 'var(--space-3)' }}
                >
                  {quota.personalByok.resetAt ??
                    (locale === 'vi' ? 'Chưa công bố' : 'Not reported')}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <small className="tabular-nums">
          {locale === 'vi'
            ? `Số dịch vụ chấm đang khai báo trên máy chủ: ${capabilities?.providers.length ?? 0}.`
            : `Active scoring providers reported by server: ${capabilities?.providers.length ?? 0}.`}
        </small>
      </section>

      {/* 4. Local Device Data & Privacy Actions */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-local-data-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-local-data-h`}>
            {locale === 'vi'
              ? 'Dữ liệu trên thiết bị & Quyền xuất / xóa'
              : 'Local Device Data & Privacy Actions'}
          </h2>
          <p className="field-hint">
            {locale === 'vi'
              ? 'Kiểm kê dữ liệu học tập đang lưu trên trình duyệt này hoặc dọn sạch toàn bộ bản nháp, lịch sử và sổ từ vựng cục bộ của riêng tài khoản hiện tại.'
              : 'Inspect study records stored in this browser or wipe all local drafts, history, and vocabulary notes strictly for your active account scope.'}
          </p>
        </div>

        <div className="row-wrap">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={sessionLoading}
            onClick={() => exportDialogRef.current?.showModal()}
            aria-describedby={`${baseId}-exp-micro`}
            data-testid="open-export-dialog-button"
          >
            {locale === 'vi'
              ? 'Kiểm tra & xuất dữ liệu cá nhân'
              : 'Check & export personal data'}
          </button>
          <span id={`${baseId}-exp-micro`} className="sr-only">
            {locale === 'vi'
              ? 'Mở hộp thoại xác nhận kiểm kê bản nháp cục bộ và trạng thái xuất dữ liệu phía máy chủ.'
              : 'Opens confirmation dialog to check local study records and server export availability.'}
          </span>

          <button
            type="button"
            className="btn btn-secondary"
            disabled={sessionLoading}
            onClick={() => deleteDialogRef.current?.showModal()}
            aria-describedby={`${baseId}-del-micro`}
            data-testid="open-delete-dialog-button"
          >
            {locale === 'vi'
              ? 'Xóa dữ liệu cục bộ trên thiết bị'
              : 'Clear local data on this device'}
          </button>
          <span id={`${baseId}-del-micro`} className="sr-only">
            {locale === 'vi'
              ? 'Chỉ xóa phạm vi tài khoản hiện tại trên trình duyệt này mà không ảnh hưởng tới tài khoản khác.'
              : 'Wipes only the active account scope in this browser without affecting other users.'}
          </span>
        </div>

        {privacyActionResult && (
          <div
            className="callout-banner callout-banner--info"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-2)',
            }}
            role="status"
            data-testid="privacy-action-status"
          >
            <IconInfo size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
            <span>{privacyActionResult}</span>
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
          <div className="dialog-header">
            <h2 id={`${baseId}-exp-dlg-title`}>
              {locale === 'vi'
                ? 'Kiểm tra dữ liệu cá nhân'
                : 'Personal Data Export Check'}
            </h2>
            <button
              type="button"
              className="rail-icon-btn"
              onClick={() => exportDialogRef.current?.close()}
              aria-label={
                locale === 'vi' ? 'Đóng hộp thoại' : 'Close dialog'
              }
              aria-describedby={`${baseId}-exp-x-m`}
            >
              <IconClose size={18} />
            </button>
            <span id={`${baseId}-exp-x-m`} className="sr-only">
              {locale === 'vi'
                ? 'Đóng hộp thoại kiểm tra xuất dữ liệu.'
                : 'Closes the data export check dialog.'}
            </span>
          </div>

          <p>
            {locale === 'vi'
              ? 'Ứng dụng sẽ thống kê các bản nháp và lịch sử đang lưu trên thiết bị này, đồng thời thông báo trung thực trạng thái hỗ trợ xuất hồ sơ từ máy chủ.'
              : 'The studio will summarize your local browser drafts and history and report honest backend archive export availability.'}
          </p>

          <div
            className="row-wrap"
            style={{ justifyContent: 'flex-end', marginBlockStart: 'var(--space-2)' }}
          >
            <button
              type="button"
              className="btn btn-secondary"
              autoFocus
              onClick={() => exportDialogRef.current?.close()}
              aria-describedby={`${baseId}-exp-cancel-m`}
            >
              {locale === 'vi' ? 'Đóng' : 'Cancel'}
            </button>
            <span id={`${baseId}-exp-cancel-m`} className="sr-only">
              {locale === 'vi'
                ? 'Đóng hộp thoại không thực hiện thao tác.'
                : 'Closes dialog without running the check.'}
            </span>

            <button
              type="button"
              className="btn btn-primary"
              onClick={handleConfirmedExport}
              aria-describedby={`${baseId}-exp-confirm-m`}
              data-testid="confirm-export-button"
            >
              {locale === 'vi' ? 'Xác nhận kiểm tra' : 'Confirm export check'}
            </button>
            <span id={`${baseId}-exp-confirm-m`} className="sr-only">
              {locale === 'vi'
                ? 'Thực hiện kiểm kê dữ liệu cục bộ và báo trạng thái máy chủ thực tế.'
                : 'Summarizes local data and reports actual server capability.'}
            </span>
          </div>
        </div>
      </dialog>

      {/* Native confirmation <dialog> for Delete (autofocus on Cancel) */}
      <dialog
        ref={deleteDialogRef}
        aria-labelledby={`${baseId}-del-dlg-title`}
        onClose={() => {
          if (deleteDialogRef.current) deleteDialogRef.current.returnValue = '';
        }}
      >
        <div className="dialog-inner">
          <div className="dialog-header">
            <h2 id={`${baseId}-del-dlg-title`}>
              {locale === 'vi'
                ? 'Xóa dữ liệu cục bộ của tài khoản này?'
                : 'Clear local data for this account?'}
            </h2>
            <button
              type="button"
              className="rail-icon-btn"
              onClick={() => deleteDialogRef.current?.close()}
              aria-label={
                locale === 'vi' ? 'Đóng hộp thoại' : 'Close dialog'
              }
              aria-describedby={`${baseId}-del-x-m`}
            >
              <IconClose size={18} />
            </button>
            <span id={`${baseId}-del-x-m`} className="sr-only">
              {locale === 'vi'
                ? 'Đóng hộp thoại xác nhận xóa dữ liệu.'
                : 'Closes the local data deletion dialog.'}
            </span>
          </div>

          <p>
            {locale === 'vi'
              ? 'Thao tác này sẽ xóa ngay các bản nháp chưa nộp, lịch sử đã xem và sổ từ vựng lưu trên trình duyệt này của riêng phiên tài khoản hiện tại. Dữ liệu của các tài khoản khác trên cùng máy không bị ảnh hưởng.'
              : 'This immediately removes unsent drafts, local history, and vocabulary notes stored in this browser for your active account scope. Other accounts on this device remain untouched.'}
          </p>

          <div
            className="row-wrap"
            style={{ justifyContent: 'flex-end', marginBlockStart: 'var(--space-2)' }}
          >
            <button
              type="button"
              className="btn btn-secondary"
              autoFocus
              onClick={() => deleteDialogRef.current?.close()}
              aria-describedby={`${baseId}-del-cancel-m`}
            >
              {locale === 'vi' ? 'Giữ lại dữ liệu' : 'Keep data'}
            </button>
            <span id={`${baseId}-del-cancel-m`} className="sr-only">
              {locale === 'vi'
                ? 'Hủy thao tác xóa và giữ nguyên toàn bộ bản nháp.'
                : 'Cancels deletion and keeps all local data intact.'}
            </span>

            <button
              type="button"
              className="btn btn-danger"
              disabled={sessionLoading}
              onClick={handleConfirmedDelete}
              aria-describedby={`${baseId}-del-confirm-m`}
              data-testid="confirm-delete-button"
            >
              {locale === 'vi' ? 'Xóa dữ liệu cục bộ' : 'Clear local data'}
            </button>
            <span id={`${baseId}-del-confirm-m`} className="sr-only">
              {locale === 'vi'
                ? 'Xác nhận xóa vĩnh viễn các bản nháp chỉ lưu trên thiết bị này.'
                : 'Permanently clears device-only drafts for the active scope.'}
            </span>
          </div>
        </div>
      </dialog>
    </div>
  );
}
