'use client';

import React, { useId, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconCheck,
  IconClock,
  IconInfo,
  IconSettings,
  IconSpeaking,
  IconWritingTask2,
} from '@/components/StudioIcons';
import {
  type FeatureCapability,
  findFeatureCapability,
  isFeatureMockReady,
} from '@/lib/contracts';
import { type UiLocale } from '@/lib/i18n';

function formatCapabilityBadgeLabel(
  cap: FeatureCapability | undefined,
  mockReady: boolean,
  locale: UiLocale,
): string {
  if (mockReady) {
    return locale === 'vi' ? 'Sẵn sàng thi thử' : 'Mock ready';
  }
  const st = cap?.status ?? 'unavailable';
  if (st === 'experimental') {
    return locale === 'vi' ? 'Chưa mở Thi thử' : 'Mock closed';
  }
  if (st === 'ready') {
    return locale === 'vi' ? 'Chỉ mở Luyện tập' : 'Practice only';
  }
  return locale === 'vi' ? 'Tạm đóng' : 'Unavailable';
}

const VI_CAPABILITY_REASON_MAP: Record<string, string> = {
  'Rubric calibration in progress; daily and advanced practice allowed, mock blocked.':
    'Đang hiệu chuẩn tiêu chí chấm trên máy chủ; bạn vẫn có thể luyện hằng ngày và phân tích sâu bình thường trong khi phòng Thi thử tạm đóng.',
  'Task 1 rubric calibration in progress; mock blocked.':
    'Đang hiệu chuẩn tiêu chí chấm Task 1; phòng Thi thử hiện tạm đóng.',
  'Protocol ready; zero shared quota will save Mock runs in deferred state without model downgrade.':
    'Phòng thi sẵn sàng; khi hạn mức nhóm chạm mức 0, bài thi thử được giữ an toàn ở trạng thái chờ chấm (deferred) mà không hạ mô hình.',
  'Deterministic synthetic rubric fixture active for Writing Task 2.':
    'Bộ tiêu chí chấm Writing Task 2 đã sẵn sàng phục vụ phiên làm bài không gợi ý.',
  'Personal Azure Speech BYOK connected in dev fixture.':
    'Đã kết nối khóa Azure Speech cá nhân; sẵn sàng phân tích đầy đủ 4 tiêu chí Speaking bao gồm Phát âm (P).',
  'Audio capture and transcript practice active; acoustic Pronunciation (P) requires personal Azure Speech BYOK and is never inferred from text.':
    'Đã mở thu âm và luyện nội dung qua bản chép lời; để thi thử trọn 4 tiêu chí kèm Phát âm (P), bạn cần gắn khóa Azure Speech cá nhân trong Cài đặt.',
  'Mock closed until verified calibration artifact exists.':
    'Phòng Thi thử tạm đóng cho tới khi hoàn tất kiểm định bộ hiệu chuẩn trên máy chủ.',
};

function localizeCapabilityReason(
  rawReason: string | undefined,
  locale: UiLocale,
  fallbackVi: string,
  fallbackEn: string,
): string {
  if (!rawReason) {
    return locale === 'vi' ? fallbackVi : fallbackEn;
  }
  if (locale === 'vi') {
    const mapped = VI_CAPABILITY_REASON_MAP[rawReason.trim()];
    if (mapped) return mapped;
  }
  return rawReason;
}

