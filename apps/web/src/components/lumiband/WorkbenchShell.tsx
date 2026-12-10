'use client';

import { usePathname } from 'next/navigation';
import React, { useState } from 'react';
import { AtelierDialog } from '@/components/lumiband/AtelierDialog';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import {
  LumiIcon,
  type LumiIconName,
} from '@/components/lumiband/LumiIcons';
import {
  LUMIBAND_ORIGINAL_ASSETS,
  MimiMascot,
} from '@/components/lumiband/MimiMascot';
import { resolveActiveNavHref } from '@/lib/nav-utils';

export type WorkbenchStudio = 'shared' | 'speaking' | 'writing';

interface StudioNavItem {
  readonly href: string;
  readonly icon: LumiIconName;
  readonly label: string;
}

const SHARED_NAV_ITEMS: ReadonlyArray<StudioNavItem> = [
  { href: '/home', icon: 'home', label: 'Bàn học hôm nay' },
  { href: '/question-bank', icon: 'book', label: 'Kho đề của tôi' },
  { href: '/study-plan', icon: 'compass', label: 'Lộ trình tuần' },
  { href: '/notebooks', icon: 'notebook', label: 'Sổ tay lỗi sai & Từ vựng' },
  {
    href: '/providers',
    icon: 'sliders',
    label: 'Cài đặt chấm & Giọng nói',
  },
  {
    href: '/privacy-center',
    icon: 'shield',
    label: 'Quyền riêng tư & Dữ liệu',
  },
  { href: '/account', icon: 'user', label: 'Hồ sơ & Trợ năng' },
];

const SPEAKING_NAV_ITEMS: ReadonlyArray<StudioNavItem> = [
  { href: '/speaking', icon: 'compass', label: 'Tổng quan phòng Nói' },
  { href: '/speaking/topics', icon: 'book', label: 'Kho chủ đề Parts 1-3' },
  { href: '/speaking/practice', icon: 'mic', label: 'Phòng thu luyện nói' },
  { href: '/speaking/custom', icon: 'sparkles', label: 'Tự tạo câu hỏi Nói' },
  { href: '/speaking/mock', icon: 'clock', label: 'Thi thử đủ 3 Parts' },
  { href: '/speaking/history', icon: 'notebook', label: 'Nhật ký bài đã nói' },
  {
    href: '/speaking/progress',
    icon: 'trend',
    label: 'Tiến độ 4 tiêu chí Nói',
  },
];

const WRITING_NAV_ITEMS: ReadonlyArray<StudioNavItem> = [
  { href: '/writing', icon: 'compass', label: 'Tổng quan bàn Viết' },
  { href: '/writing/tasks', icon: 'book', label: 'Kho đề Task 1 & Task 2' },
  { href: '/writing/editor', icon: 'pen', label: 'Bàn viết bài đang mở' },
  { href: '/writing/custom', icon: 'sparkles', label: 'Tự nhập đề Viết mới' },
  { href: '/writing/mock', icon: 'clock', label: 'Phòng thi thử 60 phút' },
  { href: '/writing/history', icon: 'notebook', label: 'Nhật ký bài đã chấm' },
  {
    href: '/writing/progress',
    icon: 'trend',
    label: 'Tiến độ 4 tiêu chí Viết',
  },
];

