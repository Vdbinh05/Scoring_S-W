'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import React, { useState } from 'react';
import {
  GuardedLink,
  sanitizeInternalNextHref,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import {
  LUMIBAND_ORIGINAL_ASSETS,
  MimiMascot,
} from '@/components/lumiband/MimiMascot';
import { PublicShell } from '@/components/lumiband/PublicShell';



export function LandingView() {
  const { config, authState, enterDemoSandbox, guardedNavigate } =
    useLumiBand();
  const [previewTab, setPreviewTab] = useState<'speaking' | 'writing'>(
    'speaking',
  );
  const isSignedIn =
    authState === 'authenticated' || authState === 'demo_sandbox';

  const handlePrimaryStart = (targetRoute: string) => {
    if (isSignedIn) {
      guardedNavigate(targetRoute);
      return;
    }
    if ((process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture') {
      enterDemoSandbox(targetRoute);
      return;
    }
    guardedNavigate(`/login?next=${encodeURIComponent(targetRoute)}`);
  };

  return (
    <PublicShell>
      <main id="main-content" tabIndex={-1}>
        <section className="hero-section">
          <div className="container hero-grid">
            <div className="stack-md">
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  flexWrap: 'wrap',
                  alignItems: 'center',
                }}
              >
                <span className="badge badge-brand">
                  <LumiIcon name="sparkles" size="sm" />
                  <span>
                    Không gian tự luyện IELTS Speaking &amp; Writing có Mimi
                    đồng hành
                  </span>
                </span>
              </div>

              <h1 className="hero-title">
                Nói trôi chảy hơn, viết sắc sảo hơn trong{' '}
                <span className="hero-highlight-coral">Phòng Nói</span> và{' '}
                <span className="hero-highlight-cobalt">Bàn Viết</span> tách
                biệt.
              </h1>

              <p
                style={{
                  fontSize: '1.05rem',
                  color: 'var(--ink-secondary)',
                  maxWidth: 560,
                }}
              >
                Thực hành trên đề biên soạn sạch hoặc tự dán đề của riêng bạn,
                nhận góp ý gắn bằng chứng từng câu chữ và theo dõi lộ trình sửa
                bài rõ ràng trong không gian học ấm áp cùng cáo nhỏ Mimi.
              </p>

              <div
                style={{
                  display: 'flex',
                  gap: 12,
                  flexWrap: 'wrap',
                  alignItems: 'center',
                }}
              >
                {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' && !isSignedIn ? (
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ minHeight: 48, padding: '12px 20px', fontSize: '0.96rem' }}
                    onClick={() => enterDemoSandbox('/home')}
                    data-testid="landing-primary-cta"
                  >
                    <LumiIcon name="sparkles" size="sm" />
                    <span>Trải nghiệm ngay bàn học mẫu</span>
                    <LumiIcon name="arrowRight" size="sm" />
                  </button>
                ) : (
                  <GuardedLink
                    href={isSignedIn ? '/home' : '/login'}
                    className="btn btn-primary btn-lg"
                    data-testid="landing-primary-cta"
                  >
                    <LumiIcon name="sparkles" size="sm" />
                    <span>
                      {isSignedIn
                        ? 'Tiếp tục tại Bàn học hôm nay'
                        : 'Đăng nhập vào bàn học'}
                    </span>
                    <LumiIcon name="arrowRight" size="sm" />
                  </GuardedLink>
                )}

                <GuardedLink
                  href={isSignedIn ? '/writing/editor' : '/login'}
                  className="btn btn-secondary"
                  style={{ minHeight: 48, padding: '12px 18px', fontSize: '0.95rem' }}
                  data-testid="landing-secondary-cta"
                >
                  {isSignedIn
                    ? 'Mở Bàn viết hai khung'
                    : 'Đăng nhập tài khoản học viên'}
                </GuardedLink>
              </div>

              <div className="landing-trust-strip">
                <div className="trust-tile">
                  <strong
                    style={{ fontSize: '0.9rem', color: 'var(--speaking-ink)' }}
                  >
                    2 Studio độc lập
                  </strong>
                  <p className="field-hint" style={{ marginTop: 3 }}>
                    Phòng thu phản xạ Nói riêng &amp; bàn Viết hai khung yên
                    tĩnh riêng.
                  </p>
                </div>
                <div className="trust-tile">
                  <strong
                    style={{ fontSize: '0.9rem', color: 'var(--writing-ink)' }}
                  >
                    Bằng chứng từng câu
                  </strong>
                  <p className="field-hint" style={{ marginTop: 3 }}>
                    Chỉ đánh dấu đúng cụm từ cần nâng cấp trên bài gốc bất biến.
                  </p>
                </div>
                <div className="trust-tile">
                  <strong
                    style={{ fontSize: '0.9rem', color: 'var(--brand-ink)' }}
                  >
                    Trung thực điểm số
                  </strong>
                  <p className="field-hint" style={{ marginTop: 3 }}>
                    Không tự bịa điểm phát âm hay số liệu biểu đồ khi thiếu dữ
                    liệu.
                  </p>
                </div>
              </div>
            </div>

            <div className="hero-stage-card">
              <img
                src={LUMIBAND_ORIGINAL_ASSETS.heroAtelier}
                alt="Không gian tự học IELTS ấm áp của LumiBand cùng nhân vật cáo nhỏ Mimi"
                width={1280}
                height={720}
                fetchPriority="high"
                decoding="async"
                className="hero-stage-img"
              />
              <div className="hero-mimi-note">
                <MimiMascot pose="welcome" size="md" />
                <div className="stack-xs">
                  <strong style={{ fontSize: '0.95rem' }}>
                    Mimi giữ nhịp ôn nhẹ nhàng mỗi ngày
                  </strong>
                  <p
                    style={{
                      fontSize: '0.85rem',
                      color: 'var(--ink-secondary)',
                    }}
                  >
                    Bản nháp được tự động lưu trên trình duyệt của bạn; vào
                    phòng thi tập trung Mimi sẽ tự lui vào hậu trường để bạn làm
                    bài 100%.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Dual Studio Interactive Preview Showcase */}
        <section
          className="container"
          style={{ paddingBottom: 'var(--space-12)' }}
        >
          <div className="preview-showcase stack-lg">
            <div className="flex-between">
              <div className="stack-xs">
                <span
                  className="badge badge-brand"
                  style={{ width: 'fit-content' }}
                >
                  Xem trước hai không gian luyện tập
                </span>
                <h2>Một nền tảng - Hai tâm thế luyện thi rõ nét</h2>
              </div>
              <div
                className="segmented-tabs"
                role="group"
                aria-label="Chọn xem trước Speaking hoặc Writing"
              >
                <button
                  type="button"
                  className={`seg-tab${previewTab === 'speaking' ? ' is-active' : ''}`}
                  aria-pressed={previewTab === 'speaking'}
                  onClick={() => setPreviewTab('speaking')}
                >
                  <LumiIcon name="mic" size="sm" />
                  <span>Phòng thu Speaking</span>
                </button>
                <button
                  type="button"
                  className={`seg-tab${previewTab === 'writing' ? ' is-active' : ''}`}
                  aria-pressed={previewTab === 'writing'}
                  onClick={() => setPreviewTab('writing')}
                >
                  <LumiIcon name="pen" size="sm" />
                  <span>Bàn viết Writing</span>
                </button>
              </div>
            </div>

            {previewTab === 'speaking' ? (
              <div className="grid-2" style={{ alignItems: 'center' }}>
                <div className="stack-md">
                  <span
                    className="badge badge-speaking"
                    style={{ width: 'fit-content' }}
                  >
                    Speaking Studio · Part 1 · Part 2 Cue Card · Part 3 · Đề tự
                    tạo
                  </span>
                  <h3>
                    Tập trung trọn vẹn vào câu hỏi, nhịp chuẩn bị và giọng nói
                    của bạn
                  </h3>
                  <p style={{ color: 'var(--ink-secondary)' }}>
                    Phòng thu đặt câu hỏi làm trung tâm, có đồng hồ 60 giây lập
                    dàn ý Part 2, sóng âm trực quan, nghe lại bản thu và chế độ
                    luyện lẻ một câu không áp lực điểm tổng.
                  </p>
                  <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-speaking"
                      onClick={() => handlePrimaryStart('/speaking/practice')}
                    >
                      <span>Vào phòng thu Speaking</span>
                      <LumiIcon name="arrowRight" size="sm" />
                    </button>
                    <GuardedLink
                      href="/features-speaking"
                      className="btn btn-secondary"
                    >
                      Tìm hiểu thêm
                    </GuardedLink>
                  </div>
                </div>
                <div className="card card-warm stack-sm">
                  <img
                    src={LUMIBAND_ORIGINAL_ASSETS.speakingStudio}
                    alt="Minh họa phòng luyện nói IELTS Speaking Studio"
                    width={960}
                    height={720}
                    loading="lazy"
                    decoding="async"
                    className="studio-portal-art"
                  />
                  <div
                    className="flex-between"
                    style={{ fontSize: '0.84rem' }}
                  >
                    <strong>4 tiêu chí chuẩn: FC · LR · GRA · P</strong>
                    <span className="badge badge-speaking">
                      Chỉ chấm Phát âm khi có phân tích âm học
                    </span>
                  </div>
                </div>
              </div>
            ) : (
              <div className="grid-2" style={{ alignItems: 'center' }}>
                <div className="stack-md">
                  <span
                    className="badge badge-writing"
                    style={{ width: 'fit-content' }}
                  >
                    Writing Studio · Academic Task 1 · General Letter · Task 2
                  </span>
                  <h3>
                    Đề bài và biểu đồ bên trái - Trang viết thoáng đãng bên phải
                  </h3>
                  <p style={{ color: 'var(--ink-secondary)' }}>
                    Chỉnh độ rộng hai khung bằng chuột hoặc bàn phím, phóng to
                    biểu đồ số liệu rõ nét, tự dán đề bài mới kèm ảnh biểu đồ
                    riêng và viết lại bản sửa v2 đối chiếu với bài gốc.
                  </p>
                  <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-writing"
                      onClick={() => handlePrimaryStart('/writing/editor')}
                    >
                      <span>Mở bàn viết Writing</span>
                      <LumiIcon name="arrowRight" size="sm" />
                    </button>
                    <GuardedLink
                      href="/features-writing"
                      className="btn btn-secondary"
                    >
                      Tìm hiểu thêm
                    </GuardedLink>
                  </div>
                </div>
                <div className="card card-cool stack-sm">
                  <img
                    src={LUMIBAND_ORIGINAL_ASSETS.writingStudio}
                    alt="Minh họa bàn viết luận IELTS Writing Studio"
                    width={960}
                    height={720}
                    loading="lazy"
                    decoding="async"
                    className="studio-portal-art"
                  />
                  <div
                    className="flex-between"
                    style={{ fontSize: '0.84rem' }}
                  >
                    <strong>4 tiêu chí chuẩn: TA/TR · CC · LR · GRA</strong>
                    <span className="badge badge-writing">
                      Gộp điểm 1:2 khi hoàn thành cả 2 phần
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>

        {/* 4-Step Honest Learning Loop */}
        <section
          className="container stack-lg"
          style={{ paddingBottom: 'var(--space-16)' }}
        >
          <div className="stack-xs" style={{ maxWidth: 680 }}>
            <span
              className="badge badge-brand"
              style={{ width: 'fit-content' }}
            >
              Chu trình tự ôn hiệu quả
            </span>
            <h2>Bắt đầu chỉ trong 4 bước rõ ràng</h2>
          </div>
          <div className="grid-4">
            <div className="card stack-sm">
              <span
                className="badge badge-brand"
                style={{ width: 'fit-content' }}
              >
                Bước 1
              </span>
              <h3>Chọn đề hoặc tự nhập đề</h3>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Luyện kho đề biên soạn sạch hoặc tự dán đề giáo viên giao, tải
                kèm ảnh biểu đồ hay tệp đề văn bản.
              </p>
            </div>
            <div className="card stack-sm">
              <span
                className="badge badge-speaking"
                style={{ width: 'fit-content' }}
              >
                Bước 2
              </span>
              <h3>Luyện hằng ngày hoặc bấm giờ</h3>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Tạm dừng thoải mái khi luyện thường ngày, hoặc bật đồng hồ mô
                phỏng 60 phút không sao nhãng.
              </p>
            </div>
            <div className="card stack-sm">
              <span
                className="badge badge-writing"
                style={{ width: 'fit-content' }}
              >
                Bước 3
              </span>
              <h3>Đọc nhận xét gắn bằng chứng</h3>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Mỗi nhận xét đều trích đúng câu bạn đã viết hoặc đoạn bạn đã
                nói, kèm giới hạn minh bạch khi thiếu dữ liệu.
              </p>
            </div>
            <div className="card stack-sm">
              <span
                className="badge badge-success"
                style={{ width: 'fit-content' }}
              >
                Bước 4
              </span>
              <h3>Sửa bài v2 &amp; Lưu sổ tay</h3>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Viết lại phiên bản cải thiện mà không làm mất bài nộp gốc, lưu
                lỗi ngữ pháp hay gặp ngay trên thiết bị.
              </p>
            </div>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}

export function SupportingPublicView({
  pageKey,
}: {
  readonly pageKey:
    | 'features-speaking'
    | 'features-writing'
    | 'how-it-works'
    | 'privacy'
    | 'about'
    | 'help'
    | 'terms';
}) {
  const { config, enterDemoSandbox } = useLumiBand();
  const studioAccent =
    pageKey === 'features-speaking'
      ? 'speaking'
      : pageKey === 'features-writing'
        ? 'writing'
        : 'shared';

  return (
    <PublicShell studioAccent={studioAccent}>
      <main id="main-content" className="page-main" tabIndex={-1}>
        <div className="container">
          {pageKey === 'features-speaking' ? (
            <div className="stack-lg">
              <span
                className="badge badge-speaking"
                style={{ width: 'fit-content' }}
              >
                Speaking Studio
              </span>
              <h1>Phòng Luyện Nói IELTS Phản Xạ Tự Nhiên &amp; Minh Bạch</h1>
              <div className="grid-2" style={{ alignItems: 'center' }}>
                <div className="stack-md">
                  <div className="card stack-xs">
                    <h3>Luyện lẻ một câu không áp lực điểm tổng</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Tập phản xạ từng câu hỏi Part 1 &amp; Part 3 với góp ý chi
                      tiết cho FC, LR và GRA mà không gán điểm Band tổng giả tạo
                      từ một câu ngắn.
                    </p>
                  </div>
                  <div className="card stack-xs">
                    <h3>Part 2 Cue Card &amp; Đủ 3 Parts</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Đồng hồ 60 giây chuẩn bị dàn ý, giấy nháp từ khóa lưu cục
                      bộ và phiên luyện trọn 3 Parts tách biệt từng bản thu.
                    </p>
                  </div>
                  <div className="card stack-xs">
                    <h3>Chấm Phát âm trung thực</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Chỉ chấm tiêu chí Phát âm (P) khi lượt nộp có kết nối phân
                      tích âm học Azure Speech F0 hợp lệ; tuyệt đối không đoán
                      phát âm từ văn bản gỡ băng.
                    </p>
                  </div>
                </div>
                <div className="card card-warm stack-md">
                  <img
                    src={LUMIBAND_ORIGINAL_ASSETS.speakingStudio}
                    alt="Minh họa không gian Speaking Studio"
                    width={960}
                    height={720}
                    className="studio-portal-art"
                  />
                  {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                    <button
                      type="button"
                      className="btn btn-speaking"
                      onClick={() => enterDemoSandbox('/speaking')}
                    >
                      Trải nghiệm Speaking Studio mẫu
                    </button>
                  ) : (
                    <GuardedLink href="/login" className="btn btn-speaking">
                      Đăng nhập vào Speaking Studio
                    </GuardedLink>
                  )}
                </div>
              </div>
            </div>
          ) : pageKey === 'features-writing' ? (
            <div className="stack-lg">
              <span
                className="badge badge-writing"
                style={{ width: 'fit-content' }}
              >
                Writing Studio
              </span>
              <h1>Bàn Viết Luận Hai Khung Cho Academic &amp; General Training</h1>
              <div className="grid-2" style={{ alignItems: 'center' }}>
                <div className="stack-md">
                  <div className="card stack-xs">
                    <h3>Academic Task 1 có đối chiếu biểu đồ</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Hỗ trợ biểu đồ cột đơn, đường đơn và bảng số rõ trục đơn
                      vị. Khi thiếu ảnh hoặc dạng biểu đồ chưa hỗ trợ đọc tự
                      động, hệ thống vẫn chấm CC, LR, GRA và giữ trung thực TA ở
                      mức Chưa chấm.
                    </p>
                  </div>
                  <div className="card stack-xs">
                    <h3>General Training Task 1 đúng văn phong thư</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Hiển thị đầy đủ mục đích viết thư, sắc thái trang trọng /
                      thân mật và danh sách các ý bắt buộc.
                    </p>
                  </div>
                  <div className="card stack-xs">
                    <h3>Phòng luyện 60 phút gộp điểm tỷ lệ 1:2</h3>
                    <p
                      style={{
                        color: 'var(--ink-secondary)',
                        fontSize: '0.92rem',
                      }}
                    >
                      Chấm độc lập Task 1 và Task 2 rồi tính điểm gộp kỹ năng
                      Viết chuẩn trọng số 1:2 khi cả hai bài có đủ điểm thành
                      phần.
                    </p>
                  </div>
                </div>
                <div className="card card-cool stack-md">
                  <img
                    src={LUMIBAND_ORIGINAL_ASSETS.writingStudio}
                    alt="Minh họa không gian Writing Studio"
                    width={960}
                    height={720}
                    className="studio-portal-art"
                  />
                  {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                    <button
                      type="button"
                      className="btn btn-writing"
                      onClick={() => enterDemoSandbox('/writing')}
                    >
                      Trải nghiệm Writing Studio mẫu
                    </button>
                  ) : (
                    <GuardedLink href="/login" className="btn btn-writing">
                      Đăng nhập vào Writing Studio
                    </GuardedLink>
                  )}
                </div>
              </div>
            </div>
          ) : pageKey === 'how-it-works' ? (
            <div className="stack-lg">
              <span
                className="badge badge-brand"
                style={{ width: 'fit-content' }}
              >
                Nguyên tắc sư phạm &amp; Chấm bài
              </span>
              <h1>
                Chấm 4 Tiêu Chí Kèm Bằng Chứng - Trung Thực Về Giới Hạn Của AI
              </h1>
              <div className="card stack-md">
                <p>
                  Mọi báo cáo kết quả trên LumiBand đều là{' '}
                  <strong>
                    ước lượng phục vụ luyện tập cho riêng bài nộp đó
                  </strong>{' '}
                  (không phải điểm thi IELTS Overall 4 kỹ năng chính thức). Khi
                  thiếu dữ liệu âm thanh hoặc thiếu biểu đồ đối chiếu, tiêu chí
                  liên quan được hiển thị rõ là <strong>Chưa chấm</strong> thay
                  vì gán điểm 0 hoặc tự suy diễn.
                </p>
                <p
                  style={{
                    color: 'var(--ink-secondary)',
                    fontSize: '0.94rem',
                  }}
                >
                  Trên từng báo cáo đã chấm, bạn cũng có thể gửi yêu cầu phản hồi
                  lại nhận xét nếu phát hiện điểm chưa thỏa đáng, hoặc mở bản sửa
                  bài v2 trong khi bài nộp gốc vẫn được lưu bất biến.
                </p>
              </div>
            </div>
          ) : pageKey === 'privacy' ? (
            <div className="stack-lg">
              <span
                className="badge badge-brand"
                style={{ width: 'fit-content' }}
              >
                Quyền riêng tư &amp; Kiểm soát dữ liệu
              </span>
              <h1>
                Bạn Kiểm Soát Bản Nháp Thiết Bị Và Quyền Gửi Dữ Liệu Chấm Bài
              </h1>
              <div className="grid-2">
                <div className="card stack-sm">
                  <h3>1. Lưu nháp cục bộ tách biệt từng tài khoản</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Bản nháp chưa nộp nằm trên trình duyệt của bạn, tách biệt
                    theo từng tài khoản học viên và có thể xóa hoặc xuất tệp sao
                    lưu văn bản bất cứ lúc nào.
                  </p>
                </div>
                <div className="card stack-sm">
                  <h3>2. Xác nhận quyền xử lý trên từng lượt nộp</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Trước mỗi lần bấm nộp bài, bạn chủ động xác nhận cho phép xử
                    lý văn bản bài viết, hình ảnh biểu đồ hoặc bản thu giọng nói
                    cho riêng lượt nộp đó.
                  </p>
                </div>
                <div className="card stack-sm">
                  <h3>3. Khóa Azure Speech F0 chỉ ghi một chiều</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Khóa kết nối chấm phát âm cá nhân không bao giờ lưu trên
                    trình duyệt và luôn được che kín sau khi gửi lên kho mã hóa
                    của máy chủ.
                  </p>
                </div>
                <div className="card stack-sm">
                  <h3>4. Xuất siêu dữ liệu JSON &amp; Xóa tài khoản</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Hỗ trợ tải toàn bộ văn bản bài nộp và kết quả dưới dạng hồ
                    sơ JSON siêu dữ liệu, hoặc yêu cầu xóa tài khoản có xác thực
                    mật khẩu.
                  </p>
                </div>
              </div>
            </div>
          ) : pageKey === 'help' ? (
            <div className="stack-lg">
              <span
                className="badge badge-brand"
                style={{ width: 'fit-content' }}
              >
                Trung tâm trợ giúp
              </span>
              <h1>Câu Hỏi Thường Gặp Khi Tự Luyện Trên LumiBand</h1>
              <div className="grid-2">
                <div className="card stack-xs">
                  <h3>Vì sao tiêu chí Phát âm (P) hiển thị Chưa chấm?</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Để đảm bảo ngân sách trả phí bằng 0 và không đoán mò phát âm
                    qua văn bản, tiêu chí P chỉ chấm khi bạn gắn khóa Azure
                    Speech gói F0 miễn phí cá nhân trong trang Cài đặt chấm.
                  </p>
                </div>
                <div className="card stack-xs">
                  <h3>Dạng ảnh biểu đồ nào được đối chiếu số liệu tự động?</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Bộ đọc cục bộ hiện hỗ trợ ảnh PNG/JPEG/WebP rõ nét (150-3072
                    px) thuộc nhóm biểu đồ cột đơn, đường đơn và bảng số, kèm đề
                    bài bạn nhập lại bằng chữ.
                  </p>
                </div>
                <div className="card stack-xs">
                  <h3>Tôi lỡ đóng trình duyệt khi đang thi thử 60 phút?</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Cả hai bài nháp Task 1, Task 2 và mốc thời gian còn lại đều
                    được khôi phục tự động ngay khi bạn mở lại phòng thi trên
                    cùng thiết bị.
                  </p>
                </div>
                <div className="card stack-xs">
                  <h3>Chế độ Thi thử hiệu chuẩn (Mock) hoạt động thế nào?</h3>
                  <p
                    style={{
                      color: 'var(--ink-secondary)',
                      fontSize: '0.92rem',
                    }}
                  >
                    Khi máy chủ đang đóng cổng Mock chờ bộ dữ liệu hiệu chuẩn
                    giám khảo, bạn vẫn có thể luyện bấm giờ nghiêm túc 60 phút ở
                    chế độ Luyện tập có đếm giờ rõ ràng.
                  </p>
                </div>
              </div>
            </div>
          ) : (
            <div className="stack-lg">
              <span
                className="badge badge-brand"
                style={{ width: 'fit-content' }}
              >
                Thông tin LumiBand
              </span>
              <h1>
                {pageKey === 'about'
                  ? 'Về LumiBand - Bàn Học Tự Ôn IELTS Ấm Áp & Trung Thực'
                  : 'Điều Khoản Sử Dụng LumiBand'}
              </h1>
              <div className="card stack-md">
                <p style={{ color: 'var(--ink-secondary)' }}>
                  LumiBand được xây dựng như một xưởng học cá nhân (Editorial
                  Study Atelier) giúp người học tự rèn luyện IELTS Speaking và
                  Writing bền bỉ mỗi ngày: bảo vệ toàn vẹn từng dòng nháp của
                  học viên, tách biệt rạch ròi dữ liệu thật và dữ liệu mô phỏng,
                  và luôn phản ánh trung thực phạm vi chấm điểm của hệ thống.
                </p>
              </div>
            </div>
          )}
        </div>
      </main>
    </PublicShell>
  );
}