export default function SkillMockPage() {
  const { locale, adapterMode, capabilities, fixtureEngine, session } = useLab();
  const baseId = useId();

  const [selectedSkill, setSelectedSkill] = useState<'writing' | 'speaking'>(
    'writing',
  );
  const [advancedAzureOptIn, setAdvancedAzureOptIn] = useState<boolean>(false);
  const [timeReadyChecked, setTimeReadyChecked] = useState<boolean>(false);
  const [consentChecked, setConsentChecked] = useState<boolean>(false);

  const writingT2Cap = findFeatureCapability(
    capabilities,
    'writing.task2.scoring',
    'writing',
    'task2',
  );
  const speakingCap = findFeatureCapability(
    capabilities,
    'speaking.assessment',
    'speaking',
    'speaking_full',
  );
  const activeCap = selectedSkill === 'writing' ? writingT2Cap : speakingCap;
  const mockReady = isFeatureMockReady(activeCap);
  const canLaunchMock = mockReady && timeReadyChecked && consentChecked;

  const userId = session?.user.user_id ?? 'anonymous';
  const quota = fixtureEngine?.getQuota(userId) ?? null;

  const practiceDeskHref =
    selectedSkill === 'writing' ? '/writing/task2' : '/speaking';

  return (
    <div
      className="stack-lg"
      style={{ width: '100%', maxWidth: '56rem', minInlineSize: 0 }}
      data-testid="skill-mock-page"
    >
      <header className="stack-sm">
        <div className="stack-xs">
          <h1>
            {locale === 'vi'
              ? 'Phòng chuẩn bị Thi thử theo kỹ năng'
              : 'Exam Conditions Readiness Studio'}
          </h1>
          <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
            {locale === 'vi'
              ? 'Làm bài độc lập trên từng kỹ năng (Writing hoặc Speaking) không có gợi ý cấu trúc. Khi hạn mức tạm đầy, bài làm được giữ nguyên chờ chấm sau thay vì tự hạ cấp mô hình đánh giá.'
              : 'Practice a focused single-skill sitting (Writing or Speaking) with all hints turned off. If scoring quota is busy, your attempt is safely held rather than silently downgraded.'}
          </p>
        </div>

        {adapterMode === 'fixture' && (
          <div
            className="callout-banner callout-banner--info"
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-3)',
            }}
            data-testid="mock-no-official-badge-notice"
          >
            <IconInfo size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
            <div>
              <strong>
                {locale === 'vi'
                  ? 'Lưu ý phạm vi môi trường xem trước: '
                  : 'Preview environment scope: '}
              </strong>
              <span>
                {locale === 'vi'
                  ? 'Phiên hiện tại dùng bộ dữ liệu mô phỏng nội bộ nên kết quả chỉ phục vụ trải nghiệm giao diện, không gắn nhãn điểm hiệu chuẩn hay chứng chỉ chính thức.'
                  : 'This preview runs on sample study fixtures, so feedback is never labeled as calibrated or official exam scoring.'}
              </span>
            </div>
          </div>
        )}
      </header>

      {/* Main Readiness Folio Card */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-preflight-h`}
      >
        <div className="row-between">
          <div className="stack-xs">
            <h2 id={`${baseId}-preflight-h`}>
              {locale === 'vi'
                ? 'Chọn kỹ năng & kiểm tra sẵn sàng'
                : 'Select Skill & Readiness Check'}
            </h2>
            <small>
              {locale === 'vi'
                ? 'Chọn kỹ năng bạn muốn thi thử để kiểm tra thời lượng và trạng thái phòng chấm.'
                : 'Choose your target skill to review recommended timing and scoring room availability.'}
            </small>
          </div>

          <span className="status-badge status-badge--spruce">
            <IconClock size={14} />
            <span>
              {selectedSkill === 'writing'
                ? locale === 'vi'
                  ? 'Khuyến nghị 40 phút (Task 2)'
                  : 'Recommended 40 min (Task 2)'
                : locale === 'vi'
                  ? 'Khuyến nghị 11-14 phút (Part 1-3)'
                  : 'Recommended 11-14 min (Parts 1-3)'}
            </span>
          </span>
        </div>

        <fieldset aria-describedby={`${baseId}-skill-micro`}>
          <legend className="sr-only">
            {locale === 'vi'
              ? 'Chọn kỹ năng thi thử'
              : 'Select skill for Exam Mock'}
          </legend>
          <div className="segmented-track">
            <label className="segmented-choice">
              <input
                type="radio"
                name="mock_skill"
                value="writing"
                checked={selectedSkill === 'writing'}
                onChange={() => setSelectedSkill('writing')}
                aria-describedby={`${baseId}-skill-micro`}
                data-testid="mock-skill-writing"
              />
              <IconWritingTask2 size={16} />
              <span>
                {locale === 'vi'
                  ? 'Writing · Task 2 (40 phút)'
                  : 'Writing · Task 2 (40 min)'}
              </span>
            </label>

            <label className="segmented-choice">
              <input
                type="radio"
                name="mock_skill"
                value="speaking"
                checked={selectedSkill === 'speaking'}
                onChange={() => setSelectedSkill('speaking')}
                aria-describedby={`${baseId}-skill-micro`}
                data-testid="mock-skill-speaking"
              />
              <IconSpeaking size={16} />
              <span>
                {locale === 'vi'
                  ? 'Speaking · Part 1-3 (11-14 phút)'
                  : 'Speaking · Parts 1-3 (11-14 min)'}
              </span>
            </label>
          </div>
          <span id={`${baseId}-skill-micro`} className="sr-only">
            {locale === 'vi'
              ? 'Phòng thi thử chỉ mở khi kỹ năng đã sẵn sàng đầy đủ cho chế độ Mock.'
              : 'Mock launch opens only when the selected skill is fully verified for Mock mode.'}
          </span>
        </fieldset>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-pf-cap`}
          className="table-wrapper"
          style={{
            width: '100%',
            maxInlineSize: '100%',
            minInlineSize: 0,
            overflowX: 'auto',
          }}
        >
          <table className="data-table" data-testid="mock-preflight-table">
            <caption id={`${baseId}-pf-cap`}>
              {locale === 'vi'
                ? `Tóm tắt điều kiện phòng thi ${selectedSkill === 'writing' ? 'Writing' : 'Speaking'}`
                : `${selectedSkill === 'writing' ? 'Writing' : 'Speaking'} exam room readiness summary`}
            </caption>
            <thead>
              <tr>
                <th scope="col">
                  {locale === 'vi' ? 'Hạng mục kiểm tra' : 'Readiness Item'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Trạng thái' : 'Status'}
                </th>
                <th scope="col">
                  {locale === 'vi'
                    ? 'Ý nghĩa với lượt làm bài của bạn'
                    : 'What this means for your sitting'}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th
                  scope="row"
                  data-label={
                    locale === 'vi' ? 'Hạng mục kiểm tra' : 'Readiness Item'
                  }
                >
                  {locale === 'vi' ? 'Phòng chấm Thi thử' : 'Mock Scoring Room'}
                </th>
                <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                  <span
                    className={
                      mockReady
                        ? 'status-badge status-badge--success'
                        : 'status-badge status-badge--warning'
                    }
                    style={{ whiteSpace: 'nowrap' }}
                  >
                    {mockReady ? (
                      <IconCheck size={14} />
                    ) : (
                      <IconAlert size={14} />
                    )}
                    <span>
                      {formatCapabilityBadgeLabel(activeCap, mockReady, locale)}
                    </span>
                  </span>
                </td>
                <td
                  data-label={
                    locale === 'vi'
                      ? 'Ý nghĩa với lượt làm bài của bạn'
                      : 'What this means for your sitting'
                  }
                >
                  {localizeCapabilityReason(
                    activeCap?.reason,
                    locale,
                    'Chưa kết nối được dịch vụ kiểm tra trạng thái phòng thi. Bạn vẫn có thể soạn nháp cục bộ trên bàn học.',
                    'Unable to reach the readiness service right now. Local drafting remains available on the study desk.',
                  )}
                </td>
              </tr>

              <tr>
                <th
                  scope="row"
                  data-label={
                    locale === 'vi' ? 'Hạng mục kiểm tra' : 'Readiness Item'
                  }
                >
                  {locale === 'vi' ? 'Hạn mức lượt chấm' : 'Scoring Quota'}
                </th>
                <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                  {quota ? (
                    <span
                      className={
                        quota.shared.available > 0
                          ? 'status-badge status-badge--info tabular-nums'
                          : 'status-badge status-badge--warning tabular-nums'
                      }
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      {locale === 'vi'
                        ? `Còn ${quota.shared.available} lượt nhóm`
                        : `${quota.shared.available} shared units`}
                    </span>
                  ) : (
                    <span
                      className="status-badge status-badge--neutral"
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      {locale === 'vi'
                        ? 'Đối chiếu khi nộp'
                        : 'Verified on submit'}
                    </span>
                  )}
                </td>
                <td
                  data-label={
                    locale === 'vi'
                      ? 'Ý nghĩa với lượt làm bài của bạn'
                      : 'What this means for your sitting'
                  }
                >
                  {locale === 'vi'
                    ? `${quota ? `Mức đếm hiện tại (${quota.shared.verification === 'verified' ? 'đã xác minh' : 'ước tính'}). ` : ''}Nếu hạn mức tạm đầy, bài thi của bạn được giữ an toàn ở trạng thái chờ chấm (deferred) thay vì hạ xuống mô hình chấm yếu hơn.`
                    : `${quota ? `Current pool (${quota.shared.verification}). ` : ''}If shared capacity is temporarily full, your submission is safely queued as deferred rather than scored with a weaker fallback model.`}
                </td>
              </tr>

              <tr>
                <th
                  scope="row"
                  data-label={
                    locale === 'vi' ? 'Hạng mục kiểm tra' : 'Readiness Item'
                  }
                >
                  {locale === 'vi'
                    ? 'Phân tích phát âm (Azure)'
                    : 'Pronunciation Audio'}
                </th>
                <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                  <span
                    className={
                      advancedAzureOptIn
                        ? 'status-badge status-badge--spruce'
                        : 'status-badge status-badge--neutral'
                    }
                    style={{ whiteSpace: 'nowrap' }}
                  >
                    {advancedAzureOptIn
                      ? locale === 'vi'
                        ? 'Đã bật cho Speaking'
                        : 'Opted in'
                      : locale === 'vi'
                        ? 'Tắt mặc định'
                        : 'Off by default'}
                  </span>
                </td>
                <td
                  data-label={
                    locale === 'vi'
                      ? 'Ý nghĩa với lượt làm bài của bạn'
                      : 'What this means for your sitting'
                  }
                >
                  {locale === 'vi'
                    ? 'Luyện hằng ngày luôn tắt Azure mặc định để bảo vệ hạn mức âm thanh; chỉ kích hoạt chấm Phát âm (P) khi đã kết nối khóa cá nhân và chủ động bật.'
                    : 'Daily practice keeps Azure Speech off by default to protect audio quota; acoustic Pronunciation runs only when your personal key is connected and opted in.'}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        {/* Clean Unboxed Readiness Checklist */}
        <div
          className="stack-sm"
          style={{
            paddingBlockStart: 'var(--space-3)',
            borderBlockStart: '1px solid var(--border-hairline)',
          }}
        >
          <h3>
            {locale === 'vi'
              ? 'Bảng kiểm trước giờ làm bài'
              : 'Pre-Sitting Checklist'}
          </h3>

          <label
            htmlFor={`${baseId}-adv-optin`}
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-3)',
              paddingBlock: 'var(--space-2)',
              cursor: 'pointer',
            }}
          >
            <input
              id={`${baseId}-adv-optin`}
              type="checkbox"
              style={{ marginTop: '0.15rem' }}
              checked={advancedAzureOptIn}
              onChange={(e) => setAdvancedAzureOptIn(e.target.checked)}
              aria-describedby={`${baseId}-adv-micro`}
              data-testid="advanced-azure-optin-checkbox"
            />
            <span className="stack-xs">
              <span style={{ fontWeight: 500 }}>
                {locale === 'vi'
                  ? 'Tùy chọn: Bật phân tích âm thanh Azure Speech cho phiên Speaking này (khi đã gắn khóa cá nhân)'
                  : 'Optional: Enable Azure Speech acoustic analysis for Speaking (when personal key is connected)'}
              </span>
              <small id={`${baseId}-adv-micro`}>
                {locale === 'vi'
                  ? 'Không bắt buộc đối với bài thi Writing; giữ tắt ở chế độ hằng ngày để tránh tiêu hao hạn mức ngoài ý muốn.'
                  : 'Not required for Writing; kept off by default in daily sessions to prevent unintended quota usage.'}
              </small>
            </span>
          </label>

          <label
            htmlFor={`${baseId}-time-check`}
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-3)',
              paddingBlock: 'var(--space-2)',
              cursor: 'pointer',
            }}
          >
            <input
              id={`${baseId}-time-check`}
              type="checkbox"
              style={{ marginTop: '0.15rem' }}
              checked={timeReadyChecked}
              onChange={(e) => setTimeReadyChecked(e.target.checked)}
              aria-describedby={`${baseId}-time-micro`}
              data-testid="mock-time-checkbox"
            />
            <span className="stack-xs">
              <span style={{ fontWeight: 500 }}>
                {locale === 'vi'
                  ? 'Tôi đã sắp xếp khung giờ yên tĩnh làm bài liên tục và hiểu rằng mọi gợi ý đều ẩn trong chế độ Thi thử'
                  : 'I have uninterrupted study time ready and understand all coaching hints are hidden in Mock mode'}
              </span>
              <small id={`${baseId}-time-micro`}>
                {locale === 'vi'
                  ? 'Writing Task 2 khuyến nghị 40 phút (tối thiểu 250 từ); Speaking trọn 3 phần khoảng 11 đến 14 phút.'
                  : 'Plan roughly 40 minutes for Writing Task 2 (250+ words) or 11 to 14 minutes for Speaking Parts 1-3.'}
              </small>
            </span>
          </label>

          <label
            htmlFor={`${baseId}-consent-check`}
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 'var(--space-3)',
              paddingBlock: 'var(--space-2)',
              cursor: 'pointer',
            }}
          >
            <input
              id={`${baseId}-consent-check`}
              type="checkbox"
              style={{ marginTop: '0.15rem' }}
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
              aria-describedby={`${baseId}-consent-micro`}
              data-testid="mock-consent-checkbox"
            />
            <span className="stack-xs">
              <span style={{ fontWeight: 500 }}>
                {locale === 'vi'
                  ? 'Tôi đồng ý gửi bài chấm theo đúng chuẩn Thi thử: nếu hết hạn mức, giữ bài an toàn chờ chấm sau thay vì hạ mô hình'
                  : 'I agree to cloud scoring with strict Mock preservation: hold safely if quota is busy rather than downgrading models'}
              </span>
              <small id={`${baseId}-consent-micro`}>
                {locale === 'vi'
                  ? 'Giúp kết quả giữa các lần thi thử luôn nhất quán trên cùng một tiêu chuẩn đánh giá.'
                  : 'Keeps every Mock sitting consistent under the same evaluation standard.'}
              </small>
            </span>
          </label>
        </div>

        {!mockReady && (
          <div
            className="callout-banner callout-banner--warning stack-sm"
            role="status"
            data-testid="mock-preflight-blocked-banner"
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 'var(--space-3)',
              }}
            >
              <IconAlert size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
              <div className="stack-xs">
                <strong>
                  {locale === 'vi'
                    ? `Phòng thi thử ${selectedSkill === 'writing' ? 'Writing' : 'Speaking'} hiện tạm đóng (${activeCap?.status === 'experimental' ? 'đang hiệu chuẩn' : activeCap?.status ?? 'chưa mở'})`
                    : `${selectedSkill === 'writing' ? 'Writing' : 'Speaking'} Mock room is currently closed (${activeCap?.status ?? 'unavailable'})`}
                </strong>
                <p>
                  {localizeCapabilityReason(
                    activeCap?.reason,
                    locale,
                    'Chế độ Thi thử sẽ tự mở khi dịch vụ chấm xác nhận đầy đủ điều kiện cho kỹ năng này. Trong lúc chờ, bạn vẫn có thể luyện tập hằng ngày bình thường.',
                    'Mock mode unlocks automatically once full exam scoring is enabled for this skill. You can practice freely in Daily mode in the meantime.',
                  )}
                </p>
              </div>
            </div>

            <div className="row-wrap">
              <Link
                href={practiceDeskHref}
                className="btn btn-secondary btn-sm"
                aria-describedby={`${baseId}-daily-alt-m`}
              >
                {locale === 'vi'
                  ? 'Chuyển sang Luyện hằng ngày'
                  : 'Practice in Daily mode'}
              </Link>
              <span id={`${baseId}-daily-alt-m`} className="sr-only">
                {locale === 'vi'
                  ? 'Mở bàn học ở chế độ luyện tập hằng ngày có hướng dẫn.'
                  : 'Opens the workspace in guided Daily practice mode.'}
              </span>

              {selectedSkill === 'speaking' && (
                <>
                  <Link
                    href="/settings"
                    className="btn btn-secondary btn-sm"
                    aria-describedby={`${baseId}-byok-alt-m`}
                  >
                    <IconSettings size={15} />
                    <span>
                      {locale === 'vi'
                        ? 'Kết nối khóa Azure Speech cá nhân'
                        : 'Connect personal Azure Speech key'}
                    </span>
                  </Link>
                  <span id={`${baseId}-byok-alt-m`} className="sr-only">
                    {locale === 'vi'
                      ? 'Mở trang Kết nối & Quyền riêng tư để gắn khóa Azure Speech cá nhân.'
                      : 'Opens Connections & Privacy to attach an optional personal Azure Speech key.'}
                  </span>
                </>
              )}
            </div>
          </div>
        )}

        <div
          className="row-between"
          style={{
            paddingBlockStart: 'var(--space-3)',
            borderBlockStart: '1px solid var(--border-hairline)',
          }}
        >
          <small id={`${baseId}-go-micro`}>
            {!mockReady
              ? locale === 'vi'
                ? 'Nút bắt đầu đang tạm khóa vì phòng chấm Thi thử của kỹ năng này chưa mở.'
                : 'Launch is paused until this skill reports full Mock readiness.'
              : !canLaunchMock
                ? locale === 'vi'
                  ? 'Vui lòng tích chọn hai mục thời gian và nguyên tắc thi thử phía trên để bắt đầu.'
                  : 'Check both time readiness and Mock protocol items above to begin.'
                : locale === 'vi'
                  ? 'Mọi điều kiện đã sẵn sàng cho phiên làm bài không gợi ý.'
                  : 'All checks complete for your hint-free sitting.'}
          </small>

          <Link
            href={
              selectedSkill === 'writing'
                ? '/writing/task2?mode=mock'
                : '/speaking?mode=mock'
            }
            className="btn btn-primary"
            aria-disabled={!canLaunchMock}
            onClick={(e) => {
              if (!canLaunchMock) {
                e.preventDefault();
              }
            }}
            aria-describedby={`${baseId}-go-micro`}
            data-testid="launch-mock-button"
          >
            {selectedSkill === 'writing'
              ? locale === 'vi'
                ? 'Vào bàn thi Writing Mock'
                : 'Enter Writing Mock Desk'
              : locale === 'vi'
                ? 'Vào phòng thi Speaking Mock'
                : 'Enter Speaking Mock Studio'}
          </Link>
        </div>
      </section>
    </div>
  );
}
