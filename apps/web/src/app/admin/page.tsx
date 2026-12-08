'use client';

import React, { useEffect, useId, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import { CONSUMED_CONTRACT_META } from '@/contracts/openapi-types.generated';
import { type AdminAccessProbeResult } from '@/lib/api-client';
import { SYNTHETIC_FIXTURE_ACCOUNTS } from '@/lib/fixture-engine';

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
      <div className="stack-lg" data-testid="admin-probe-loading">
        <header className="surface-box stack-md">
          <h1>
            {locale === 'vi'
              ? 'Đang xác minh phiên đăng nhập...'
              : 'Verifying Active Session...'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Hệ thống giữ trạng thái khóa (fail-closed) cho tới khi xác thực xong với máy chủ.'
              : 'Admin surfaces remain fail-closed while session authentication completes.'}
          </p>
        </header>
      </div>
    );
  }

  // INT-004: Unauthenticated guest sees honest sign-in requirement (never a fabricated HTTP 403 badge)
  if (!session) {
    return (
      <div className="stack-lg" data-testid="admin-auth-required">
        <header className="callout-box stack-md" role="status">
          <h1>
            {locale === 'vi'
              ? 'Yêu cầu đăng nhập phiên mời (Chưa xác thực tài khoản)'
              : 'Sign-In Required (Unauthenticated Session)'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Bạn cần đăng nhập bằng tài khoản được cấp quyền Quản trị để máy chủ kiểm tra phân quyền RBAC thực tế.'
              : 'Sign in with an authorized account on Overview so the backend can verify RBAC permissions.'}
          </p>
          <div className="stack-sm">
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
            <span id={`${baseId}-signin-m`} className="microtext">
              {locale === 'vi'
                ? 'Không bao giờ đoán quyền quản trị từ tiền tố địa chỉ email ở phía trình duyệt.'
                : 'Admin privileges are never inferred from client-side email prefixes.'}
            </span>
          </div>
        </header>
      </div>
    );
  }

  const resolvedProbe =
    probeState.forUserId === session.user.user_id
      ? probeState.result
      : 'loading';

  if (resolvedProbe === 'loading') {
    return (
      <div className="stack-lg" data-testid="admin-probe-loading">
        <header className="surface-box stack-md">
          <h1>
            {locale === 'vi'
              ? 'Đang kiểm tra phân quyền Quản trị với máy chủ...'
              : 'Verifying Admin Authorization with Backend...'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Đang đối chiếu quyền truy cập thực tế qua endpoint quản trị của máy chủ.'
              : 'Checking server-enforced RBAC authorization.'}
          </p>
        </header>
      </div>
    );
  }

  if (resolvedProbe.status === 'unauthenticated') {
    return (
      <div className="stack-lg" data-testid="admin-auth-required">
        <header className="callout-box stack-md" role="alert">
          <h1>
            {locale === 'vi'
              ? 'Phiên đăng nhập đã hết hạn (Mã 401 Unauthenticated)'
              : 'Session Expired (HTTP 401 Unauthenticated)'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Máy chủ từ chối xác thực phiên hiện tại. Vui lòng đăng nhập lại trên trang Tổng quan.'
              : 'The server rejected the current session cookie. Please sign in again on Overview.'}
          </p>
          <div className="stack-sm">
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-reauth-m`}
            >
              {locale === 'vi' ? 'Quay về Tổng quan' : 'Return to Overview'}
            </Link>
            <span id={`${baseId}-reauth-m`} className="microtext">
              {locale === 'vi'
                ? 'Chuyển về màn hình đăng nhập phiên mời.'
                : 'Returns to the invitation sign-in panel.'}
            </span>
          </div>
        </header>
      </div>
    );
  }

  if (resolvedProbe.status === 'forbidden') {
    return (
      <div className="stack-lg" data-testid="admin-403-forbidden">
        <header className="callout-box stack-md" role="alert">
          <h1>
            {locale === 'vi'
              ? 'Truy cập bị từ chối: Mã 403 Forbidden (Máy chủ từ chối quyền Quản trị)'
              : 'Access Denied: HTTP 403 Forbidden (Server Rejected Admin Role)'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Máy chủ xác nhận tài khoản hiện tại không có quyền quản trị phòng luyện (Admin). Giao diện tuyệt đối không suy đoán quyền từ tên email.'
              : 'The backend confirmed your active session does not hold the Admin role. Client email prefixes never grant admin access.'}
          </p>
          <div className="stack-sm">
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-back-m`}
              data-testid="admin-403-return-overview"
            >
              {locale === 'vi'
                ? 'Quay về Tổng quan / Chuyển tài khoản'
                : 'Return to Overview / Switch Account'}
            </Link>
            <span id={`${baseId}-back-m`} className="microtext">
              {locale === 'vi'
                ? 'Trong môi trường Dev Fixture, bạn có thể chọn tài khoản có vai trò Admin trên trang Tổng quan để kiểm thử.'
                : 'In Dev Fixture mode, switch to an Admin-role account on Overview to inspect this surface.'}
            </span>
          </div>
        </header>
      </div>
    );
  }

  if (resolvedProbe.status === 'unverified_gate') {
    return (
      <div className="stack-lg" data-testid="admin-role-unverified-gate">
        <header className="callout-box stack-md" role="status">
          <h1>
            {locale === 'vi'
              ? 'Bảng Quản trị đang khóa an toàn (Capability Disabled / Chưa mở trường Role trong sw-api-v1)'
              : 'Admin Console Fail-Closed (Backend Capability Gated in sw-api-v1)'}
          </h1>
          <p>
            {locale === 'vi'
              ? `Máy chủ phản hồi mã '${resolvedProbe.error.code}' (HTTP ${resolvedProbe.error.httpStatus ?? 'N/A'}): route quản trị chưa bật trong v1 và UserSummary của sw-api-v1 không trả về trường role, nên giao diện giữ chế độ khóa an toàn thay vì đoán quyền qua email.`
              : `Backend returned '${resolvedProbe.error.code}' (HTTP ${resolvedProbe.error.httpStatus ?? 'N/A'}): admin endpoints are gated in v1 and sw-api-v1 UserSummary omits role, so this console remains fail-closed rather than guessing from email prefixes.`}
          </p>
          <div className="stack-sm">
            <Link
              href="/"
              className="btn btn-primary"
              aria-describedby={`${baseId}-gate-m`}
            >
              {locale === 'vi' ? 'Quay về Tổng quan' : 'Return to Overview'}
            </Link>
            <span id={`${baseId}-gate-m`} className="microtext">
              {locale === 'vi'
                ? 'Sẵn sàng mở tự động khi hợp đồng API bổ sung trường role hoặc bật route admin.'
                : 'Unlocks automatically once backend admin capability responds 200 OK.'}
            </span>
          </div>
        </header>
      </div>
    );
  }

  return (
    <div className="stack-lg" data-testid="admin-console-authorized">
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Bảng điều hành Quản trị & Kiểm định giao thức (Admin Console)'
            : 'Admin Console & Protocol Verification Registry'}
        </h1>
        <p>
          {locale === 'vi'
            ? 'Nguyên tắc trung thực: Tuyệt đối không hiển thị số liệu giả lập về độ chính xác AI, % CPU, biểu đồ người dùng hay hạn mức demo. Mọi bảng bên dưới phản ánh đúng hợp đồng sw-api-v1 và capability thực tế.'
            : 'Zero-slop integrity rule: No fabricated accuracy percentages, fake CPU gauges, demo user charts, or synthetic quota widgets are rendered here. All panels reflect real sw-api-v1 contract and capability states.'}
        </p>
      </header>

      {/* 1. Provider & Feature Capability Matrix */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-prov-h`}
      >
        <h2 id={`${baseId}-prov-h`}>
          {locale === 'vi'
            ? 'Trạng thái Provider & Hạn mức từ /api/v1/capabilities'
            : 'Provider & Capability Matrix (/api/v1/capabilities)'}
        </h2>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-prov-cap`}
          className="table-wrapper"
        >
          <table className="data-table" data-testid="admin-providers-table">
            <caption id={`${baseId}-prov-cap`}>
              {locale === 'vi'
                ? 'Các nhà cung cấp mô hình được khai báo (không bao giờ lộ khóa bí mật)'
                : 'Registered model providers (sanitized, zero secrets exposed)'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Mã Provider' : 'Provider ID'}</th>
                <th scope="col">{locale === 'vi' ? 'Phương thức' : 'Modality'}</th>
                <th scope="col">{locale === 'vi' ? 'Trạng thái' : 'Status'}</th>
                <th scope="col">
                  {locale === 'vi' ? 'Đồng ý đám mây' : 'Cloud Consent'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Hỗ trợ BYOK' : 'BYOK Support'}
                </th>
                <th scope="col">{locale === 'vi' ? 'Chi tiết' : 'Reason'}</th>
              </tr>
            </thead>
            <tbody>
              {(capabilities?.providers ?? []).map((p) => (
                <tr key={p.provider_id}>
                  <th
                    scope="row"
                    data-label={locale === 'vi' ? 'Mã Provider' : 'Provider ID'}
                  >
                    {p.provider_id}
                  </th>
                  <td data-label={locale === 'vi' ? 'Phương thức' : 'Modality'}>
                    {p.modality}
                  </td>
                  <td data-label={locale === 'vi' ? 'Trạng thái' : 'Status'}>
                    <strong>{p.status}</strong>
                  </td>
                  <td
                    data-label={
                      locale === 'vi' ? 'Đồng ý đám mây' : 'Cloud Consent'
                    }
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
                      locale === 'vi' ? 'Hỗ trợ BYOK' : 'BYOK Support'
                    }
                  >
                    {p.supports_byok
                      ? locale === 'vi'
                        ? 'Có hỗ trợ'
                        : 'Supported'
                      : locale === 'vi'
                        ? 'Không'
                        : 'No'}
                  </td>
                  <td data-label={locale === 'vi' ? 'Chi tiết' : 'Reason'}>
                    {p.reason}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 2. Cohort User & Role Scope */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-role-h`}
      >
        <h2 id={`${baseId}-role-h`}>
          {locale === 'vi'
            ? 'Phân quyền thành viên phòng luyện (User & Role Scope)'
            : 'Invitation Cohort User & Role Scope'}
        </h2>
        {adapterMode === 'live' ? (
          <div className="callout-box">
            {locale === 'vi'
              ? 'Trạng thái trung thực: Route liệt kê danh sách người dùng phía máy chủ (/api/v1/admin/users) chưa nằm trong giao kèo tối thiểu sw-api-v1. Đang xác thực phiên quản trị: '
              : 'Honest capability status: Backend user listing (/api/v1/admin/users) is outside the minimal sw-api-v1 contract. Active admin session: '}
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
                  ? 'Các tài khoản Synthetic cấu hình sẵn trong môi trường kiểm thử'
                  : 'Configured synthetic fixture accounts for RBAC and BOLA verification'}
              </caption>
              <thead>
                <tr>
                  <th scope="col">
                    {locale === 'vi' ? 'Tên hiển thị' : 'Display Name'}
                  </th>
                  <th scope="col">Email</th>
                  <th scope="col">{locale === 'vi' ? 'Vai trò' : 'Role'}</th>
                  <th scope="col">
                    {locale === 'vi' ? 'Ngôn ngữ mặc định' : 'Default Locale'}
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
                    >
                      {u.display_name}
                    </th>
                    <td data-label="Email">{u.email}</td>
                    <td data-label={locale === 'vi' ? 'Vai trò' : 'Role'}>
                      <strong>{u.role}</strong>
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Ngôn ngữ mặc định' : 'Default Locale'
                      }
                    >
                      {u.locale}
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
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-proto-h`}
      >
        <h2 id={`${baseId}-proto-h`}>
          {locale === 'vi'
            ? 'Sổ đăng ký Giao thức, Hàng đợi & Mã băm Hợp đồng (Protocol & Queue)'
            : 'Protocol Pin, Queue Semantics & Consumed Contract Checksum'}
        </h2>
        <div className="callout-box stack-sm" data-testid="admin-contract-pin">
          <p>
            Contract ID: <strong>{CONSUMED_CONTRACT_META.contract_id}</strong> (OpenAPI{' '}
            {CONSUMED_CONTRACT_META.openapi_version})
          </p>
          <p>
            Consumed BE SHA: <code>{CONSUMED_CONTRACT_META.consumed_be_sha}</code>
          </p>
          <p>
            OpenAPI SHA-256: <code>{CONSUMED_CONTRACT_META.openapi_sha256}</code>
          </p>
          <p>
            Queue Telemetry:{' '}
            <strong>
              {locale === 'vi'
                ? 'Không hiển thị số đếm giả; từng job được tra cứu trực tiếp qua GET /api/v1/jobs/{job_id} theo quyền sở hữu.'
                : 'No synthetic queue depth metrics; individual jobs are queried via owner-scoped GET /api/v1/jobs/{job_id}.'}
            </strong>
          </p>
        </div>
      </section>

      {/* 4. Benchmark Lab Gate */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-bench-h`}
        data-testid="admin-benchmark-lab"
      >
        <h2 id={`${baseId}-bench-h`}>
          {locale === 'vi'
            ? 'Phòng kiểm chuẩn mô hình (Benchmark Lab - Capability Blocked)'
            : 'Benchmark Lab (Capability-Gated Calibration Surface)'}
        </h2>
        <p>
          {locale === 'vi'
            ? 'Trạng thái hiện tại: Chưa kích hoạt chạy đo độ chính xác (capability_blocked). Theo quy tắc học thuật của dự án, bài nộp synthetic và người học giả lập chỉ dùng để kiểm thử phần mềm và tuyệt đối không được dùng để công bố độ chính xác (accuracy / QWK / MAE) của mô hình chấm IELTS.'
            : 'Current status: Calibration run is capability-blocked until a licensed, human-scored benchmark cohort is mounted on the backend. Per project policy, synthetic learner submissions test software behavior only and never measure scoring accuracy.'}
        </p>
        <div className="stack-sm">
          <Link
            href="/writing/task2"
            className="btn"
            aria-describedby={`${baseId}-bench-m`}
          >
            {locale === 'vi'
              ? 'Mở bàn viết để kiểm tra luồng hợp đồng'
              : 'Open Writing Desk for contract verification'}
          </Link>
          <span id={`${baseId}-bench-m`} className="microtext">
            {locale === 'vi'
              ? 'Không có nút chạy benchmark giả trên dữ liệu mẫu.'
              : 'Zero fake benchmark run buttons or fabricated QWK charts.'}
          </span>
        </div>
      </section>
    </div>
  );
}