export function AuthView({
  mode,
}: {
  readonly mode: 'login' | 'register' | 'forgot' | 'reset';
}) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { config, enterDemoSandbox, loginWithCredentials, pushToast } =
    useLumiBand();

  const nextParam = searchParams.get('next');
  const safeNext = sanitizeInternalNextHref(nextParam);

  const [email, setEmail] = useState(
    (process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture'
      ? 'minh.anh@lumiband.local'
      : '',
  );
  const [password, setPassword] = useState(
    (process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture'
      ? 'LumiBand-Demo-2026!'
      : '',
  );
  const [invitationCode, setInvitationCode] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorBanner, setErrorBanner] = useState<{
    readonly title: string;
    readonly detail: string;
    readonly hint: string;
  } | null>(null);

  const [recoveryEmail, setRecoveryEmail] = useState('');
  const [recoveryNotice, setRecoveryNotice] = useState<string | null>(null);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorBanner(null);

    if (!email.trim() || !password) {
      setErrorBanner({
        title: 'Thiếu thông tin đăng nhập',
        detail: 'Vui lòng nhập đủ địa chỉ email học viên và mật khẩu.',
        hint: 'Kiểm tra lại hai ô thông tin bên dưới.',
      });
      return;
    }

    setSubmitting(true);
    try {
      const res = await loginWithCredentials({
        email: email.trim(),
        password,
        ...(invitationCode.trim()
          ? { invitation_code: invitationCode.trim() }
          : {}),
      });
      if (!res.ok) {
        setErrorBanner({
          title: res.error.userTitleVi,
          detail: res.error.userMessageVi,
          hint: res.error.recoveryHintVi,
        });
        return;
      }
      pushToast(`Chào mừng ${res.data.user.display_name} quay lại bàn học!`, 'success');
      router.push(safeNext);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <PublicShell>
      <main id="main-content" className="page-main" tabIndex={-1}>
        <div className="container">
          <div className="auth-wrapper">
            <div className="auth-aside">
              <div className="stack-md">
                <span
                  className="badge badge-brand"
                  style={{ width: 'fit-content' }}
                >
                  Góc học tập LumiBand
                </span>
                <h2>Mimi giữ riêng tiến độ và bản nháp cho từng tài khoản</h2>
                <p
                  style={{
                    color: 'var(--ink-secondary)',
                    fontSize: '0.92rem',
                  }}
                >
                  Mỗi tài khoản học viên có một ngăn lưu nháp, kho đề cá nhân và
                  nhật ký bài chấm độc lập để không bao giờ lẫn dữ liệu trên cùng
                  trình duyệt.
                </p>
                {nextParam ? (
                  <div
                    className="banner banner-warning"
                    style={{ fontSize: '0.84rem' }}
                  >
                    <div>
                      Bạn vừa mở đường dẫn học tập{' '}
                      <code>{safeNext}</code>. Hãy đăng nhập để tiếp tục tới
                      đúng trang đó.
                    </div>
                  </div>
                ) : null}
              </div>

              <div
                className="mimi-companion"
                style={{ background: 'rgba(255,255,255,0.88)' }}
              >
                <MimiMascot pose="encouragement" size="md" />
                <div
                  className="mimi-companion-body stack-xs"
                  style={{ fontSize: '0.84rem' }}
                >
                  {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                    <>
                      <strong>Tài khoản mẫu có sẵn (Chế độ Demo):</strong>
                      <div
                        className="mono"
                        style={{ fontSize: '0.78rem' }}
                      >
                        minh.anh@lumiband.local / LumiBand-Demo-2026!
                      </div>
                      <div
                        className="mono"
                        style={{ fontSize: '0.78rem', color: 'var(--ink-muted)' }}
                      >
                        khoa.le@lumiband.local (Mã mời: INV-LUMI-2026)
                      </div>
                    </>
                  ) : (
                    <>
                      <strong>Tài khoản học viên theo đợt mở lớp</strong>
                      <p className="field-hint">
                        Sử dụng email học viên đã được cấp phát kèm mã mời kích
                        hoạt (nếu là lần đăng nhập đầu tiên).
                      </p>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="auth-form-pane stack-md">
              {mode === 'login' ? (
                <div className="stack-md">
                  <span
                    className="badge badge-neutral"
                    style={{ width: 'fit-content' }}
                  >
                    Phiên bảo mật theo tài khoản học viên
                  </span>
                  <h1>Đăng nhập bàn học LumiBand</h1>

                  {errorBanner ? (
                    <div
                      className="banner banner-danger"
                      role="alert"
                      data-testid="login-error-alert"
                    >
                      <div className="stack-xs">
                        <strong>{errorBanner.title}</strong>
                        <span>{errorBanner.detail}</span>
                        <span style={{ fontSize: '0.8rem' }}>
                          {errorBanner.hint}
                        </span>
                      </div>
                    </div>
                  ) : null}

                  <form
                    className="stack-md"
                    onSubmit={(e) => void handleLoginSubmit(e)}
                    noValidate
                  >
                    <div className="field">
                      <label className="field-label" htmlFor="auth-email">
                        Email học viên
                      </label>
                      <input
                        id="auth-email"
                        className="input"
                        type="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        autoComplete="username"
                        placeholder="hocvien@truong.edu.vn"
                        required
                        data-testid="login-email-input"
                      />
                    </div>

                    <div className="field">
                      <div className="flex-between">
                        <label className="field-label" htmlFor="auth-password">
                          Mật khẩu
                        </label>
                        <GuardedLink
                          href="/forgot-password"
                          style={{ fontSize: '0.82rem' }}
                        >
                          Quên mật khẩu?
                        </GuardedLink>
                      </div>
                      <div className="input-group">
                        <input
                          id="auth-password"
                          className="input"
                          type={showPassword ? 'text' : 'password'}
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          autoComplete="current-password"
                          required
                          data-testid="login-password-input"
                        />
                        <button
                          type="button"
                          className="input-action"
                          onClick={() => setShowPassword(!showPassword)}
                          aria-label={
                            showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'
                          }
                        >
                          <LumiIcon name="eye" size="sm" />
                        </button>
                      </div>
                    </div>

                    <div className="field">
                      <label className="field-label" htmlFor="auth-invite">
                        Mã mời (Chỉ bắt buộc khi kích hoạt lần đầu)
                      </label>
                      <input
                        id="auth-invite"
                        className="input mono"
                        type="text"
                        value={invitationCode}
                        onChange={(e) => setInvitationCode(e.target.value)}
                        placeholder="Để trống nếu tài khoản đã kích hoạt"
                        data-testid="login-invite-input"
                      />
                    </div>

                    <button
                      type="submit"
                      className="btn btn-primary btn-lg"
                      disabled={submitting}
                      data-testid="login-submit-button"
                    >
                      <span>
                        {submitting
                          ? 'Đang xác thực phiên học...'
                          : 'Đăng nhập vào bàn học'}
                      </span>
                      <LumiIcon name="arrowRight" size="sm" />
                    </button>
                  </form>

                  <div
                    className="flex-between"
                    style={{
                      paddingTop: 12,
                      borderTop: '1px solid var(--border-subtle)',
                    }}
                  >
                    <GuardedLink
                      href="/writing/editor"
                      className="btn btn-ghost btn-sm"
                    >
                      Viết nháp cục bộ không cần tài khoản
                    </GuardedLink>
                    {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => enterDemoSandbox(safeNext)}
                        data-testid="login-enter-demo-button"
                      >
                        Mở Không gian Demo tách biệt
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : mode === 'register' ? (
                <div className="stack-md">
                  <span
                    className="badge badge-warning"
                    style={{ width: 'fit-content' }}
                  >
                    Tài khoản cấp phát theo Mã mời học viên
                  </span>
                  <h1>Kích hoạt tài khoản học viên</h1>
                  <div
                    className="banner banner-warning"
                    data-testid="register-invitation-only-notice"
                  >
                    <div>
                      <strong>Thông báo trung thực về cổng đăng ký:</strong> Hệ
                      thống hiện quản lý tài khoản theo danh sách học viên được
                      cấp phát sẵn kèm <strong>Mã mời kích hoạt</strong>; chưa
                      mở cổng tự tạo tài khoản công khai.
                    </div>
                  </div>
                  <div className="card card-paper stack-sm">
                    <strong>Bạn đã được cấp email và mã mời?</strong>
                    <p
                      style={{
                        fontSize: '0.88rem',
                        color: 'var(--ink-secondary)',
                      }}
                    >
                      Hãy chuyển sang màn hình Đăng nhập và điền mã mời của bạn
                      vào ô Mã mời để kích hoạt phiên học ngay lập tức.
                    </p>
                    <div
                      style={{
                        display: 'flex',
                        gap: 10,
                        flexWrap: 'wrap',
                        marginTop: 4,
                      }}
                    >
                      <GuardedLink href="/login" className="btn btn-primary">
                        <span>Đăng nhập bằng Mã mời</span>
                        <LumiIcon name="arrowRight" size="sm" />
                      </GuardedLink>
                      {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          onClick={() => enterDemoSandbox('/onboarding')}
                        >
                          Vào Demo &amp; Thiết lập mục tiêu Band
                        </button>
                      ) : null}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="stack-md">
                  <span
                    className="badge badge-info"
                    style={{ width: 'fit-content' }}
                  >
                    Hỗ trợ cấp lại mật khẩu học viên
                  </span>
                  <h1>
                    {mode === 'reset'
                      ? 'Đặt lại mật khẩu tài khoản'
                      : 'Khôi phục quyền truy cập tài khoản'}
                  </h1>
                  <div
                    className="banner banner-info"
                    data-testid="password-recovery-gated-notice"
                  >
                    <div>
                      <strong>Trạng thái tính năng hiện tại:</strong> Máy chủ
                      hiện chưa mở cổng tự gửi thư đặt lại mật khẩu tự động. Để
                      cấp lại mật khẩu cho tài khoản đã cấp phát, vui lòng liên
                      hệ điều phối viên lớp học của bạn.
                    </div>
                  </div>

                  {(process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1' || process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === 'true') && config.apiMode === 'fixture' ? (
                    <form
                      className="stack-md"
                      onSubmit={(e) => {
                        e.preventDefault();
                        setRecoveryNotice(
                          `[Mô phỏng Demo - Không gửi email thật] Đã ghi nhận yêu cầu kiểm tra giao diện cho địa chỉ ${recoveryEmail || 'học viên'}.`,
                        );
                      }}
                    >
                      <div className="field">
                        <label className="field-label" htmlFor="rec-email">
                          Email học viên (Xem thử luồng giao diện Demo)
                        </label>
                        <input
                          id="rec-email"
                          className="input"
                          type="email"
                          value={recoveryEmail}
                          onChange={(e) => setRecoveryEmail(e.target.value)}
                          placeholder="minh.anh@lumiband.local"
                        />
                      </div>
                      {recoveryNotice ? (
                        <div className="banner banner-warning" role="status">
                          <div>{recoveryNotice}</div>
                        </div>
                      ) : null}
                      <button type="submit" className="btn btn-secondary">
                        Xem thử thông báo xác nhận (Chế độ Demo)
                      </button>
                    </form>
                  ) : null}

                  <div>
                    <GuardedLink href="/login" className="btn btn-primary">
                      <LumiIcon name="arrowLeft" size="sm" />
                      <span>Quay lại trang Đăng nhập</span>
                    </GuardedLink>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </main>
    </PublicShell>
  );
}
