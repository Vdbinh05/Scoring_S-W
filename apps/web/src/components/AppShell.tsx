'use client';

import React, { useEffect, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { type ThemeChoice, useLab } from '@/components/LabProvider';
import {
  IconAdmin,
  IconAlert,
  IconBank,
  IconClose,
  IconInfo,
  IconLogOut,
  IconMenu,
  IconMock,
  IconOverview,
  IconRailToggle,
  IconRefresh,
  IconSettings,
  IconSpeaking,
  IconWritingFull,
  IconWritingTask2,
  type StudioIconProps,
} from '@/components/StudioIcons';
import { type FixtureScenario } from '@/lib/fixture-engine';
import { localizeApiErrorMessage, UI_COPY, type UiLocale } from '@/lib/i18n';
import { resolveActiveNavHref } from '@/lib/nav-utils';

interface NavRouteItem {
  href: string;
  label: string;
  group: 'study' | 'system';
  Icon: React.ComponentType<StudioIconProps>;
}

const OPERATE_FOCUS_ROUTES = new Set([
  '/writing',
  '/writing/task2',
  '/speaking',
]);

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
    logoutPending,
    logoutError,
    sessionLocked,
    dismissLogoutError,
    handleLogout,
    fixtureScenario,
    setFixtureScenario,
  } = useLab();

  const copy = UI_COPY[locale];
  const mobileDrawerRef = useRef<HTMLDialogElement | null>(null);

  const baseId = useId();
  const skipDescId = `${baseId}-skip-desc`;
  const railToggleDescId = `${baseId}-rail-toggle-desc`;
  const mobileMenuDescId = `${baseId}-menu-desc`;
  const mobileCloseDescId = `${baseId}-close-desc`;
  const langSelectId = `${baseId}-lang-select`;
  const langMicroId = `${baseId}-lang-micro`;
  const themeSelectId = `${baseId}-theme-select`;
  const themeMicroId = `${baseId}-theme-micro`;
  const mobileLangSelectId = `${baseId}-m-lang`;
  const mobileThemeSelectId = `${baseId}-m-theme`;
  const logoutMicroId = `${baseId}-logout-micro`;
  const retryLogoutMicroId = `${baseId}-retry-logout-micro`;
  const unlockLogoutMicroId = `${baseId}-unlock-logout-micro`;
  const retryCapMicroId = `${baseId}-retry-cap-micro`;
  const fixtureHeadingId = `${baseId}-fixture-heading`;
  const fixtureSelectId = `${baseId}-fixture-select`;
  const fixtureMicroId = `${baseId}-fixture-micro`;
  const navMicroId = `${baseId}-nav-micro`;
  const mobileNavMicroId = `${baseId}-m-nav-micro`;
  const mobileLangMicroId = `${baseId}-m-lang-micro`;
  const mobileThemeMicroId = `${baseId}-m-theme-micro`;
  const mobileLogoutMicroId = `${baseId}-m-logout-micro`;
  const drawerTitleId = `${baseId}-drawer-title`;

  const navItems: readonly NavRouteItem[] = [
    {
      href: '/',
      label: copy.nav.overview,
      group: 'study',
      Icon: IconOverview,
    },
    {
      href: '/writing/task2',
      label: copy.nav.writingTask2,
      group: 'study',
      Icon: IconWritingTask2,
    },
    {
      href: '/writing',
      label: copy.nav.writingFull,
      group: 'study',
      Icon: IconWritingFull,
    },
    {
      href: '/speaking',
      label: copy.nav.speaking,
      group: 'study',
      Icon: IconSpeaking,
    },
    {
      href: '/bank',
      label: copy.nav.bank,
      group: 'study',
      Icon: IconBank,
    },
    {
      href: '/mock',
      label: copy.nav.mock,
      group: 'study',
      Icon: IconMock,
    },
    {
      href: '/settings',
      label: copy.nav.connections,
      group: 'system',
      Icon: IconSettings,
    },
    {
      href: '/admin',
      label: copy.nav.admin,
      group: 'system',
      Icon: IconAdmin,
    },
  ];

  const studyNavItems = navItems.filter((item) => item.group === 'study');
  const systemNavItems = navItems.filter((item) => item.group === 'system');

  const activeNavHref = resolveActiveNavHref(
    pathname,
    navItems.map((item) => item.href),
  );
  const activeNavLabel =
    navItems.find((item) => item.href === activeNavHref)?.label ??
    copy.nav.overview;

  const activeRouteKey = activeNavHref ?? pathname ?? '/';
  const defaultCompactForRoute = OPERATE_FOCUS_ROUTES.has(activeRouteKey);
  const [railOverride, setRailOverride] = useState<{
    route: string;
    compact: boolean;
  } | null>(null);

  const isCompactRail =
    railOverride && railOverride.route === activeRouteKey
      ? railOverride.compact
      : defaultCompactForRoute;

  const toggleRail = () => {
    setRailOverride({
      route: activeRouteKey,
      compact: !isCompactRail,
    });
  };

  const railToggleLabel = isCompactRail ? copy.rail.expand : copy.rail.collapse;
  const logoutLabel = logoutPending
    ? locale === 'vi'
      ? 'Đang đăng xuất...'
      : 'Signing out...'
    : locale === 'vi'
      ? 'Đăng xuất'
      : 'Sign out';
  const signInLabel =
    locale === 'vi' ? 'Đăng nhập tại Tổng quan' : 'Sign in on Overview';

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const lockedTitle =
      locale === 'vi' ? 'Phiên làm việc đã khóa' : 'Workspace Locked';
    const currentTitle = sessionLocked ? lockedTitle : activeNavLabel;
    document.title = `${currentTitle} | ${copy.appName}`;
  }, [activeNavLabel, copy.appName, locale, sessionLocked]);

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

  const renderDesktopNavGroup = (
    groupLabel: string,
    items: readonly NavRouteItem[],
  ) => (
    <div className="nav-group">
      <div className="nav-group-label rail-label-only">{groupLabel}</div>
      <ul className="nav-list" role="list">
        {items.map((item) => {
          const isCurrent = activeNavHref === item.href;
          const ItemIcon = item.Icon;
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                className="nav-link"
                title={item.label}
                aria-current={isCurrent ? 'page' : undefined}
                aria-describedby={navMicroId}
              >
                <span className="nav-link-icon">
                  <ItemIcon size={18} />
                </span>
                <span className="rail-sr-compact">{item.label}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );

  const renderMobileNavGroup = (
    groupLabel: string,
    items: readonly NavRouteItem[],
  ) => (
    <div className="nav-group">
      <div className="nav-group-label">{groupLabel}</div>
      <ul className="nav-list" role="list">
        {items.map((item) => {
          const isCurrent = activeNavHref === item.href;
          const ItemIcon = item.Icon;
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                className="nav-link"
                aria-current={isCurrent ? 'page' : undefined}
                aria-describedby={mobileNavMicroId}
                onClick={closeMobileDrawer}
              >
                <span className="nav-link-icon">
                  <ItemIcon size={18} />
                </span>
                <span>{item.label}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );

  return (
    <div
      className="app-shell studio-shell"
      data-rail={isCompactRail ? 'compact' : 'expanded'}
    >
      <a
        href="#main-content"
        className="skip-link visually-hidden"
        aria-describedby={skipDescId}
      >
        {copy.skipToMain}
      </a>
      <span id={skipDescId} className="sr-only">
        {copy.appScopeNote}
      </span>

      {/* Single-row 52px mobile topbar (< 64em) */}
      <header className="mobile-topbar">
        <div className="mobile-topbar-brand">
          <span className="brand-mark" aria-hidden="true">
            SW
          </span>
          <span className="mobile-route-title">{activeNavLabel}</span>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={openMobileDrawer}
          aria-label={copy.openMenu}
          aria-describedby={mobileMenuDescId}
          data-testid="mobile-menu-trigger"
        >
          <IconMenu size={18} />
          <span>{locale === 'vi' ? 'Menu' : 'Menu'}</span>
        </button>
        <span id={mobileMenuDescId} className="sr-only">
          {locale === 'vi'
            ? 'Mở danh sách khu vực luyện tập và tùy chọn hiển thị.'
            : 'Opens study routes and display preferences.'}
        </span>
      </header>

      {/* Adaptive Desktop Studio Rail (240px expanded / 60px focus mode) */}
      <aside
        className={
          isCompactRail
            ? 'desktop-rail desktop-rail--compact'
            : 'desktop-rail'
        }
        aria-label={copy.appName}
      >
        <div className="rail-top">
          <div className="rail-brand-row">
            <Link
              href="/"
              className="brand-lockup"
              title={copy.appName}
              aria-describedby={navMicroId}
            >
              <span className="brand-mark" aria-hidden="true">
                SW
              </span>
              <span className="brand-text rail-sr-compact">
                <strong className="brand-title">{copy.appName}</strong>
                <span className="brand-subtitle rail-label-only">
                  {copy.appScopeNote}
                </span>
              </span>
            </Link>
            <button
              type="button"
              className="rail-icon-btn"
              onClick={toggleRail}
              aria-expanded={!isCompactRail}
              aria-label={railToggleLabel}
              title={railToggleLabel}
              aria-describedby={railToggleDescId}
              data-testid="rail-toggle-button"
            >
              <IconRailToggle
                size={18}
                style={
                  isCompactRail ? { transform: 'scaleX(-1)' } : undefined
                }
              />
            </button>
            <span id={railToggleDescId} className="sr-only">
              {railToggleLabel}
            </span>
          </div>

          <nav aria-label={copy.navLabel} aria-describedby={navMicroId}>
            {renderDesktopNavGroup(copy.navGroups.study, studyNavItems)}
            {renderDesktopNavGroup(copy.navGroups.system, systemNavItems)}
            <span id={navMicroId} className="sr-only">
              {locale === 'vi'
                ? 'Chuyển trang giữ nguyên bản nháp đã lưu trên thiết bị.'
                : 'Switching routes preserves your locally saved drafts.'}
            </span>
          </nav>
        </div>

        <div className="rail-footer">
          <div className="rail-prefs-grid">
            <div className="rail-pref-item">
              <label
                htmlFor={langSelectId}
                className="rail-pref-label rail-sr-compact"
              >
                {locale === 'vi' ? 'Ngôn ngữ' : 'Language'}
              </label>
              <select
                id={langSelectId}
                name="ui_locale"
                className="rail-compact-select"
                value={locale}
                onChange={(e) => setLocale(e.target.value as UiLocale)}
                aria-label={copy.controls.langToggle}
                title={copy.controls.langToggle}
                aria-describedby={langMicroId}
                data-testid="locale-select"
              >
                <option value="vi">
                  {isCompactRail ? 'VI' : 'Tiếng Việt'}
                </option>
                <option value="en">
                  {isCompactRail ? 'EN' : 'English'}
                </option>
              </select>
              <span id={langMicroId} className="sr-only">
                {copy.controls.langMicrotext}
              </span>
            </div>

            <div className="rail-pref-item">
              <label
                htmlFor={themeSelectId}
                className="rail-pref-label rail-sr-compact"
              >
                {locale === 'vi' ? 'Giao diện' : 'Theme'}
              </label>
              <select
                id={themeSelectId}
                name="color_scheme_pref"
                className="rail-compact-select"
                value={theme}
                onChange={(e) => setTheme(e.target.value as ThemeChoice)}
                aria-label={copy.controls.themeLabel}
                title={copy.controls.themeLabel}
                aria-describedby={themeMicroId}
                data-testid="theme-select"
              >
                <option value="system">
                  {isCompactRail ? 'Auto' : copy.controls.themeSystem}
                </option>
                <option value="light">
                  {isCompactRail
                    ? locale === 'vi'
                      ? 'Sáng'
                      : 'Light'
                    : copy.controls.themeLight}
                </option>
                <option value="dark">
                  {isCompactRail
                    ? locale === 'vi'
                      ? 'Tối'
                      : 'Dark'
                    : copy.controls.themeDark}
                </option>
              </select>
              <span id={themeMicroId} className="sr-only">
                {copy.controls.themeMicrotext}
              </span>
            </div>
          </div>

          {session ? (
            <div
              className="session-rail-card"
              data-testid="active-session-card"
            >
              <div className="session-identity rail-sr-compact">
                <strong className="session-name">
                  {session.user.display_name}
                </strong>
                <div className="session-email-row">
                  <span data-testid="rail-signed-in-email">{session.user.email}</span>
                  {sessionRole !== 'unverified' ? (
                    <span>{` · ${sessionRole}`}</span>
                  ) : null}
                </div>
              </div>
              <button
                type="button"
                className={isCompactRail ? 'rail-icon-btn' : 'btn btn-sm'}
                disabled={logoutPending}
                onClick={() => void handleLogout()}
                aria-label={logoutLabel}
                title={logoutLabel}
                aria-describedby={logoutMicroId}
                data-testid="logout-button"
              >
                <IconLogOut size={16} />
                <span className="rail-sr-compact">{logoutLabel}</span>
              </button>
              <span id={logoutMicroId} className="sr-only">
                {locale === 'vi'
                  ? 'Chỉ xóa bản nháp cục bộ sau khi máy chủ xác nhận đã thu hồi phiên đăng nhập.'
                  : 'Clears local drafts for this account only after the server confirms session sign-out.'}
              </span>
            </div>
          ) : (
            <div
              className="session-rail-card"
              data-testid="guest-session-card"
            >
              <small className="rail-label-only">
                {locale === 'vi'
                  ? 'Chưa đăng nhập phiên mời'
                  : 'Not signed in yet'}
              </small>
              <Link
                href="/"
                className={isCompactRail ? 'rail-icon-btn' : 'btn btn-sm'}
                title={signInLabel}
                aria-describedby={navMicroId}
              >
                <IconOverview size={16} />
                <span className="rail-sr-compact">{signInLabel}</span>
              </Link>
            </div>
          )}
        </div>
      </aside>

      {/* Native <dialog> navigation drawer for mobile/tablet opened via showModal() */}
      <dialog
        ref={mobileDrawerRef}
        className="nav-drawer mobile-drawer"
        aria-labelledby={drawerTitleId}
        onClick={(e) => {
          if (e.target === mobileDrawerRef.current) {
            closeMobileDrawer();
          }
        }}
        onClose={() => {
          if (mobileDrawerRef.current) mobileDrawerRef.current.returnValue = '';
        }}
      >
        <div className="nav-drawer-inner">
          <div className="dialog-header">
            <div className="brand-lockup">
              <span className="brand-mark" aria-hidden="true">
                SW
              </span>
              <div className="brand-text">
                <h2 id={drawerTitleId} className="brand-title">
                  {copy.appName}
                </h2>
                <span className="brand-subtitle">{copy.appScopeNote}</span>
              </div>
            </div>
            <button
              type="button"
              className="rail-icon-btn"
              onClick={closeMobileDrawer}
              aria-label={copy.closeMenu}
              title={copy.closeMenu}
              aria-describedby={mobileCloseDescId}
              data-testid="mobile-menu-close"
            >
              <IconClose size={18} />
            </button>
            <span id={mobileCloseDescId} className="sr-only">
              {locale === 'vi'
                ? 'Nhấn Esc hoặc nút đóng để quay lại bàn học.'
                : 'Press Esc or click close to return to your workspace.'}
            </span>
          </div>

          <nav
            aria-label={`${copy.navLabel} Mobile`}
            aria-describedby={mobileNavMicroId}
          >
            {renderMobileNavGroup(copy.navGroups.study, studyNavItems)}
            {renderMobileNavGroup(copy.navGroups.system, systemNavItems)}
            <span id={mobileNavMicroId} className="sr-only">
              {locale === 'vi'
                ? 'Chuyển trang giữ nguyên bản nháp đã lưu trên thiết bị.'
                : 'Switching routes preserves your locally saved drafts.'}
            </span>
          </nav>

          <div className="rail-prefs-grid">
            <div className="field-group">
              <label htmlFor={mobileLangSelectId} className="rail-pref-label">
                {copy.controls.langToggle}
              </label>
              <select
                id={mobileLangSelectId}
                className="rail-compact-select"
                value={locale}
                onChange={(e) => setLocale(e.target.value as UiLocale)}
                aria-describedby={mobileLangMicroId}
              >
                <option value="vi">Tiếng Việt</option>
                <option value="en">English</option>
              </select>
              <span id={mobileLangMicroId} className="sr-only">
                {copy.controls.langMicrotext}
              </span>
            </div>

            <div className="field-group">
              <label htmlFor={mobileThemeSelectId} className="rail-pref-label">
                {copy.controls.themeLabel}
              </label>
              <select
                id={mobileThemeSelectId}
                className="rail-compact-select"
                value={theme}
                onChange={(e) => setTheme(e.target.value as ThemeChoice)}
                aria-describedby={mobileThemeMicroId}
              >
                <option value="system">{copy.controls.themeSystem}</option>
                <option value="light">{copy.controls.themeLight}</option>
                <option value="dark">{copy.controls.themeDark}</option>
              </select>
              <span id={mobileThemeMicroId} className="sr-only">
                {copy.controls.themeMicrotext}
              </span>
            </div>
          </div>

          {session ? (
            <div
              className="session-rail-card"
              data-testid="mobile-active-session-card"
            >
              <div className="session-identity">
                <strong className="session-name">
                  {session.user.display_name}
                </strong>
                <div className="session-email-row">
                  <span>{session.user.email}</span>
                  {sessionRole !== 'unverified' ? (
                    <span>{` · ${sessionRole}`}</span>
                  ) : null}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-sm"
                disabled={logoutPending}
                onClick={() => {
                  closeMobileDrawer();
                  void handleLogout();
                }}
                aria-describedby={mobileLogoutMicroId}
                data-testid="mobile-logout-button"
              >
                <IconLogOut size={16} />
                <span>{logoutLabel}</span>
              </button>
              <span id={mobileLogoutMicroId} className="sr-only">
                {locale === 'vi'
                  ? 'Chỉ xóa bản nháp cục bộ sau khi máy chủ xác nhận đã thu hồi phiên đăng nhập.'
                  : 'Clears local drafts for this account only after the server confirms session sign-out.'}
              </span>
            </div>
          ) : (
            <div
              className="session-rail-card"
              data-testid="mobile-guest-session-card"
            >
              <small>
                {locale === 'vi'
                  ? 'Chưa đăng nhập phiên mời'
                  : 'Not signed in yet'}
              </small>
              <Link
                href="/"
                className="btn btn-sm"
                onClick={closeMobileDrawer}
                aria-describedby={mobileNavMicroId}
              >
                {signInLabel}
              </Link>
            </div>
          )}
        </div>
      </dialog>

      <main id="main-content" tabIndex={-1} className="main-workspace">
        {adapterMode === 'fixture' && (
          <section
            className="dev-fixture-strip"
            aria-labelledby={fixtureHeadingId}
            data-testid="fixture-mode-banner"
          >
            <div className="dev-fixture-title" id={fixtureHeadingId}>
              <IconInfo size={16} />
              <span>{copy.apiBanner.fixtureActiveTitle}</span>
            </div>
            <div className="dev-fixture-controls">
              <label htmlFor={fixtureSelectId} className="dev-fixture-label">
                {locale === 'vi' ? 'Kịch bản:' : 'Scenario:'}
              </label>
              <select
                id={fixtureSelectId}
                className="dev-fixture-select"
                value={fixtureScenario}
                onChange={(e) =>
                  setFixtureScenario(e.target.value as FixtureScenario)
                }
                aria-describedby={fixtureMicroId}
                data-testid="fixture-scenario-select"
              >
                <option value="standard">
                  standard (Nominal sw-api-v1 flow)
                </option>
                <option value="quote_mismatch">
                  quote_mismatch (Observable fabricated quote on CC/LR)
                </option>
                <option value="overall_null">
                  overall_null (Withheld null bands pending human review)
                </option>
                <option value="deferred_quota">
                  deferred_quota (Quota exhausted, job deferred)
                </option>
                <option value="mock_experimental">
                  mock_experimental (Experimental capability blocks Mock)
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
                  unauthorized_401 (HTTP 401 session expired)
                </option>
                <option value="backend_503">
                  backend_503 (HTTP 503 service unavailable)
                </option>
              </select>
              <span id={fixtureMicroId} className="sr-only">
                {copy.apiBanner.fixtureActiveBody}
              </span>
            </div>
          </section>
        )}

        <div className="stack-lg">
          {logoutError && (
            <section
              className="callout-banner callout-banner--warning stack-md"
              role="alert"
              aria-labelledby={`${baseId}-logout-err-heading`}
              data-testid="logout-error-banner"
            >
              <div className="row-wrap">
                <IconAlert size={18} />
                <h2 id={`${baseId}-logout-err-heading`}>
                  {locale === 'vi'
                    ? 'Chưa xác nhận được đăng xuất trên máy chủ'
                    : 'Server Sign-Out Not Yet Confirmed'}
                </h2>
              </div>
              <p>
                {localizeApiErrorMessage(logoutError, locale)} [
                <code>{logoutError.code}</code>]
              </p>
              <p>
                {locale === 'vi'
                  ? 'Để bảo vệ quyền riêng tư trên thiết bị dùng chung, bàn học đã tạm khóa và bản nháp cục bộ của bạn vẫn được giữ an toàn.'
                  : 'To protect privacy on shared devices, the workspace is locked while preserving your local drafts.'}
              </p>
              <div className="row-wrap">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={logoutPending}
                  onClick={() => void handleLogout()}
                  aria-describedby={retryLogoutMicroId}
                  data-testid="retry-logout-button"
                >
                  {locale === 'vi'
                    ? 'Thử đăng xuất lại'
                    : 'Retry server sign-out'}
                </button>
                <span id={retryLogoutMicroId} className="sr-only">
                  {locale === 'vi'
                    ? 'Lấy mã xác thực mới và gửi lại yêu cầu kết thúc phiên lên máy chủ.'
                    : 'Requests a fresh token and retries revoking the server session.'}
                </span>

                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={logoutPending}
                  onClick={dismissLogoutError}
                  aria-describedby={unlockLogoutMicroId}
                  data-testid="resume-locked-session-button"
                >
                  {locale === 'vi'
                    ? 'Quay lại phiên hiện tại'
                    : 'Return to current session'}
                </button>
                <span id={unlockLogoutMicroId} className="sr-only">
                  {locale === 'vi'
                    ? 'Mở khóa lại bàn học của tài khoản hiện tại.'
                    : 'Unlocks the current account workspace.'}
                </span>
              </div>
            </section>
          )}

          {adapterMode === 'live' && capabilitiesError && (
            <section
              className="callout-banner callout-banner--danger stack-sm"
              aria-labelledby={`${baseId}-unavail-heading`}
              data-testid="live-api-unavailable-banner"
            >
              <div className="row-between">
                <div className="row-wrap">
                  <IconAlert size={18} />
                  <h2 id={`${baseId}-unavail-heading`}>
                    {copy.apiBanner.liveUnavailableTitle}
                  </h2>
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void refreshCapabilities()}
                  aria-describedby={retryCapMicroId}
                  data-testid="retry-capabilities-button"
                >
                  <IconRefresh size={16} />
                  <span>{copy.apiBanner.retryCapabilities}</span>
                </button>
                <span id={retryCapMicroId} className="sr-only">
                  {copy.apiBanner.retryCapabilitiesMicro}
                </span>
              </div>
              <p>{copy.apiBanner.liveUnavailableBody}</p>
              <small>
                {locale === 'vi' ? 'Mã chẩn đoán:' : 'Diagnostic code:'}{' '}
                <code>{capabilitiesError.code}</code> (
                {capabilitiesError.category})
              </small>
            </section>
          )}

          {sessionLocked ? (
            <section
              className="sheet-card stack-sm"
              data-testid="session-locked-panel"
            >
              <h1>
                {locale === 'vi'
                  ? 'Phiên làm việc đã tạm khóa để bảo vệ quyền riêng tư'
                  : 'Workspace Locked for Session Privacy'}
              </h1>
              <p>
                {logoutPending
                  ? locale === 'vi'
                    ? 'Đang chờ máy chủ xác nhận kết thúc phiên đăng nhập...'
                    : 'Waiting for server confirmation of session sign-out...'
                  : locale === 'vi'
                    ? 'Nội dung bài làm đang tạm ẩn cho tới khi đăng xuất hoàn tất hoặc bạn chọn quay lại phiên hiện tại.'
                    : 'Study content remains hidden until server sign-out completes or you return to the current session.'}
              </p>
            </section>
          ) : (
            children
          )}
        </div>
      </main>
    </div>
  );
}