export function WorkbenchShell({
  studio,
  allowGuestLocalDrafting = false,
  calmExam = false,
  children,
}: {
  readonly studio: WorkbenchStudio;
  readonly allowGuestLocalDrafting?: boolean;
  readonly calmExam?: boolean;
  readonly children: React.ReactNode;
}) {
  const pathname = usePathname();
  const {
    config,
    authState,
    user,
    theme,
    setTheme,
    sidebarCollapsed,
    setSidebarCollapsed,
    targetBand,
    activePipelines,
    enterDemoSandbox,
    guardedNavigate,
    requestIntentionalLogout,
  } = useLumiBand();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const navItems =
    studio === 'speaking'
      ? SPEAKING_NAV_ITEMS
      : studio === 'writing'
        ? WRITING_NAV_ITEMS
        : SHARED_NAV_ITEMS;

  // Map compatibility routes (/writing/task2 -> /writing/editor, /bank -> /question-bank, /settings -> /providers)
  const normalizedPathname =
    pathname === '/writing/task2'
      ? '/writing/editor'
      : pathname === '/bank'
        ? '/question-bank'
        : pathname === '/settings'
          ? '/providers'
          : pathname;

  // Include footer links in single-active-destination resolution so AT MOST ONE link in the entire sidebar gets aria-current="page" (§5.2)!
  const footerHrefs =
    studio === 'shared' ? [] : ['/question-bank', '/account'];
  const allSidebarHrefs = [...navItems.map((n) => n.href), ...footerHrefs];
  const activeSidebarHref = resolveActiveNavHref(
    normalizedPathname,
    allSidebarHrefs,
  );

  const inFlightJobsCount = activePipelines.filter((p) =>
    p.steps.some(
      (s) =>
        s.jobState === 'submitting' ||
        s.jobState === 'queued' ||
        s.jobState === 'processing',
    ),
  ).length;

  // Protected route gate (V2-06: NEVER auto-authenticates on protected route!)
  if (authState === 'checking') {
    return (
      <div
        data-studio={studio === 'shared' ? undefined : studio}
        className="page-main"
      >
        <div className="container">
          <div
            className="card mimi-companion"
            style={{ maxWidth: 560, margin: '64px auto' }}
            role="status"
          >
            <MimiMascot pose="thinking" animated={false} />
            <div className="mimi-companion-body stack-xs">
              <strong>Đang kiểm tra phiên đăng nhập bàn học...</strong>
              <p className="field-hint">
                Mimi đang đối chiếu quyền truy cập tài khoản của bạn.
              </p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const isSignedIn =
    (authState === 'authenticated' || authState === 'demo_sandbox') &&
    user !== null;

  if (!isSignedIn && !allowGuestLocalDrafting) {
    const nextTarget =
      typeof window !== 'undefined'
        ? `${window.location.pathname}${window.location.search}`
        : pathname;
    const loginHref = `/login?next=${encodeURIComponent(nextTarget)}`;

    return (
      <div
        data-studio={studio === 'shared' ? undefined : studio}
        className="page-main"
      >
        <div className="container">
          <div
            className="card stack-md"
            style={{ maxWidth: 640, margin: '48px auto' }}
            data-testid="protected-route-auth-gate"
          >
            <div className="mimi-companion">
              <MimiMascot pose="encouragement" animated={false} />
              <div className="mimi-companion-body stack-xs">
                <span className="badge badge-brand" style={{ width: 'fit-content' }}>
                  Khu vực bàn học cá nhân
                </span>
                <h1 style={{ fontSize: '1.35rem' }}>
                  Vui lòng đăng nhập để mở trang học tập này
                </h1>
              </div>
            </div>
            <p style={{ color: 'var(--ink-secondary)' }}>
              LumiBand giữ tách biệt tiến độ, lịch sử bài chấm và bản nháp của
              từng người học nên không bao giờ tự động đăng nhập ngầm khi bạn mở
              đường dẫn bảo vệ.
            </p>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <GuardedLink
                href={loginHref}
                className="btn btn-primary"
                data-testid="gate-go-login-link"
              >
                Đăng nhập tài khoản học viên
              </GuardedLink>
              {config.apiMode === 'fixture' ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => enterDemoSandbox(nextTarget)}
                  data-testid="gate-enter-demo-button"
                >
                  Mở Không gian Demo tách biệt
                </button>
              ) : null}
              <GuardedLink href="/" className="btn btn-ghost">
                Về trang giới thiệu
              </GuardedLink>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const sectionLabel =
    studio === 'speaking'
      ? 'Speaking Studio'
      : studio === 'writing'
        ? 'Writing Studio'
        : 'Góc Học Tập Cá Nhân';

  return (
    <div
      data-studio={studio === 'shared' ? undefined : studio}
      data-calm-exam={calmExam ? 'true' : undefined}
    >
      <div className="studio-top-bar" />
      <div
        className={`workbench-shell auto-compact-laptop${sidebarCollapsed ? ' is-collapsed' : ''}`}
      >
        <aside className="app-sidebar" aria-label="Thanh điều hướng Studio">
          <div className="stack-sm">
            <div className="sidebar-brand-row">
              <GuardedLink
                href={isSignedIn ? '/home' : '/'}
                className="brand-lockup"
              >
                <img
                  src={LUMIBAND_ORIGINAL_ASSETS.logo}
                  alt=""
                  width={38}
                  height={38}
                  className="brand-mark"
                />
                <span className="brand-wordmark">LumiBand</span>
              </GuardedLink>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
                aria-label={
                  sidebarCollapsed
                    ? 'Mở rộng thanh điều hướng'
                    : 'Thu gọn thanh điều hướng'
                }
                title={sidebarCollapsed ? 'Mở rộng' : 'Thu gọn'}
              >
                <LumiIcon name="sidebar" size="sm" />
              </button>
            </div>

            <div
              className="sidebar-studio-rail"
              role="group"
              aria-label="Chuyển đổi không gian học"
            >
              <button
                type="button"
                className={`studio-rail-btn${studio === 'shared' ? ' is-active' : ''}`}
                data-studio-btn="shared"
                onClick={() => guardedNavigate('/home')}
              >
                <LumiIcon name="home" />
                <span className="sidebar-text">Góc Học Tập</span>
              </button>
              <button
                type="button"
                className={`studio-rail-btn${studio === 'speaking' ? ' is-active' : ''}`}
                data-studio-btn="speaking"
                onClick={() => guardedNavigate('/speaking')}
              >
                <LumiIcon name="mic" />
                <span className="sidebar-text">Speaking Studio</span>
              </button>
              <button
                type="button"
                className={`studio-rail-btn${studio === 'writing' ? ' is-active' : ''}`}
                data-studio-btn="writing"
                onClick={() => guardedNavigate('/writing')}
              >
                <LumiIcon name="pen" />
                <span className="sidebar-text">Writing Studio</span>
              </button>
            </div>

            <div className="sidebar-section-label">{sectionLabel}</div>
            <nav
              className="sidebar-nav-list"
              aria-label={`Menu ${sectionLabel}`}
            >
              {navItems.map((item) => {
                const isCurrent = activeSidebarHref === item.href;
                return (
                  <GuardedLink
                    key={item.href}
                    href={item.href}
                    className={`sidebar-link${isCurrent ? ' is-active' : ''}`}
                    aria-current={isCurrent ? 'page' : undefined}
                  >
                    <LumiIcon name={item.icon} />
                    <span className="sidebar-text">{item.label}</span>
                  </GuardedLink>
                );
              })}
            </nav>
          </div>

          <div className="sidebar-footer">
            {studio !== 'shared' ? (
              <GuardedLink
                href="/question-bank"
                className={`sidebar-link${activeSidebarHref === '/question-bank' ? ' is-active' : ''}`}
                aria-current={
                  activeSidebarHref === '/question-bank' ? 'page' : undefined
                }
              >
                <LumiIcon name="book" />
                <span className="sidebar-text">Kho đề cá nhân</span>
              </GuardedLink>
            ) : null}

            {isSignedIn ? (
              <>
                {studio !== 'shared' ? (
                  <GuardedLink
                    href="/account"
                    className={`sidebar-link${activeSidebarHref === '/account' ? ' is-active' : ''}`}
                    aria-current={
                      activeSidebarHref === '/account' ? 'page' : undefined
                    }
                  >
                    <LumiIcon name="user" />
                    <span className="sidebar-text">
                      {user.display_name} · Mục tiêu {targetBand.toFixed(1)}
                    </span>
                  </GuardedLink>
                ) : null}
                <button
                  type="button"
                  className="sidebar-link"
                  onClick={requestIntentionalLogout}
                  data-testid="sidebar-logout-button"
                >
                  <LumiIcon name="logout" />
                  <span className="sidebar-text">Đăng xuất</span>
                </button>
              </>
            ) : (
              <GuardedLink href="/login" className="sidebar-link">
                <LumiIcon name="user" />
                <span className="sidebar-text">Đăng nhập để chấm bài</span>
              </GuardedLink>
            )}
          </div>
        </aside>

        <div className="workbench-main-col">
          <header className="workbench-topbar">
            <div className="topbar-context">
              {studio === 'speaking' ? (
                <span className="badge badge-speaking">
                  <LumiIcon name="mic" size="sm" />
                  <span>Speaking Studio · Rèn phản xạ &amp; Phát âm</span>
                </span>
              ) : studio === 'writing' ? (
                <span className="badge badge-writing">
                  <LumiIcon name="pen" size="sm" />
                  <span>Writing Studio · Bàn viết hai khung</span>
                </span>
              ) : (
                <span className="badge badge-brand">
                  <LumiIcon name="home" size="sm" />
                  <span>
                    Góc Học Tập · Mục tiêu Band {targetBand.toFixed(1)}
                  </span>
                </span>
              )}

              {authState === 'demo_sandbox' ? (
                <span
                  className="badge badge-warning"
                  data-testid="demo-mode-badge"
                >
                  Chế độ Demo tách biệt
                </span>
              ) : isSignedIn ? (
                <span
                  className="badge badge-neutral"
                  data-testid="signed-in-user-pill"
                >
                  {user.display_name}
                </span>
              ) : (
                <span
                  className="badge badge-warning"
                  data-testid="guest-draft-mode-badge"
                >
                  Bản nháp khách (Lưu trên thiết bị này)
                </span>
              )}
            </div>

            <div className="topbar-actions">
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                aria-label={
                  theme === 'dark'
                    ? 'Chuyển sang giao diện sáng'
                    : 'Chuyển sang giao diện tối'
                }
              >
                <LumiIcon name={theme === 'dark' ? 'sun' : 'moon'} size="sm" />
              </button>

              {isSignedIn ? (
                <>
                  <GuardedLink
                    href="/speaking/custom"
                    className="btn btn-ghost btn-sm topbar-hide-sm"
                  >
                    + Đề Nói mới
                  </GuardedLink>
                  <GuardedLink
                    href="/writing/custom"
                    className="btn btn-ghost btn-sm topbar-hide-sm"
                  >
                    + Đề Viết mới
                  </GuardedLink>
                  <GuardedLink
                    href="/providers"
                    className="btn btn-secondary btn-sm topbar-hide-sm"
                  >
                    <LumiIcon name="sliders" size="sm" />
                    <span>Cài đặt chấm</span>
                  </GuardedLink>
                </>
              ) : (
                <GuardedLink href="/login" className="btn btn-primary btn-sm">
                  Đăng nhập
                </GuardedLink>
              )}

              <button
                type="button"
                className="btn btn-secondary btn-sm mobile-menu-btn"
                onClick={() => setMobileNavOpen(true)}
                aria-label="Mở trình đơn điều hướng"
                data-testid="workbench-mobile-menu-button"
              >
                <LumiIcon name="menu" size="sm" />
              </button>
            </div>
          </header>

          <main
            id="main-content"
            className="workbench-content"
            tabIndex={-1}
          >
            {children}
          </main>
        </div>
      </div>

      {/* Mobile Bottom Navigation (<1024px) */}
      <nav
        className="mobile-bottom-nav"
        aria-label="Điều hướng nhanh trên di động"
      >
        <GuardedLink
          href="/home"
          className={`mob-nav-item${normalizedPathname === '/home' ? ' is-active' : ''}`}
          aria-current={normalizedPathname === '/home' ? 'page' : undefined}
        >
          <LumiIcon name="home" size="sm" />
          <span>Hôm nay</span>
        </GuardedLink>
        <GuardedLink
          href="/speaking"
          className={`mob-nav-item${studio === 'speaking' ? ' is-active' : ''}`}
          aria-current={
            normalizedPathname === '/speaking' ? 'page' : undefined
          }
        >
          <LumiIcon name="mic" size="sm" />
          <span>Speaking</span>
        </GuardedLink>
        <GuardedLink
          href="/writing"
          className={`mob-nav-item${studio === 'writing' ? ' is-active' : ''}`}
          aria-current={
            normalizedPathname === '/writing' ? 'page' : undefined
          }
        >
          <LumiIcon name="pen" size="sm" />
          <span>Writing</span>
        </GuardedLink>
        <GuardedLink
          href="/question-bank"
          className={`mob-nav-item${normalizedPathname === '/question-bank' ? ' is-active' : ''}`}
          aria-current={
            normalizedPathname === '/question-bank' ? 'page' : undefined
          }
        >
          <LumiIcon name="book" size="sm" />
          <span>Kho đề</span>
        </GuardedLink>
        <button
          type="button"
          className="mob-nav-item"
          onClick={() => setMobileNavOpen(true)}
        >
          <LumiIcon name="menu" size="sm" />
          <span>Thêm</span>
        </button>
      </nav>

      {inFlightJobsCount > 0 ? (
        <div className="job-pill-floating" role="status" aria-live="polite">
          <LumiIcon name="sparkles" size="sm" />
          <span>Đang chấm {inFlightJobsCount} bài nộp...</span>
        </div>
      ) : null}

      <AtelierDialog
        open={mobileNavOpen}
        title={sectionLabel}
        onClose={() => setMobileNavOpen(false)}
        variant="drawer"
        testId="workbench-mobile-drawer"
      >
        <div className="stack-md">
          <div className="stack-xs">
            <span className="field-hint">Chuyển không gian học</span>
            <button
              type="button"
              className={`studio-rail-btn${studio === 'shared' ? ' is-active' : ''}`}
              data-studio-btn="shared"
              onClick={() => {
                setMobileNavOpen(false);
                guardedNavigate('/home');
              }}
            >
              <LumiIcon name="home" />
              <span>Góc Học Tập</span>
            </button>
            <button
              type="button"
              className={`studio-rail-btn${studio === 'speaking' ? ' is-active' : ''}`}
              data-studio-btn="speaking"
              onClick={() => {
                setMobileNavOpen(false);
                guardedNavigate('/speaking');
              }}
            >
              <LumiIcon name="mic" />
              <span>Speaking Studio</span>
            </button>
            <button
              type="button"
              className={`studio-rail-btn${studio === 'writing' ? ' is-active' : ''}`}
              data-studio-btn="writing"
              onClick={() => {
                setMobileNavOpen(false);
                guardedNavigate('/writing');
              }}
            >
              <LumiIcon name="pen" />
              <span>Writing Studio</span>
            </button>
          </div>

          <div
            className="stack-xs"
            style={{
              paddingTop: 10,
              borderTop: '1px solid var(--border-subtle)',
            }}
          >
            {navItems.map((item) => (
              <button
                key={item.href}
                type="button"
                className={`sidebar-link${activeSidebarHref === item.href ? ' is-active' : ''}`}
                onClick={() => {
                  setMobileNavOpen(false);
                  guardedNavigate(item.href);
                }}
              >
                <LumiIcon name={item.icon} />
                <span>{item.label}</span>
              </button>
            ))}
          </div>

          {isSignedIn ? (
            <div
              style={{
                paddingTop: 10,
                borderTop: '1px solid var(--border-subtle)',
              }}
            >
              <button
                type="button"
                className="btn btn-secondary"
                style={{ width: '100%' }}
                onClick={() => {
                  setMobileNavOpen(false);
                  requestIntentionalLogout();
                }}
              >
                <LumiIcon name="logout" size="sm" />
                <span>Đăng xuất</span>
              </button>
            </div>
          ) : null}
        </div>
      </AtelierDialog>
    </div>
  );
}
