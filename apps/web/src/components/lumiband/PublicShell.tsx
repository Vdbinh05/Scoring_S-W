'use client';

import { usePathname } from 'next/navigation';
import React, { useState } from 'react';
import { AtelierDialog } from '@/components/lumiband/AtelierDialog';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import { LUMIBAND_ORIGINAL_ASSETS } from '@/components/lumiband/MimiMascot';
import { resolveActiveNavHref } from '@/lib/nav-utils';

const PUBLIC_NAV_ITEMS = [
  { href: '/features-speaking', label: 'Phòng Luyện Nói' },
  { href: '/features-writing', label: 'Bàn Viết Luận' },
  { href: '/how-it-works', label: 'Cách chấm 4 tiêu chí' },
  { href: '/help', label: 'Hỏi đáp' },
] as const;

export function PublicShell({
  studioAccent = 'shared',
  hideFooter = false,
  children,
}: {
  readonly studioAccent?: 'shared' | 'speaking' | 'writing';
  readonly hideFooter?: boolean;
  readonly children: React.ReactNode;
}) {
  const pathname = usePathname();
  const {
    config,
    authState,
    user,
    theme,
    setTheme,
    enterDemoSandbox,
    guardedNavigate,
  } = useLumiBand();
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);

  const activeNav = resolveActiveNavHref(
    pathname,
    PUBLIC_NAV_ITEMS.map((i) => i.href),
  );
  const isSignedIn =
    (authState === 'authenticated' || authState === 'demo_sandbox') &&
    user !== null;

  return (
    <div data-studio={studioAccent === 'shared' ? undefined : studioAccent}>
      <div className="studio-top-bar" />
      <header className="public-header">
        <div className="container header-inner">
          <GuardedLink
            href="/"
            className="brand-lockup"
            aria-label="LumiBand Trang chủ"
          >
            <img
              src={LUMIBAND_ORIGINAL_ASSETS.logo}
              alt=""
              width={38}
              height={38}
              className="brand-mark"
            />
            <span>LumiBand</span>
          </GuardedLink>

          <nav className="public-nav" aria-label="Điều hướng chính">
            {PUBLIC_NAV_ITEMS.map((item) => {
              const isCurrent = activeNav === item.href;
              return (
                <GuardedLink
                  key={item.href}
                  href={item.href}
                  className={`nav-link${isCurrent ? ' is-active' : ''}`}
                  aria-current={isCurrent ? 'page' : undefined}
                >
                  {item.label}
                </GuardedLink>
              );
            })}
          </nav>

          <div className="header-desktop-actions">
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
              aria-label={
                theme === 'dark'
                  ? 'Chuyển sang giao diện giấy ấm sáng'
                  : 'Chuyển sang giao diện tối'
              }
              title={
                theme === 'dark' ? 'Giao diện sáng' : 'Giao diện tối ban đêm'
              }
            >
              <LumiIcon name={theme === 'dark' ? 'sun' : 'moon'} size="sm" />
            </button>

            {isSignedIn ? (
              <GuardedLink href="/home" className="btn btn-primary btn-sm">
                <span>Vào bàn học của {user.display_name}</span>
                <LumiIcon name="arrowRight" size="sm" />
              </GuardedLink>
            ) : (
              <>
                <GuardedLink href="/login" className="btn btn-ghost btn-sm">
                  Đăng nhập
                </GuardedLink>
                {config.apiMode === 'fixture' ? (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => enterDemoSandbox('/home')}
                    data-testid="public-enter-demo-button"
                  >
                    Dùng thử Demo
                  </button>
                ) : null}
                <GuardedLink
                  href="/register"
                  className="btn btn-primary btn-sm"
                >
                  <span>Nhận mã mời / Bắt đầu</span>
                  <LumiIcon name="arrowRight" size="sm" />
                </GuardedLink>
              </>
            )}
          </div>

          <button
            type="button"
            className="btn btn-secondary btn-sm mobile-menu-btn"
            onClick={() => setMobileDrawerOpen(true)}
            aria-label="Mở danh mục điều hướng"
            data-testid="public-mobile-menu-button"
          >
            <LumiIcon name="menu" size="sm" />
            <span>Danh mục</span>
          </button>
        </div>
      </header>

      {children}

      {!hideFooter ? (
        <footer className="site-footer">
          <div className="container stack-lg">
            <div className="footer-grid">
              <div className="stack-sm">
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <img
                    src={LUMIBAND_ORIGINAL_ASSETS.logo}
                    alt=""
                    width={34}
                    height={34}
                    style={{ width: 34, height: 34, borderRadius: 10 }}
                  />
                  <strong style={{ fontSize: '1.15rem', color: '#FFFFFF' }}>
                    LumiBand
                  </strong>
                </div>
                <p
                  style={{
                    fontSize: '0.88rem',
                    color: '#C8C4E0',
                    maxWidth: 340,
                  }}
                >
                  Không gian tự luyện IELTS Speaking &amp; Writing có cáo nhỏ
                  Mimi đồng hành: hai phòng học tách biệt, chỉ rõ bằng chứng từng
                  câu chữ và giữ nguyên bài nháp an toàn trên thiết bị của bạn.
                </p>
              </div>

              <div className="stack-xs">
                <strong
                  style={{
                    color: '#FFFFFF',
                    fontSize: '0.86rem',
                    marginBottom: 4,
                  }}
                >
                  Hai Không Gian Học
                </strong>
                <GuardedLink href="/features-speaking">
                  Speaking Studio (Parts 1-3)
                </GuardedLink>
                <GuardedLink href="/features-writing">
                  Writing Studio (Academic &amp; GT)
                </GuardedLink>
                <GuardedLink href="/how-it-works">
                  Rubric 4 tiêu chí &amp; Trung thực điểm số
                </GuardedLink>
              </div>

              <div className="stack-xs">
                <strong
                  style={{
                    color: '#FFFFFF',
                    fontSize: '0.86rem',
                    marginBottom: 4,
                  }}
                >
                  Tài Khoản &amp; Hỗ Trợ
                </strong>
                <GuardedLink href="/login">Đăng nhập học viên</GuardedLink>
                <GuardedLink href="/register">Kích hoạt mã mời</GuardedLink>
                <GuardedLink href="/help">Trung tâm trợ giúp</GuardedLink>
                <GuardedLink href="/about">Về đội ngũ phát triển</GuardedLink>
              </div>

              <div className="stack-xs">
                <strong
                  style={{
                    color: '#FFFFFF',
                    fontSize: '0.86rem',
                    marginBottom: 4,
                  }}
                >
                  Minh Bạch &amp; Quyền Riêng Tư
                </strong>
                <GuardedLink href="/privacy">
                  Chính sách dữ liệu &amp; Quyền kiểm soát
                </GuardedLink>
                <GuardedLink href="/terms">Điều khoản sử dụng</GuardedLink>
                {config.isDevOrTest ? (
                  <GuardedLink href="/design-system">
                    Thư viện thiết kế nội bộ (Dev)
                  </GuardedLink>
                ) : null}
              </div>
            </div>

            <div
              className="flex-between"
              style={{
                paddingTop: 18,
                borderTop: '1px solid rgba(255,255,255,0.12)',
                fontSize: '0.8rem',
                color: '#A8A3C7',
              }}
            >
              <span>
                © 2026 LumiBand Learning Atelier · Không bịa điểm số AI · Luôn
                tôn trọng quyền kiểm soát dữ liệu của người học.
              </span>
              <span>
                IELTS là nhãn hiệu đã đăng ký của Đại học Cambridge, British
                Council và IDP (LumiBand là công cụ tự luyện độc lập).
              </span>
            </div>
          </div>
        </footer>
      ) : null}

      <AtelierDialog
        open={mobileDrawerOpen}
        title="Danh mục LumiBand"
        onClose={() => setMobileDrawerOpen(false)}
        variant="drawer"
        testId="public-mobile-drawer"
      >
        <nav className="stack-sm" aria-label="Danh mục di động">
          {PUBLIC_NAV_ITEMS.map((item) => (
            <button
              key={item.href}
              type="button"
              className={`sidebar-link${activeNav === item.href ? ' is-active' : ''}`}
              onClick={() => {
                setMobileDrawerOpen(false);
                guardedNavigate(item.href);
              }}
            >
              <span>{item.label}</span>
            </button>
          ))}
          <div
            className="stack-sm"
            style={{
              paddingTop: 12,
              borderTop: '1px solid var(--border-subtle)',
            }}
          >
            {isSignedIn ? (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  setMobileDrawerOpen(false);
                  guardedNavigate('/home');
                }}
              >
                Vào bàn học của {user.display_name}
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    setMobileDrawerOpen(false);
                    guardedNavigate('/login');
                  }}
                >
                  Đăng nhập tài khoản học viên
                </button>
                {config.apiMode === 'fixture' ? (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => {
                      setMobileDrawerOpen(false);
                      enterDemoSandbox('/home');
                    }}
                  >
                    Dùng thử Không gian Demo
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => {
                    setMobileDrawerOpen(false);
                    guardedNavigate('/register');
                  }}
                >
                  Hướng dẫn nhận mã mời
                </button>
              </>
            )}
          </div>
        </nav>
      </AtelierDialog>
    </div>
  );
}
