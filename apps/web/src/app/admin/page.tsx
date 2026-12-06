'use client';

import React, { useId } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import { CONSUMED_CONTRACT_META } from '@/contracts/openapi-types.generated';
import { SYNTHETIC_FIXTURE_ACCOUNTS } from '@/lib/fixture-engine';

export default function AdminConsolePage() {
  const { locale, adapterMode, session, sessionRole, capabilities } = useLab();
  const baseId = useId();

  // Explicit HTTP 403 handling when user lacks admin role or is unauthenticated
  if (!session || sessionRole !== 'admin') {
    return (
      <div className="stack-lg" data-testid="admin-403-forbidden">
        <header className="callout-box stack-md" role="alert">
          <h1>
            {locale === 'vi'
              ? 'Truy cập bị từ chối: Mã 403 Forbidden (Yêu cầu quyền Quản trị)'
              : 'Access Denied: HTTP 403 Forbidden (Admin Role Required)'}
          </h1>
          <p>
            {locale === 'vi'
              ? 'Tài khoản hiện tại không có quyền quản trị phòng luyện (Admin). Giao diện chặn ở phía Frontend chỉ giúp thông báo rõ ràng và không thay thế kiểm tra phân quyền bắt buộc tại Backend.'
              : 'Your current session does not hold the Admin role. Frontend route guards provide clear UX feedback only and never replace mandatory Backend RBAC authorization.'}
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
                ? 'Trong môi trường Dev Fixture, bạn có thể chọn tài khoản Synthetic Admin trên trang Tổng quan để kiểm thử giao diện này.'
                : 'In Dev Fixture mode, you can switch to the Synthetic Admin account on Overview to inspect this surface.'}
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
                <th scope="col">Provider ID</th>
                <th scope="col">Modality</th>
                <th scope="col">Status</th>
                <th scope="col">Cloud Consent</th>
                <th scope="col">BYOK Support</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {(capabilities?.providers ?? []).map((p) => (
                <tr key={p.provider_id}>
                  <th scope="row" data-label="Provider ID">
                    {p.provider_id}
                  </th>
                  <td data-label="Modality">{p.modality}</td>
                  <td data-label="Status">
                    <strong>{p.status}</strong>
                  </td>
                  <td data-label="Cloud Consent">
                    {p.requires_cloud_consent ? 'Required' : 'Not required'}
                  </td>
                  <td data-label="BYOK Support">
                    {p.supports_byok ? 'Supported' : 'No'}
                  </td>
                  <td data-label="Reason">{p.reason}</td>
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
                  <th scope="col">Display Name</th>
                  <th scope="col">Email</th>
                  <th scope="col">Role</th>
                  <th scope="col">Default Locale</th>
                </tr>
              </thead>
              <tbody>
                {SYNTHETIC_FIXTURE_ACCOUNTS.map((u) => (
                  <tr key={u.user_id}>
                    <th scope="row" data-label="Display Name">
                      {u.display_name}
                    </th>
                    <td data-label="Email">{u.email}</td>
                    <td data-label="Role">
                      <strong>{u.role}</strong>
                    </td>
                    <td data-label="Default Locale">{u.locale}</td>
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
