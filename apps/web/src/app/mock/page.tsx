'use client';

import React, { useId, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import {
  findFeatureCapability,
  isFeatureMockReady,
} from '@/lib/contracts';

export default function SkillMockPage() {
  const { locale, adapterMode, capabilities, fixtureEngine, session } = useLab();
  const baseId = useId();

  const [selectedSkill, setSelectedSkill] = useState<'writing' | 'speaking'>(
    'writing',
  );
  const [dailyAzureOptIn, setDailyAzureOptIn] = useState<boolean>(false);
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

  return (
    <div className="stack-lg" data-testid="skill-mock-page">
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Kiểm tra điều kiện trước bài Thi thử theo kỹ năng (Skill Mock Preflight)'
            : 'Skill Mock Preflight & Protocol Gate'}
        </h1>
        <p>
          {locale === 'vi'
            ? 'Bài thi thử chỉ đánh giá riêng một kỹ năng (Writing hoặc Speaking), ẩn toàn bộ gợi ý và không bao giờ tự động hạ cấp model khi hết hạn mức.'
            : 'Skill Mocks evaluate a single skill (Writing or Speaking) with zero hints and never silently downgrade the scoring model when quota runs out.'}
        </p>
        {adapterMode === 'fixture' && (
          <div className="callout-box" data-testid="mock-no-official-badge-notice">
            <strong>
              {locale === 'vi'
                ? 'Không gắn nhãn Band chuẩn chính thức (Dev Fixture): '
                : 'No Official Band Badge (Dev Fixture Active): '}
            </strong>
            {locale === 'vi'
              ? 'Môi trường hiện tại đang chạy dữ liệu giả lập kiểm thử phần mềm nên kết quả không bao giờ được gắn cờ điểm chuẩn hiệu chuẩn.'
              : 'Because the app is running against deterministic test fixtures, results are never labeled as calibrated or official bands.'}
          </div>
        )}
      </header>

      <fieldset
        className="control-fieldset"
        aria-describedby={`${baseId}-skill-micro`}
      >
        <legend>
          {locale === 'vi'
            ? 'Chọn kỹ năng kiểm tra điều kiện Mock'
            : 'Select skill for Mock preflight'}
        </legend>
        <div className="choice-row">
          <label className="choice-item">
            <input
              type="radio"
              name="mock_skill"
              value="writing"
              checked={selectedSkill === 'writing'}
              onChange={() => setSelectedSkill('writing')}
              aria-describedby={`${baseId}-skill-micro`}
              data-testid="mock-skill-writing"
            />
            <span>Writing Mock (Task 1: 20m / Task 2: 40m)</span>
          </label>
          <label className="choice-item">
            <input
              type="radio"
              name="mock_skill"
              value="speaking"
              checked={selectedSkill === 'speaking'}
              onChange={() => setSelectedSkill('speaking')}
              aria-describedby={`${baseId}-skill-micro`}
              data-testid="mock-skill-speaking"
            />
            <span>Speaking Mock (Parts 1-3: 11-14m)</span>
          </label>
        </div>
        <span id={`${baseId}-skill-micro`} className="microtext">
          {locale === 'vi'
            ? 'Tính năng ở trạng thái experimental không được coi là sẵn sàng cho Mock.'
            : 'Capabilities marked experimental are never treated as Mock-ready.'}
        </span>
      </fieldset>

      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-preflight-h`}
      >
        <h2 id={`${baseId}-preflight-h`}>
          {locale === 'vi'
            ? 'Bảng kiểm điều kiện giao thức & hạn mức'
            : 'Protocol, Quota & Capability Preflight'}
        </h2>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-pf-cap`}
          className="table-wrapper"
        >
          <table className="data-table" data-testid="mock-preflight-table">
            <caption id={`${baseId}-pf-cap`}>
              {locale === 'vi'
                ? 'Trạng thái sẵn sàng thực tế từ /api/v1/capabilities'
                : 'Live readiness status from /api/v1/capabilities'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Hạng mục' : 'Check'}</th>
                <th scope="col">{locale === 'vi' ? 'Trạng thái' : 'Status'}</th>
                <th scope="col">{locale === 'vi' ? 'Chi tiết xử lý' : 'Behavior'}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th
                  scope="row"
                  data-label={locale === 'vi' ? 'Hạng mục' : 'Check'}
                >
                  {locale === 'vi' ? 'Giao thức & Model' : 'Protocol & Model'}
                </th>
                <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                  <strong>{activeCap?.status ?? 'unavailable'}</strong> (Mock ready:{' '}
                  <strong>{mockReady ? 'YES' : 'NO'}</strong>)
                </td>
                <td data-label={locale === 'vi' ? 'Chi tiết xử lý' : 'Behavior'}>
                  {activeCap?.reason ??
                    (locale === 'vi'
                      ? 'Chưa kết nối được /api/v1/capabilities.'
                      : 'Capabilities endpoint unreachable.')}
                </td>
              </tr>
              <tr>
                <th
                  scope="row"
                  data-label={locale === 'vi' ? 'Hạng mục' : 'Check'}
                >
                  {locale === 'vi' ? 'Hạn mức dùng chung' : 'Shared Quota'}
                </th>
                <td
                  data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}
                  className="tabular-readout"
                >
                  {quota
                    ? `available=${quota.shared.available} (${quota.shared.verification})`
                    : locale === 'vi'
                      ? 'Chưa xác minh từ máy chủ'
                      : 'Unverified from server'}
                </td>
                <td data-label={locale === 'vi' ? 'Chi tiết xử lý' : 'Behavior'}>
                  {locale === 'vi'
                    ? 'Khi hết hạn mức hoặc thiếu model, bài làm được lưu ở trạng thái saved/deferred chứ không hạ cấp sang model yếu hơn.'
                    : 'If quota is exhausted or model is offline, submissions are saved as deferred rather than silently downgrading models.'}
                </td>
              </tr>
              <tr>
                <th
                  scope="row"
                  data-label={locale === 'vi' ? 'Hạng mục' : 'Check'}
                >
                  {locale === 'vi'
                    ? 'Chính sách Azure Speech'
                    : 'Azure Speech Policy'}
                </th>
                <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                  Daily: <strong>{dailyAzureOptIn ? 'ON' : 'OFF (Default)'}</strong> |
                  Advanced: <strong>{advancedAzureOptIn ? 'OPT-IN' : 'OFF'}</strong>
                </td>
                <td data-label={locale === 'vi' ? 'Chi tiết xử lý' : 'Behavior'}>
                  {locale === 'vi'
                    ? 'Luyện hằng ngày (Daily) tắt Azure mặc định để bảo vệ hạn mức âm thanh; chế độ Advanced chỉ bật khi bạn chủ động opt-in.'
                    : 'Daily practice keeps Azure Speech off by default; Advanced enables it only on explicit opt-in.'}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="stack-sm">
          <label className="choice-item" htmlFor={`${baseId}-adv-optin`}>
            <input
              id={`${baseId}-adv-optin`}
              type="checkbox"
              checked={advancedAzureOptIn}
              onChange={(e) => {
                setAdvancedAzureOptIn(e.target.checked);
                if (!e.target.checked) setDailyAzureOptIn(false);
              }}
              aria-describedby={`${baseId}-adv-micro`}
              data-testid="advanced-azure-optin-checkbox"
            />
            <span>
              {locale === 'vi'
                ? 'Chủ động bật (Opt-in) Azure Speech cho phiên Speaking nâng cao khi đã gắn khóa BYOK'
                : 'Explicitly opt in to Azure Speech for Advanced/Mock Speaking when personal BYOK is connected'}
            </span>
          </label>
          <span id={`${baseId}-adv-micro`} className="microtext">
            {locale === 'vi'
              ? 'Mặc định tắt ở Daily để tránh tiêu hao hạn mức ngoài ý muốn.'
              : 'Off by default in Daily mode to prevent unintended quota consumption.'}
          </span>
        </div>

        <div className="stack-sm">
          <label className="choice-item" htmlFor={`${baseId}-time-check`}>
            <input
              id={`${baseId}-time-check`}
              type="checkbox"
              checked={timeReadyChecked}
              onChange={(e) => setTimeReadyChecked(e.target.checked)}
              aria-describedby={`${baseId}-time-micro`}
              data-testid="mock-time-checkbox"
            />
            <span>
              {locale === 'vi'
                ? 'Tôi đã sẵn sàng làm bài liên tục không gợi ý trong khung giờ chuẩn của kỹ năng này.'
                : 'I have uninterrupted time ready and understand all hints are disabled in Mock mode.'}
            </span>
          </label>
          <span id={`${baseId}-time-micro`} className="microtext">
            {locale === 'vi'
              ? 'Writing Task 2 khuyến nghị 40 phút; Speaking trọn 3 phần khoảng 11 đến 14 phút.'
              : 'Recommended 40 minutes for Writing Task 2 or 11 to 14 minutes for Speaking Parts 1-3.'}
          </span>
        </div>

        <div className="stack-sm">
          <label className="choice-item" htmlFor={`${baseId}-consent-check`}>
            <input
              id={`${baseId}-consent-check`}
              type="checkbox"
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
              aria-describedby={`${baseId}-consent-micro`}
              data-testid="mock-consent-checkbox"
            />
            <span>
              {locale === 'vi'
                ? 'Tôi đồng ý quy tắc bảo toàn giao thức: nếu hết quota, giữ bài ở trạng thái deferred để chấm sau chứ không hạ model.'
                : 'I agree to strict protocol preservation: save as deferred on quota exhaustion instead of model downgrade.'}
            </span>
          </label>
          <span id={`${baseId}-consent-micro`} className="microtext">
            {locale === 'vi'
              ? 'Đảm bảo các lần thi thử luôn dùng cùng chuẩn đánh giá.'
              : 'Keeps Mock attempts comparable within the same protocol.'}
          </span>
        </div>

        {!mockReady && (
          <div
            className="callout-box"
            role="status"
            data-testid="mock-preflight-blocked-banner"
          >
            <strong>
              {locale === 'vi'
                ? `Thi thử ${selectedSkill === 'writing' ? 'Writing' : 'Speaking'} hiện đang đóng (${activeCap?.status ?? 'unavailable'}): `
                : `${selectedSkill === 'writing' ? 'Writing' : 'Speaking'} Mock is currently closed (${activeCap?.status ?? 'unavailable'}): `}
            </strong>
            {activeCap?.reason ??
              (locale === 'vi'
                ? 'Nút vào bàn thi Mock chỉ mở khi /api/v1/capabilities xác nhận status = ready và modes có bao gồm mock.'
                : 'Mock launch remains disabled until /api/v1/capabilities reports status = ready with mock included in modes.')}
          </div>
        )}

        <div className="row-wrap">
          <div className="stack-sm">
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
                  ? 'Vào bàn thi Speaking'
                  : 'Enter Speaking Desk'}
            </Link>
            <span id={`${baseId}-go-micro`} className="microtext">
              {!mockReady
                ? locale === 'vi'
                  ? 'Đang khóa theo hợp đồng sw-api-v1 vì capability chưa đạt trạng thái ready cho chế độ Mock.'
                  : 'Locked per sw-api-v1 because capability is not ready for Mock mode.'
                : locale === 'vi'
                  ? 'Tích đủ hai ô xác nhận phía trên để bắt đầu phiên làm bài không gợi ý.'
                  : 'Check both confirmation boxes above to enter the hint-free workspace.'}
            </span>
          </div>
        </div>
      </section>
    </div>
  );
}
