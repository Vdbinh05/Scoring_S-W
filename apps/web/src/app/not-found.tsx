'use client';

import React from 'react';
import { GuardedLink } from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import { MimiMascot } from '@/components/lumiband/MimiMascot';
import { PublicShell } from '@/components/lumiband/PublicShell';

export default function NotFoundPage() {
  return (
    <PublicShell>
      <main id="main-content" className="page-main" tabIndex={-1}>
        <div className="container">
          <div
            className="card stack-md"
            style={{ maxWidth: 640, margin: '40px auto' }}
            data-testid="lumiband-not-found-card"
          >
            <div className="mimi-companion">
              <MimiMascot pose="empty" size="lg" />
              <div className="mimi-companion-body stack-xs">
                <span
                  className="badge badge-warning"
                  style={{ width: 'fit-content' }}
                >
                  404 · Không tìm thấy trang
                </span>
                <h1 style={{ fontSize: '1.4rem' }}>
                  Mimi không tìm thấy trang học tập này
                </h1>
              </div>
            </div>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Đường dẫn bạn vừa mở không tồn tại hoặc đã thay đổi. Các bản nháp
              trên trình duyệt của bạn vẫn được bảo toàn nguyên vẹn.
            </p>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <GuardedLink href="/" className="btn btn-primary">
                <span>Về Trang chủ LumiBand</span>
                <LumiIcon name="arrowRight" size="sm" />
              </GuardedLink>
              <GuardedLink href="/home" className="btn btn-secondary">
                Mở Bàn học hôm nay
              </GuardedLink>
            </div>
          </div>
        </div>
      </main>
    </PublicShell>
  );
}
