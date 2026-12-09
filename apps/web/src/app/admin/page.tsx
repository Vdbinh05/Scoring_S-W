'use client';

import React, { useEffect, useId, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import {
  IconAdmin,
  IconClock,
  IconInfo,
} from '@/components/StudioIcons';
import { CONSUMED_CONTRACT_META } from '@/contracts/openapi-types.generated';
import { type AdminAccessProbeResult } from '@/lib/api-client';
import { SYNTHETIC_FIXTURE_ACCOUNTS } from '@/lib/fixture-engine';

function providerStatusBadgeClass(status: string): string {
  if (status === 'ready') return 'status-badge status-badge--success';
  if (status === 'experimental') return 'status-badge status-badge--warning';
  return 'status-badge status-badge--neutral';
}

export default function AdminConsolePage() {
  const {
    locale,
    adapterMode,
    apiClient,
    session,
    sessionLoading,
    capabilities,
  } = useLab();
  const baseId = useId();

  const activeUserId = session?.user.user_id ?? null;
  const [probeState, setProbeState] = useState<{
    forUserId: string | null;
    result: AdminAccessProbeResult | 'loading';
  }>({
    forUserId: null,
    result: 'loading',
  });

  useEffect(() => {
    if (sessionLoading || !activeUserId) {
      return;
    }
    const controller = new AbortController();
    setProbeState({ forUserId: activeUserId, result: 'loading' });
    void apiClient.probeAdminAccess(controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setProbeState({ forUserId: activeUserId, result });
    });
    return () => {
      controller.abort();
    };
  }, [activeUserId, adapterMode, apiClient, sessionLoading]);

  if (sessionLoading) {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-probe-loading"
      >
        <section className="sheet-card stack-md" role="status">
          <div>
            <span className="status-badge status-badge--info">
              <IconClock size={14} />
              <span>
                {locale === 'vi' ? 'Đang kiểm tra phiên' : 'Verifying session'}
              </span>
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Đang xác minh phiên làm việc...'
                : 'Verifying Active Session...'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? 'Bảng quản trị giữ trạng thái khóa an toàn trong khi đối chiếu phiên đăng nhập với máy chủ.'
                : 'System administration remains safely locked while session authentication completes.'}
            </p>
          </div>
        </section>
      </div>
    );
  }

  // INT-004: Unauthenticated guest sees honest sign-in requirement (never a fabricated HTTP 403 badge)
  if (!session) {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-auth-required"
      >
        <section
          className="sheet-card folio-accent-rule stack-md"
          role="status"
        >
          <div>
            <span className="status-badge status-badge--info">
              <IconAdmin size={14} />
              <span>
                {locale === 'vi' ? 'Cần đăng nhập' : 'Sign-in required'}
              </span>
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Đăng nhập để kiểm tra quyền Quản trị'
                : 'Sign In Required for System Admin'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? 'Vui lòng đăng nhập bằng tài khoản được cấp quyền trên trang Tổng quan để máy chủ xác minh phân quyền thực tế.'
                : 'Please sign in with an authorized account on Overview so the server can verify administrator permissions.'}
            </p>
          </div>
          <div>
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-signin-m`}
              data-testid="admin-signin-return-overview"
            >
              {locale === 'vi'
                ? 'Đăng nhập tại Tổng quan'
                : 'Sign in on Overview'}
            </Link>
            <span id={`${baseId}-signin-m`} className="sr-only">
              {locale === 'vi'
                ? 'Quyền quản trị luôn do máy chủ xác thực, không bao giờ suy đoán từ địa chỉ email.'
                : 'Administrator privileges are verified strictly by the server, never inferred from email prefixes.'}
            </span>
          </div>
        </section>
      </div>
    );
  }

  const resolvedProbe =
    probeState.forUserId === session.user.user_id
      ? probeState.result
      : 'loading';

  if (resolvedProbe === 'loading') {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-probe-loading"
      >
        <section className="sheet-card stack-md" role="status">
          <div>
            <span className="status-badge status-badge--info">
              <IconClock size={14} />
              <span>
                {locale === 'vi'
                  ? 'Đang đối chiếu phân quyền'
                  : 'Checking authorization'}
              </span>
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Đang xác minh quyền Quản trị với máy chủ...'
                : 'Verifying Administrator Access...'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? 'Đang kiểm tra phân quyền truy cập trực tiếp từ dịch vụ quản trị.'
                : 'Checking server-enforced role authorization.'}
            </p>
          </div>
        </section>
      </div>
    );
  }

  if (resolvedProbe.status === 'unauthenticated') {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-auth-required"
      >
        <section
          className="sheet-card folio-accent-rule stack-md"
          role="alert"
        >
          <div>
            <span className="status-badge status-badge--warning">
              {locale === 'vi' ? 'HTTP 401 · Hết hạn phiên' : 'HTTP 401 · Session expired'}
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Phiên đăng nhập đã hết hạn'
                : 'Session Expired (HTTP 401)'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? 'Phiên làm việc hiện tại không còn hiệu lực trên máy chủ. Bạn hãy đăng nhập lại tại trang Tổng quan.'
                : 'Your current session cookie is no longer active on the server. Please sign in again on Overview.'}
            </p>
          </div>
          <div>
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-reauth-m`}
              data-testid="admin-signin-return-overview"
            >
              {locale === 'vi' ? 'Quay về Tổng quan' : 'Return to Overview'}
            </Link>
            <span id={`${baseId}-reauth-m`} className="sr-only">
              {locale === 'vi'
                ? 'Mở màn hình đăng nhập phiên mời tại Tổng quan.'
                : 'Returns to the Overview sign-in card.'}
            </span>
          </div>
        </section>
      </div>
    );
  }

  if (resolvedProbe.status === 'forbidden') {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-403-forbidden"
      >
        <section className="sheet-card stack-md" role="alert">
          <div>
            <span className="status-badge status-badge--warning">
              {locale === 'vi'
                ? 'HTTP 403 · Tài khoản học viên'
                : 'HTTP 403 · Learner Account'}
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Trang này chỉ dành cho Quản trị viên hệ thống'
                : 'Administrator Role Required (HTTP 403)'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? 'Tài khoản hiện tại của bạn thuộc nhóm học viên nên không mở bảng cấu hình kỹ thuật này. Không gian luyện Writing, Speaking và các bản nháp cá nhân của bạn vẫn hoạt động bình thường.'
                : 'Your signed-in account has learner permissions and does not include access to this operational console. Your Writing, Speaking, and local study drafts remain unaffected.'}
            </p>
          </div>
          <div>
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-back-m`}
              data-testid="admin-403-return-overview"
            >
              {locale === 'vi'
                ? 'Quay về Tổng quan học tập'
                : 'Return to Overview'}
            </Link>
            <span id={`${baseId}-back-m`} className="sr-only">
              {locale === 'vi'
                ? 'Quay về trang Tổng quan; trong chế độ Dev Fixture bạn có thể chuyển sang tài khoản Admin để xem trang này.'
                : 'Returns to Overview; in Dev Fixture mode you can switch to the Admin fixture account to inspect this view.'}
            </span>
          </div>
        </section>
      </div>
    );
  }

  if (resolvedProbe.status === 'unverified_gate') {
    return (
      <div
        className="stack-lg"
        style={{ width: '100%', maxWidth: '42rem', minInlineSize: 0 }}
        data-testid="admin-role-unverified-gate"
      >
        <section className="sheet-card stack-md" role="status">
          <div>
            <span className="status-badge status-badge--info">
              <IconInfo size={14} />
              <span>
                {locale === 'vi'
                  ? 'Đang khóa an toàn · sw-api-v1'
                  : 'Safely Gated · sw-api-v1'}
              </span>
            </span>
          </div>
          <div className="stack-xs">
            <h1>
              {locale === 'vi'
                ? 'Bảng Quản trị hiện đang tạm khóa trên máy chủ'
                : 'Admin Console Currently Gated on Backend'}
            </h1>
            <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
              {locale === 'vi'
                ? `Máy chủ phản hồi mã '${resolvedProbe.error.code}' (HTTP ${resolvedProbe.error.httpStatus ?? 'N/A'}): cổng quản trị chưa mở trong phiên bản sw-api-v1 hiện tại nên giao diện giữ trạng thái khóa an toàn thay vì suy đoán quyền qua email.`
                : `Backend returned '${resolvedProbe.error.code}' (HTTP ${resolvedProbe.error.httpStatus ?? 'N/A'}): admin endpoints are gated in sw-api-v1, so this surface stays safely closed rather than guessing permissions from email addresses.`}
            </p>
          </div>
          <div>
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-gate-m`}
            >
              {locale === 'vi' ? 'Quay về Tổng quan' : 'Return to Overview'}
            </Link>
            <span id={`${baseId}-gate-m`} className="sr-only">
              {locale === 'vi'
                ? 'Tự động mở khi endpoint quản trị trên máy chủ trả về 200 OK.'
                : 'Unlocks automatically once the backend admin endpoint responds 200 OK.'}
            </span>
          </div>
        </section>
      </div>
    );
  }

  return (
    <div
      className="stack-lg"
      style={{ width: '100%', maxWidth: '72rem', minInlineSize: 0 }}
      data-testid="admin-console-authorized"
    >
      <header className="stack-xs">
        <div className="row-between">
          <h1>
            {locale === 'vi'
              ? 'Quản trị hệ thống & Kiểm định hợp đồng API'
              : 'System Administration & Contract Registry'}
          </h1>
          <span className="status-badge status-badge--spruce">
            <IconAdmin size={14} />
            <span>
              {locale === 'vi' ? 'Phiên Quản trị đã xác thực' : 'Verified Admin'}
            </span>
          </span>
        </div>
        <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
          {locale === 'vi'
            ? 'Hiển thị trực tiếp danh mục dịch vụ chấm, phân quyền nhóm người dùng kiểm thử và mã băm hợp đồng sw-api-v1 thực tế mà không chèn biểu đồ hay số liệu vận hành giả định.'
            : 'Displays live sw-api-v1 provider declarations, cohort role scope, and contract checksums without synthetic telemetry gauges.'}
        </p>
      </header>

      {/* 1. Provider & Feature Capability Matrix */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-prov-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-prov-h`}>
            {locale === 'vi'
              ? 'Danh mục nhà cung cấp mô hình (/api/v1/capabilities)'
              : 'Registered Provider Matrix (/api/v1/capabilities)'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Phản ánh cấu hình dịch vụ hiện hành từ máy chủ mà không bao giờ tiết lộ khóa bí mật.'
              : 'Reflects active backend provider declarations with zero secret exposure.'}
          </small>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-prov-cap`}
          className="table-wrapper"
          style={{
            width: '100%',
            maxInlineSize: '100%',
            minInlineSize: 0,
            overflowX: 'auto',
          }}
        >
          <table className="data-table" data-testid="admin-providers-table">
            <caption id={`${baseId}-prov-cap`}>
              {locale === 'vi'
                ? 'Trạng thái các dịch vụ mô hình đã đăng ký'
                : 'Registered model providers and capability flags'}
            </caption>
            <thead>
              <tr>
                <th scope="col">
                  {locale === 'vi' ? 'Mã Provider' : 'Provider ID'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Phương thức' : 'Modality'}
                </th>
                <th scope="col">{locale === 'vi' ? 'Trạng thái' : 'Status'}</th>
                <th scope="col">
                  {locale === 'vi' ? 'Đồng ý đám mây' : 'Cloud Consent'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Khóa cá nhân' : 'BYOK Support'}
                </th>
                <th scope="col">{locale === 'vi' ? 'Ghi chú' : 'Reason'}</th>
              </tr>
            </thead>
            <tbody>
              {(capabilities?.providers ?? []).length === 0 ? (
                <tr>
                  <td colSpan={6}>
                    {locale === 'vi'
                      ? 'Máy chủ hiện chưa khai báo nhà cung cấp nào trong /api/v1/capabilities.'
                      : 'No providers are currently declared by /api/v1/capabilities.'}
                  </td>
                </tr>
              ) : (
                (capabilities?.providers ?? []).map((p) => (
                  <tr key={p.provider_id}>
                    <th
                      scope="row"
                      data-label={
                        locale === 'vi' ? 'Mã Provider' : 'Provider ID'
                      }
                      style={{
                        whiteSpace: 'nowrap',
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      {p.provider_id}
                    </th>
                    <td
                      data-label={
                        locale === 'vi' ? 'Phương thức' : 'Modality'
                      }
                      style={{
                        whiteSpace: 'nowrap',
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      {p.modality}
                    </td>
                    <td
                      data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}
                      style={{
                        whiteSpace: 'nowrap',
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      <span
                        className={providerStatusBadgeClass(p.status)}
                        style={{ whiteSpace: 'nowrap' }}
                      >
                        {p.status}
                      </span>
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Đồng ý đám mây' : 'Cloud Consent'
                      }
                      style={{
                        whiteSpace: 'nowrap',
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      {p.requires_cloud_consent
                        ? locale === 'vi'
                          ? 'Bắt buộc'
                          : 'Required'
                        : locale === 'vi'
                          ? 'Không bắt buộc'
                          : 'Not required'}
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Khóa cá nhân' : 'BYOK Support'
                      }
                      style={{
                        whiteSpace: 'nowrap',
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      {p.supports_byok
                        ? locale === 'vi'
                          ? 'Có hỗ trợ'
                          : 'Supported'
                        : locale === 'vi'
                          ? 'Không'
                          : 'No'}
                    </td>
                    <td
                      data-label={locale === 'vi' ? 'Ghi chú' : 'Reason'}
                      style={{
                        wordBreak: 'normal',
                        overflowWrap: 'normal',
                      }}
                    >
                      {p.reason}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* 2. Cohort User & Role Scope */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-role-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-role-h`}>
            {locale === 'vi'
              ? 'Phạm vi tài khoản & Vai trò phòng luyện'
              : 'Cohort Accounts & Role Scope'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Kiểm tra tách biệt quyền sở hữu dữ liệu giữa học viên và quản trị viên.'
              : 'Verifies role boundaries and per-account resource isolation.'}
          </small>
        </div>

        {adapterMode === 'live' ? (
          <div className="callout-banner callout-banner--info">
            {locale === 'vi'
              ? 'Cổng liệt kê danh sách thành viên (/api/v1/admin/users) nằm ngoài phạm vi tối thiểu của hợp đồng sw-api-v1. Đang xác thực phiên quản trị: '
              : 'User directory listing (/api/v1/admin/users) is outside the minimal sw-api-v1 contract. Active verified admin session: '}
            <strong>{session.user.email}</strong>
          </div>
        ) : (
          <div
            tabIndex={0}
            role="region"
            aria-labelledby={`${baseId}-role-cap`}
            className="table-wrapper"
          >
            <table className="data-table">
              <caption id={`${baseId}-role-cap`}>
                {locale === 'vi'
                  ? 'Tài khoản cấu hình sẵn trong môi trường Dev Fixture'
                  : 'Preconfigured Dev Fixture accounts for RBAC and BOLA checks'}
              </caption>
              <thead>
                <tr>
                  <th scope="col">
                    {locale === 'vi' ? 'Tên hiển thị' : 'Display Name'}
                  </th>
                  <th scope="col">Email</th>
                  <th scope="col">{locale === 'vi' ? 'Vai trò' : 'Role'}</th>
                  <th scope="col">
                    {locale === 'vi' ? 'Ngôn ngữ' : 'Default Locale'}
                  </th>
                </tr>
              </thead>
              <tbody>
                {SYNTHETIC_FIXTURE_ACCOUNTS.map((u) => (
                  <tr key={u.user_id}>
                    <th
                      scope="row"
                      data-label={
                        locale === 'vi' ? 'Tên hiển thị' : 'Display Name'
                      }
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      {u.display_name}
                    </th>
                    <td
                      data-label="Email"
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      {u.email}
                    </td>
                    <td
                      data-label={locale === 'vi' ? 'Vai trò' : 'Role'}
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      <span
                        className={
                          u.role === 'admin'
                            ? 'status-badge status-badge--spruce'
                            : 'status-badge status-badge--neutral'
                        }
                      >
                        {u.role}
                      </span>
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Ngôn ngữ' : 'Default Locale'
                      }
                      style={{ whiteSpace: 'nowrap' }}
                    >
                      {u.locale.toUpperCase()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 3. Protocol, Queue & Consumed OpenAPI Pin */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-proto-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-proto-h`}>
            {locale === 'vi'
              ? 'Định danh Hợp đồng API & Cơ chế Hàng đợi'
              : 'Contract Checksum & Queue Semantics'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Đối chiếu mã khóa hợp đồng OpenAPI 3.1.0 đang gắn kết với giao diện web.'
              : 'Verifies the locked OpenAPI 3.1.0 contract checksum consumed by this frontend.'}
          </small>
        </div>

        <div
          className="parchment-card folio-accent-rule stack-sm"
          style={{ padding: 'var(--space-4)' }}
          data-testid="admin-contract-pin"
        >
          <p>
            Contract ID: <strong>{CONSUMED_CONTRACT_META.contract_id}</strong>{' '}
            (OpenAPI {CONSUMED_CONTRACT_META.openapi_version})
          </p>
          <p>
            Consumed BE SHA:{' '}
            <code>{CONSUMED_CONTRACT_META.consumed_be_sha}</code>
          </p>
          <p>
            OpenAPI SHA-256:{' '}
            <code>{CONSUMED_CONTRACT_META.openapi_sha256}</code>
          </p>
          <p>
            {locale === 'vi' ? 'Cơ chế hàng đợi:' : 'Queue inspection:'}{' '}
            <span>
              {locale === 'vi'
                ? 'Không hiển thị bộ đếm hàng đợi tổng hợp; từng tiến trình chấm được truy vấn theo đúng quyền sở hữu qua GET /api/v1/jobs/{job_id}.'
                : 'Global queue depth counters are omitted; individual jobs are queried strictly per owner via GET /api/v1/jobs/{job_id}.'}
            </span>
          </p>
        </div>
      </section>

      {/* 4. Honest Capability-Gated Benchmark Lab */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-bench-h`}
        data-testid="admin-benchmark-lab"
      >
        <div className="row-between">
          <h2 id={`${baseId}-bench-h`}>
            {locale === 'vi'
              ? 'Phòng kiểm chuẩn mô hình (Benchmark Lab)'
              : 'Model Calibration & Benchmark Lab'}
          </h2>
          <span className="status-badge status-badge--warning">
            {locale === 'vi'
              ? 'Chưa mở · Capability Gated'
              : 'Capability Gated'}
          </span>
        </div>

        <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
          {locale === 'vi'
            ? 'Chức năng chạy kiểm chuẩn độ chính xác hiện đang đóng cho tới khi máy chủ gắn bộ dữ liệu chấm mẫu có bản quyền của hội đồng giám khảo. Các bài nộp mẫu trong môi trường phát triển chỉ dùng để kiểm chứng luồng phần mềm, không dùng để đo độ chính xác chấm thi IELTS.'
            : 'Calibration runs remain gated until a licensed, human-scored benchmark dataset is mounted on the backend. Synthetic development fixtures verify software behavior only and never measure scoring accuracy.'}
        </p>

        <div>
          <Link
            href="/writing/task2"
            className="btn btn-secondary"
            aria-describedby={`${baseId}-bench-m`}
          >
            {locale === 'vi'
              ? 'Mở bàn viết Task 2 để kiểm tra luồng chấm'
              : 'Open Writing Task 2 Desk'}
          </Link>
          <span id={`${baseId}-bench-m`} className="sr-only">
            {locale === 'vi'
              ? 'Chuyển sang bàn viết để kiểm tra luồng gửi bài theo hợp đồng sw-api-v1.'
              : 'Opens the Writing workspace to verify end-to-end contract submission flow.'}
          </span>
        </div>
      </section>
    </div>
  );
}
