'use client';

import React, { useId, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { type ThemeChoice, useLab } from '@/components/LabProvider';
import { type FixtureScenario } from '@/lib/fixture-engine';
import { UI_COPY, type UiLocale } from '@/lib/i18n';

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const {
    locale,
    setLocale,
    theme,
    setTheme,
    adapterMode,
    capabilitiesError,
    refreshCapabilities,
    session,
    sessionRole,
    handleLogout,
    fixtureScenario,
    setFixtureScenario,
  } = useLab();

  const copy = UI_COPY[locale];
  const mobileDrawerRef = useRef<HTMLDialogElement | null>(null);

  const baseId = useId();
  const skipDescId = `${baseId}-skip-desc`;
  const mobileMenuDescId = `${baseId}-menu-desc`;
  const mobileCloseDescId = `${baseId}-close-desc`;
  const langSelectId = `${baseId}-lang-select`;
  const langMicroId = `${baseId}-lang-micro`;
  const themeSelectId = `${baseId}-theme-select`;
  const themeMicroId = `${baseId}-theme-micro`;
  const mobileLangSelectId = `${baseId}-m-lang`;
  const mobileThemeSelectId = `${baseId}-m-theme`;
  const logoutMicroId = `${baseId}-logout-micro`;
  const retryCapMicroId = `${baseId}-retry-cap-micro`;
  const fixtureSelectId = `${baseId}-fixture-select`;
  const fixtureMicroId = `${baseId}-fixture-micro`;
  const navMicroId = `${baseId}-nav-micro`;

  const navItems = [
    { href: '/', label: copy.nav.overview },
    { href: '/writing/task2', label: copy.nav.writingTask2 },
    { href: '/writing', label: copy.nav.writingFull },
    { href: '/speaking', label: copy.nav.speaking },
    { href: '/mock', label: copy.nav.mock },
    { href: '/settings', label: copy.nav.connections },
    { href: '/bank', label: copy.nav.bank },
    { href: '/admin', label: copy.nav.admin },
  ];

  const openMobileDrawer = () => {
    const dlg = mobileDrawerRef.current;
    if (dlg && !dlg.open) {
      dlg.showModal();
    }
  };

  const closeMobileDrawer = () => {
    const dlg = mobileDrawerRef.current;
    if (dlg && dlg.open) {
      dlg.returnValue = '';
      dlg.close();
    }
  };

  return (
    <div className="app-shell">
      <a
        href="#main-content"
        className="skip-link visually-hidden"
        aria-describedby={skipDescId}
      >
        {copy.skipToMain}
      </a>
      <span id={skipDescId} className="visually-hidden">
        {copy.appScopeNote}
      </span>

      <header className="mobile-topbar">
        <div className="stack-sm">
          <strong>{copy.appName}</strong>
          <small>{copy.appScopeNote}</small>
        </div>
        <div className="stack-sm">
          <button
            type="button"
            className="btn"
            onClick={openMobileDrawer}
            aria-describedby={mobileMenuDescId}
            data-testid="mobile-menu-trigger"
          >
            {copy.openMenu}
          </button>
          <span id={mobileMenuDescId} className="microtext">
            {locale === 'vi'
              ? 'Mở danh sách khu vực học và tùy chọn hiển thị.'
              : 'Opens study routes and display preferences.'}
          </span>
        </div>
      </header>

      <aside className="desktop-rail" aria-label={copy.appName}>
        <div className="stack-sm">
          <strong>{copy.appName}</strong>
          <small>{copy.appScopeNote}</small>
        </div>

        <nav aria-label={copy.navLabel} aria-describedby={navMicroId}>
          <ul className="nav-list" role="list">
            {navItems.map((item) => {
              const isCurrent =
                item.href === '/'
                  ? pathname === '/'
                  : pathname === item.href || pathname.startsWith(`${item.href}/`);
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    className="nav-link"
                    aria-current={isCurrent ? 'page' : undefined}
                    aria-describedby={navMicroId}
                  >
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
          <p id={navMicroId} className="microtext">
            {locale === 'vi'
              ? 'Chuyển trang giữ nguyên bản nháp đã lưu trên thiết bị.'
              : 'Switching routes preserves your locally saved drafts.'}
          </p>
        </nav>

        <div className="stack-md">
          <div className="field-group">
            <label htmlFor={langSelectId} className="field-label">
              {copy.controls.langToggle}
            </label>
            <select
              id={langSelectId}
              name="ui_locale"
              value={locale}
              onChange={(e) => setLocale(e.target.value as UiLocale)}
              aria-describedby={langMicroId}
              data-testid="locale-select"
            >
              <option value="vi">Tiếng Việt + English</option>
              <option value="en">English Only</option>
            </select>
            <span id={langMicroId} className="microtext">
              {copy.controls.langMicrotext}
            </span>
          </div>

          <div className="field-group">
            <label htmlFor={themeSelectId} className="field-label">
              {copy.controls.themeLabel}
            </label>
            <select
              id={themeSelectId}
              name="color_scheme_pref"
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeChoice)}
              aria-describedby={themeMicroId}
              data-testid="theme-select"
            >
              <option value="system">{copy.controls.themeSystem}</option>
              <option value="light">{copy.controls.themeLight}</option>
              <option value="dark">{copy.controls.themeDark}</option>
            </select>
            <span id={themeMicroId} className="microtext">
              {copy.controls.themeMicrotext}
            </span>
          </div>

          {session ? (
            <div className="surface-box stack-sm" data-testid="active-session-card">
              <small>
                {locale === 'vi' ? 'Tài khoản đang hoạt động:' : 'Active account:'}
              </small>
              <strong>{session.user.display_name}</strong>
              <small>
                {session.user.email} ({sessionRole})
              </small>
              <button
                type="button"
                className="btn"
                onClick={() => void handleLogout()}
                aria-describedby={logoutMicroId}
                data-testid="logout-button"
              >
                {locale === 'vi' ? 'Đăng xuất' : 'Sign out'}
              </button>
              <span id={logoutMicroId} className="microtext">
                {locale === 'vi'
                  ? 'Đăng xuất sẽ xóa toàn bộ bản nháp cục bộ của tài khoản này trên thiết bị.'
                  : 'Signing out wipes all local drafts for this account on this device.'}
              </span>
            </div>
          ) : (
            <div className="surface-box stack-sm" data-testid="guest-session-card">
              <small>
                {locale === 'vi'
                  ? 'Chưa đăng nhập phiên mời (Invitation session).'
                  : 'Not signed in to an invitation session.'}
              </small>
              <Link href="/" className="btn" aria-describedby={navMicroId}>
                {locale === 'vi' ? 'Đăng nhập tại Tổng quan' : 'Sign in on Overview'}
              </Link>
            </div>
          )}
        </div>
      </aside>

      {/* Native <dialog> navigation drawer for mobile/tablet opened via showModal() */}
      <dialog
        ref={mobileDrawerRef}
        aria-labelledby={`${baseId}-drawer-title`}
        onClose={() => {
          if (mobileDrawerRef.current) mobileDrawerRef.current.returnValue = '';
        }}
      >
        <div className="dialog-inner">
          <h2 id={`${baseId}-drawer-title`}>{copy.appName}</h2>
          <nav aria-label={`${copy.navLabel} Mobile`}>
            <ul className="nav-list" role="list">
              {navItems.map((item) => {
                const isCurrent =
                  item.href === '/'
                    ? pathname === '/'
                    : pathname === item.href || pathname.startsWith(`${item.href}/`);
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      className="nav-link"
                      aria-current={isCurrent ? 'page' : undefined}
                      aria-describedby={navMicroId}
                      onClick={closeMobileDrawer}
                    >
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>

          <div className="field-group">
            <label htmlFor={mobileLangSelectId} className="field-label">
              {copy.controls.langToggle}
            </label>
            <select
              id={mobileLangSelectId}
              value={locale}
              onChange={(e) => setLocale(e.target.value as UiLocale)}
              aria-describedby={langMicroId}
            >
              <option value="vi">Tiếng Việt + English</option>
              <option value="en">English Only</option>
            </select>
          </div>

          <div className="field-group">
            <label htmlFor={mobileThemeSelectId} className="field-label">
              {copy.controls.themeLabel}
            </label>
            <select
              id={mobileThemeSelectId}
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeChoice)}
              aria-describedby={themeMicroId}
            >
              <option value="system">{copy.controls.themeSystem}</option>
              <option value="light">{copy.controls.themeLight}</option>
              <option value="dark">{copy.controls.themeDark}</option>
            </select>
          </div>

          <div className="stack-sm">
            <button
              type="button"
              className="btn"
              onClick={closeMobileDrawer}
              aria-describedby={mobileCloseDescId}
              data-testid="mobile-menu-close"
            >
              {copy.closeMenu}
            </button>
            <span id={mobileCloseDescId} className="microtext">
              {locale === 'vi'
                ? 'Nhấn Esc hoặc nút này để đóng và trả tiêu điểm về nút mở.'
                : 'Press Esc or click to close and return focus to the menu button.'}
            </span>
          </div>
        </div>
      </dialog>

      <main id="main-content" tabIndex={-1} className="main-workspace">
        <div className="stack-lg">
          {adapterMode === 'live' && capabilitiesError && (
            <section
              className="callout-box stack-sm"
              aria-labelledby={`${baseId}-unavail-heading`}
              data-testid="live-api-unavailable-banner"
            >
              <h2 id={`${baseId}-unavail-heading`}>
                {copy.apiBanner.liveUnavailableTitle}
              </h2>
              <p>{copy.apiBanner.liveUnavailableBody}</p>
              <small>
                {locale === 'vi' ? 'Mã phản hồi:' : 'Diagnostic code:'}{' '}
                <strong>{capabilitiesError.code}</strong> ({capabilitiesError.category})
              </small>
              <div className="stack-sm">
                <button
                  type="button"
                  className="btn"
                  onClick={() => void refreshCapabilities()}
                  aria-describedby={retryCapMicroId}
                  data-testid="retry-capabilities-button"
                >
                  {copy.apiBanner.retryCapabilities}
                </button>
                <span id={retryCapMicroId} className="microtext">
                  {copy.apiBanner.retryCapabilitiesMicro}
                </span>
              </div>
            </section>
          )}

          {adapterMode === 'fixture' && (
            <section
              className="surface-box stack-sm"
              aria-labelledby={`${baseId}-fixture-heading`}
              data-testid="fixture-mode-banner"
            >
              <h2 id={`${baseId}-fixture-heading`}>
                {copy.apiBanner.fixtureActiveTitle}
              </h2>
              <p>{copy.apiBanner.fixtureActiveBody}</p>
              <div className="field-group">
                <label htmlFor={fixtureSelectId} className="field-label">
                  {locale === 'vi'
                    ? 'Kịch bản kiểm thử Dev Fixture (chỉ dành cho môi trường test)'
                    : 'Dev Fixture test scenario (non-production verification only)'}
                </label>
                <select
                  id={fixtureSelectId}
                  value={fixtureScenario}
                  onChange={(e) =>
                    setFixtureScenario(e.target.value as FixtureScenario)
                  }
                  aria-describedby={fixtureMicroId}
                  data-testid="fixture-scenario-select"
                >
                  <option value="standard">standard (Nominal sw-api-v1 flow)</option>
                  <option value="quote_mismatch">
                    quote_mismatch (Observable fabricated quote on CC/LR)
                  </option>
                  <option value="overall_null">
                    overall_null (Withheld null bands pending human review)
                  </option>
                  <option value="deferred_quota">
                    deferred_quota (Quota exhausted, job deferred, zero model downgrade)
                  </option>
                  <option value="mock_experimental">
                    mock_experimental (Experimental capability blocks Mock mode)
                  </option>
                  <option value="rate_limited_429">
                    rate_limited_429 (HTTP 429 + Retry-After 30s)
                  </option>
                  <option value="dispute_unavailable">
                    dispute_unavailable (Dispute capability offline)
                  </option>
                  <option value="speaking_no_azure">
                    speaking_no_azure (No Azure Pronunciation, P is null)
                  </option>
                  <option value="unauthorized_401">
                    unauthorized_401 (HTTP 401 session expired, draft preserved)
                  </option>
                  <option value="backend_503">
                    backend_503 (HTTP 503 service unavailable)
                  </option>
                </select>
                <span id={fixtureMicroId} className="microtext">
                  {locale === 'vi'
                    ? 'Cho phép kiểm tra mọi trạng thái biên của hợp đồng sw-api-v1; bị vô hiệu hóa hoàn toàn trên bản dựng Production mặc định.'
                    : 'Simulates sw-api-v1 edge states during development; strictly disabled in default production builds.'}
                </span>
              </div>
            </section>
          )}

          {children}
        </div>
      </main>
    </div>
  );
}
