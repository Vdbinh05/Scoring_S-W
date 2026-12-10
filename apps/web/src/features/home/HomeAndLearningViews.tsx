'use client';

import { eligibleProgress } from '@/services/progress-history';
import React, { useEffect, useMemo, useState } from 'react';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import {
  LUMIBAND_ORIGINAL_ASSETS,
  MimiMascot,
} from '@/components/lumiband/MimiMascot';
import { WorkbenchShell } from '@/components/lumiband/WorkbenchShell';
import type { CustomPracticeAssessmentHistoryItemV2 } from '@/contracts/v2/sw-api-v2.types';
import {
  type LocalDailyGoalItem,
  type LocalMistakeNote,
  type LocalVocabNote,
  RULE_BASED_WEEKLY_PLAN,
} from '@/domain/catalog-data';
import { buildWritingResumeHref } from '@/lib/nav-utils';
import { createStrongUuid } from '@/services/security-utils';

export function OnboardingView() {
  const {
    user,
    preferences,
    ownerNamespace,
    workspaceStore,
    targetBand,
    setTargetBand,
    updateUserPreferences,
    guardedNavigate,
    pushToast,
  } = useLumiBand();

  const initialGoal = useMemo(
    () => workspaceStore.loadOnboardingGoal(ownerNamespace),
    [workspaceStore, ownerNamespace],
  );

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [currentBand, setCurrentBand] = useState('6.0');
  const [selectedTarget, setSelectedTarget] = useState(
    targetBand.toFixed(1),
  );
  const [preferredStudio, setPreferredStudio] = useState<'speaking' | 'writing'>(
    initialGoal.preferredStudio,
  );
  const [textConsent, setTextConsent] = useState(
    preferences.default_cloud_text_consent,
  );
  const [imageConsent, setImageConsent] = useState(
    preferences.default_cloud_image_consent,
  );
  const [audioConsent, setAudioConsent] = useState(
    preferences.default_cloud_audio_consent,
  );
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setTextConsent(preferences.default_cloud_text_consent);
    setImageConsent(preferences.default_cloud_image_consent);
    setAudioConsent(preferences.default_cloud_audio_consent);
  }, [preferences]);

  const handleFinish = async (skipToStudio?: boolean) => {
    const numericTarget = Number(selectedTarget) || 7.0;
    setTargetBand(numericTarget);
    workspaceStore.saveOnboardingGoal(ownerNamespace, {
      targetBand: numericTarget,
      preferredStudio,
      completed: true,
    });

    if (!skipToStudio) {
      setSaving(true);
      await updateUserPreferences({
        default_cloud_text_consent: textConsent,
        default_cloud_image_consent: imageConsent,
        default_cloud_audio_consent: audioConsent,
      });
      setSaving(false);
      pushToast('Đã lưu mục tiêu học tập và quyền xử lý mặc định.', 'success');
    }

    guardedNavigate(
      preferredStudio === 'writing' ? '/writing' : '/home',
    );
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="onboarding-card stack-lg view-enter">
        <div className="flex-between">
          <span className="badge badge-brand">
            Làm quen cùng Mimi · Bước {step} / 3
          </span>
          <span className="badge badge-neutral">
            Mục tiêu lưu trên thiết bị này
          </span>
        </div>

        <div className="progress-track" aria-hidden="true">
          <div
            className="progress-fill"
            style={{ width: `${Math.round((step / 3) * 100)}%` }}
          />
        </div>

        {step === 1 ? (
          <div className="stack-md">
            <div className="mimi-companion">
              <MimiMascot pose="welcome" size="md" />
              <div className="mimi-companion-body stack-xs">
                <h1 style={{ fontSize: '1.32rem', lineHeight: 1.25 }}>
                  Chào {user?.display_name ?? 'bạn'}! Mục tiêu IELTS sắp tới của
                  bạn là bao nhiêu?
                </h1>
                <p className="field-hint">
                  Mimi sẽ ưu tiên gợi ý dạng bài luyện tập phù hợp khoảng cách
                  điểm cần bứt phá.
                </p>
              </div>
            </div>

            <div className="grid-2">
              <div className="field">
                <label className="field-label" htmlFor="onb-curr-band">
                  Band hiện tại (ước tính cá nhân)
                </label>
                <select
                  id="onb-curr-band"
                  className="select"
                  value={currentBand}
                  onChange={(e) => setCurrentBand(e.target.value)}
                >
                  {['5.0', '5.5', '6.0', '6.5', '7.0'].map((b) => (
                    <option key={b} value={b}>
                      Band {b}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label className="field-label" htmlFor="onb-target-band">
                  Band mục tiêu cần chinh phục
                </label>
                <select
                  id="onb-target-band"
                  className="select"
                  value={selectedTarget}
                  onChange={(e) => setSelectedTarget(e.target.value)}
                >
                  {['6.5', '7.0', '7.5', '8.0'].map((b) => (
                    <option key={b} value={b}>
                      Band {b}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        ) : step === 2 ? (
          <div className="stack-md">
            <h1>Bạn muốn bắt đầu ở không gian học nào trước?</h1>
            <div className="grid-2">
              <button
                type="button"
                className={`choice-tile${preferredStudio === 'speaking' ? ' is-selected' : ''}`}
                onClick={() => setPreferredStudio('speaking')}
              >
                <span className="badge badge-speaking">Speaking Studio</span>
                <strong>Ưu tiên rèn phản xạ Nói</strong>
                <span
                  style={{ fontSize: '0.86rem', color: 'var(--ink-secondary)' }}
                >
                  Tập câu ngắn Part 1, bấm giờ Cue Card Part 2 và sửa diễn đạt
                  từng câu.
                </span>
              </button>

              <button
                type="button"
                className={`choice-tile${preferredStudio === 'writing' ? ' is-selected' : ''}`}
                onClick={() => setPreferredStudio('writing')}
              >
                <span className="badge badge-writing">Writing Studio</span>
                <strong>Ưu tiên rèn Bàn viết hai khung</strong>
                <span
                  style={{ fontSize: '0.86rem', color: 'var(--ink-secondary)' }}
                >
                  Viết chắc Academic Task 1, thư General Training và lập luận
                  Task 2.
                </span>
              </button>
            </div>
          </div>
        ) : (
          <div className="stack-md">
            <h1>Tùy chọn quyền xử lý dữ liệu mặc định</h1>
            <p
              style={{
                color: 'var(--ink-secondary)',
                fontSize: '0.92rem',
              }}
            >
              Các ô dưới đây chỉ dùng để điền sẵn lựa chọn giúp bạn tiết kiệm
              thời gian; trước mỗi lần bấm Nộp bài bạn vẫn luôn kiểm soát và
              bật/tắt lại được.
            </p>
            <div className="consent-box">
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={textConsent}
                  onChange={(e) => setTextConsent(e.target.checked)}
                />
                <span>
                  <strong>Cho phép AI xử lý văn bản bài làm</strong> để phân
                  tích tiêu chí ngôn ngữ và cấu trúc lập luận.
                </span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={imageConsent}
                  onChange={(e) => setImageConsent(e.target.checked)}
                />
                <span>
                  <strong>Cho phép gửi ảnh biểu đồ tải lên</strong> khi dùng mô
                  hình đám mây (bộ đọc biểu đồ cục bộ vẫn hoạt động ngay cả khi
                  tắt ô này).
                </span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={audioConsent}
                  onChange={(e) => setAudioConsent(e.target.checked)}
                />
                <span>
                  <strong>Cho phép xử lý tệp thu âm bài nói</strong> để gỡ băng
                  giọng nói và phân tích phát âm.
                </span>
              </label>
            </div>
          </div>
        )}

        <div className="flex-between">
          {step > 1 ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setStep(step === 3 ? 2 : 1)}
            >
              <LumiIcon name="arrowLeft" size="sm" />
              <span>Quay lại</span>
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => void handleFinish(true)}
            >
              Bỏ qua vào bàn học
            </button>
          )}

          {step < 3 ? (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => setStep(step === 1 ? 2 : 3)}
            >
              <span>Tiếp tục</span>
              <LumiIcon name="arrowRight" size="sm" />
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={saving}
              onClick={() => void handleFinish(false)}
            >
              <span>
                {saving ? 'Đang lưu...' : 'Hoàn tất & Mở bàn học'}
              </span>
              <LumiIcon name="arrowRight" size="sm" />
            </button>
          )}
        </div>
      </div>
    </WorkbenchShell>
  );
}

export function LearningHomeView() {
  const {
    adapter,
    authState,
    user,
    ownerNamespace,
    legacyActorId,
    workspaceStore,
    targetBand,
    openIllustrativeSample,
  } = useLumiBand();

  const [historyItems, setHistoryItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);
  const [dailyGoals, setDailyGoals] = useState<
    ReadonlyArray<LocalDailyGoalItem>
  >([]);
  const [activeDrafts, setActiveDrafts] = useState<
    ReturnType<LumiBandWorkspaceStoreListDrafts>
  >([]);

  type LumiBandWorkspaceStoreListDrafts =
    typeof workspaceStore.listActiveWritingDraftSummaries;

  useEffect(() => {
    setDailyGoals(workspaceStore.loadDailyGoals(ownerNamespace));
    setActiveDrafts(
      workspaceStore.listActiveWritingDraftSummaries({
        ownerNamespace,
        legacyActorId,
      }),
    );

    let cancelled = false;
    async function loadHistory() {
      const res = await adapter.listAssessments({ limit: 30 });
      if (!cancelled && res.ok) {
        setHistoryItems(res.data.items);
      }
    }
    void loadHistory();
    return () => {
      cancelled = true;
    };
  }, [adapter, workspaceStore, ownerNamespace, legacyActorId]);

  const isDemoMode =
    authState === 'demo_sandbox' || adapter.adapterKind === 'fixture';
  const spkAttempts = historyItems.filter((i) => i.skill === 'speaking');
  const wrtAttempts = historyItems.filter((i) => i.skill === 'writing');

  // §12.3: Exclude synthetic demo attempts from genuine real learner analytics!
  const latestRealSpk = eligibleProgress(spkAttempts, 'speaking', !isDemoMode)[0];
  const latestRealWrt = eligibleProgress(wrtAttempts, 'writing', !isDemoMode)[0];

  const toggleGoal = (goalId: string) => {
    const next = dailyGoals.map((g) =>
      g.id === goalId ? { ...g, done: !g.done } : g,
    );
    setDailyGoals(next);
    workspaceStore.saveDailyGoals(ownerNamespace, next);
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        {/* Greeting Banner with Mimi (Matches V2.1 03-learning-home-1440x900.png + preserves overview-signed-in-panel) */}
        <section
          className="card card-lavender flex-between"
          data-testid="overview-signed-in-panel"
        >
          <div className="stack-sm" style={{ flex: 1, minWidth: 250 }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-brand">
                Mục tiêu Band {targetBand.toFixed(1)}
              </span>
              {user ? (
                <span
                  className="badge badge-neutral"
                  data-testid="signed-in-email"
                >
                  {user.email}
                </span>
              ) : null}
            </div>
            <h1>
              Chào {user?.display_name ?? 'bạn'}, hôm nay mình rèn sâu một kỹ
              năng nhé!
            </h1>
            <p
              style={{
                color: 'var(--ink-secondary)',
                fontSize: '0.94rem',
              }}
            >
              {historyItems.length === 0
                ? 'Tài khoản này chưa có lượt nộp chấm nào. Hãy bắt đầu một bài Speaking hoặc Writing để ghi nhận cột mốc đầu tiên của riêng bạn (không trộn lẫn dữ liệu mẫu).'
                : isDemoMode
                  ? `Phiên Demo hiện có ${historyItems.length} bài nộp thử nghiệm (${spkAttempts.length} Speaking · ${wrtAttempts.length} Writing) tách biệt khỏi thống kê học viên thật.`
                  : `Bạn đã hoàn thành ${historyItems.length} lượt nộp bài xác thực (${spkAttempts.length} Speaking · ${wrtAttempts.length} Writing).`}
            </p>
          </div>
          <MimiMascot pose="welcome" size="lg" />
        </section>

        {/* Active Unsubmitted Writing Drafts Resume Panel (Preserves FE-11B-01 R01-R10 resume links!) */}
        {activeDrafts.length > 0 ? (
          <section
            className="card stack-sm"
            data-testid="user-active-drafts"
            aria-label="Bản nháp Writing đang viết dở trên thiết bị này"
          >
            <div className="flex-between">
              <strong>
                Tiếp tục bản nháp đang viết dở ({activeDrafts.length})
              </strong>
              <span className="badge badge-writing">
                Lưu trên thiết bị này
              </span>
            </div>
            <div className="grid-2">
              {activeDrafts.map((d) => {
                const resumeHref = buildWritingResumeHref({
                  task: d.task,
                  promptId: d.promptId,
                  module: d.module,
                  mode: d.mode,
                });
                return (
                  <div
                    key={`${d.task}:${d.promptId}`}
                    className="card card-paper flex-between"
                    style={{ padding: '12px 14px' }}
                  >
                    <div className="stack-xs" style={{ minWidth: 0, flex: 1 }}>
                      <span className="badge badge-writing" style={{ width: 'fit-content' }}>
                        {d.task.toUpperCase()} ·{' '}
                        {d.module === 'general'
                          ? 'General Training'
                          : 'Academic'}
                      </span>
                      <p
                        className="field-hint"
                        style={{
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {d.textPreview}
                      </p>
                    </div>
                    <GuardedLink
                      href={resumeHref}
                      className="btn btn-writing btn-sm"
                      data-testid={`resume-draft-${d.task}-${d.promptId}`}
                    >
                      <span>Mở viết tiếp</span>
                      <LumiIcon name="arrowRight" size="sm" />
                    </GuardedLink>
                  </div>
                );
              })}
            </div>
          </section>
        ) : null}

        {/* Dual Independent Studio Entry Portals Using Original V2.1 Studio Art */}
        <div className="grid-2">
          <section className="studio-portal portal-speaking">
            <div className="stack-sm">
              <span
                className="badge badge-speaking"
                style={{ width: 'fit-content' }}
              >
                <LumiIcon name="mic" size="sm" />
                <span>SPEAKING STUDIO</span>
              </span>
              <h2>Phòng Thu Phản Xạ &amp; Phát Âm</h2>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Luyện từng câu lẻ Part 1/3, bấm giờ Cue Card Part 2, tự tạo bộ
                câu hỏi nói hoặc luyện trọn 3 Parts.
              </p>
              <div
                style={{
                  fontSize: '0.82rem',
                  color: 'var(--speaking-ink)',
                  fontWeight: 700,
                }}
              >
                {latestRealSpk && latestRealSpk.overall_estimate !== null
                  ? `Bài chấm xác thực gần nhất: Band ${latestRealSpk.overall_estimate.toFixed(1)}`
                  : 'Chưa có điểm thống kê thật · Sẵn sàng thu lượt đầu tiên'}
              </div>
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  flexWrap: 'wrap',
                  marginTop: 6,
                }}
              >
                <GuardedLink href="/speaking" className="btn btn-speaking btn-sm">
                  <span>Mở Speaking Studio</span>
                  <LumiIcon name="arrowRight" size="sm" />
                </GuardedLink>
                <GuardedLink
                  href="/speaking/custom"
                  className="btn btn-secondary btn-sm"
                >
                  + Tự tạo đề Nói
                </GuardedLink>
              </div>
            </div>
            <img
              src={LUMIBAND_ORIGINAL_ASSETS.speakingStudio}
              alt="Không gian minh họa Speaking Studio"
              width={960}
              height={720}
              className="studio-portal-art"
            />
          </section>

          <section className="studio-portal portal-writing">
            <div className="stack-sm">
              <span
                className="badge badge-writing"
                style={{ width: 'fit-content' }}
              >
                <LumiIcon name="pen" size="sm" />
                <span>WRITING STUDIO</span>
              </span>
              <h2>Bàn Viết Luận &amp; Biểu Đồ Hai Khung</h2>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                Academic Task 1, thư General Training, Task 2, tự nhập đề kèm
                ảnh biểu đồ riêng và phòng luyện 60 phút gộp điểm 1:2.
              </p>
              <div
                style={{
                  fontSize: '0.82rem',
                  color: 'var(--writing-ink)',
                  fontWeight: 700,
                }}
              >
                {latestRealWrt && latestRealWrt.overall_estimate !== null
                  ? `Bài chấm xác thực gần nhất: Band ${latestRealWrt.overall_estimate.toFixed(1)}`
                  : 'Chưa có điểm thống kê thật · Bàn viết đang chờ bạn'}
              </div>
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  flexWrap: 'wrap',
                  marginTop: 6,
                }}
              >
                <GuardedLink href="/writing" className="btn btn-writing btn-sm">
                  <span>Mở Writing Studio</span>
                  <LumiIcon name="arrowRight" size="sm" />
                </GuardedLink>
                <GuardedLink
                  href="/writing/custom"
                  className="btn btn-secondary btn-sm"
                >
                  + Tự nhập đề Viết
                </GuardedLink>
              </div>
            </div>
            <img
              src={LUMIBAND_ORIGINAL_ASSETS.writingStudio}
              alt="Không gian minh họa Writing Studio"
              width={960}
              height={720}
              className="studio-portal-art"
            />
          </section>
        </div>

        {/* Local Daily Goals & Rule-Based Next Actions */}
        <div className="grid-2">
          <section className="card stack-md">
            <div className="flex-between">
              <h3>Mục tiêu nhỏ hôm nay</h3>
              <span className="badge badge-neutral">Lưu trên thiết bị này</span>
            </div>
            <div className="stack-sm">
              {dailyGoals.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  className="choice-tile"
                  style={{
                    flexDirection: 'row',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '12px 14px',
                  }}
                  aria-pressed={g.done}
                  onClick={() => toggleGoal(g.id)}
                >
                  <span
                    style={
                      g.done
                        ? {
                            textDecoration: 'line-through',
                            color: 'var(--ink-muted)',
                          }
                        : { fontWeight: 650 }
                    }
                  >
                    {g.label}
                  </span>
                  <span
                    className={`badge ${g.done ? 'badge-success' : 'badge-neutral'}`}
                  >
                    {g.done ? 'Đã hoàn thành' : g.tag}
                  </span>
                </button>
              ))}
            </div>
          </section>

          <section className="card stack-md">
            <div className="flex-between">
              <h3>Gợi ý bước tiếp theo</h3>
              <span className="badge badge-neutral">
                Theo quy tắc học tập
              </span>
            </div>
            <div className="stack-sm">
              <div
                className="card card-paper flex-between"
                style={{ padding: '12px 14px' }}
              >
                <div className="stack-xs">
                  <strong>Luyện một câu Speaking Part 1 không áp lực điểm</strong>
                  <span className="field-hint">
                    Nhận góp ý FC, LR, GRA cho 1 câu trả lời ngắn 30 giây.
                  </span>
                </div>
                <GuardedLink
                  href="/speaking/custom"
                  className="btn btn-speaking btn-sm"
                >
                  Thử ngay
                </GuardedLink>
              </div>

              <div
                className="card card-paper flex-between"
                style={{ padding: '12px 14px' }}
              >
                <div className="stack-xs">
                  <strong>Dán đề Writing tự chọn hoặc tải tệp .txt</strong>
                  <span className="field-hint">
                    Lưu vào Kho đề cá nhân để viết và sửa nhiều lần.
                  </span>
                </div>
                <GuardedLink
                  href="/writing/custom"
                  className="btn btn-writing btn-sm"
                >
                  Mở bàn viết
                </GuardedLink>
              </div>

              <div
                className="card card-paper flex-between"
                style={{ padding: '12px 14px' }}
              >
                <div className="stack-xs">
                  <strong>Xem báo cáo mẫu minh họa (Tách biệt lịch sử thật)</strong>
                  <span className="field-hint">
                    Xem trước cách trình bày bằng chứng câu chữ trước khi nộp.
                  </span>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => openIllustrativeSample('writing')}
                >
                  Xem mẫu Writing
                </button>
              </div>
            </div>
          </section>
        </div>
      </div>
    </WorkbenchShell>
  );
}

export function StudyPlanView() {
  const { targetBand } = useLumiBand();

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-brand">
                Lộ trình gợi ý theo quy tắc
              </span>
              <span className="badge badge-neutral">Lưu trên thiết bị này</span>
            </div>
            <h1>Lộ Trình Tuần Hướng Tới Band {targetBand.toFixed(1)}</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Nhịp tự luyện cân bằng luân phiên giữa phản xạ Speaking và lập
              luận Writing.
            </p>
          </div>
          <GuardedLink href="/home" className="btn btn-secondary btn-sm">
            <LumiIcon name="arrowLeft" size="sm" />
            <span>Về bàn học hôm nay</span>
          </GuardedLink>
        </div>

        <div className="grid-3">
          {RULE_BASED_WEEKLY_PLAN.map((slot) => (
            <div key={slot.id} className="card stack-sm">
              <div className="flex-between">
                <strong>{slot.day}</strong>
                <span
                  className={`badge ${slot.skill === 'speaking' ? 'badge-speaking' : 'badge-writing'}`}
                >
                  {slot.skill === 'speaking' ? 'Speaking' : 'Writing'}
                </span>
              </div>
              <h3>{slot.focus}</h3>
              <p
                style={{
                  fontSize: '0.88rem',
                  color: 'var(--ink-secondary)',
                }}
              >
                {slot.detail}
              </p>
              <GuardedLink
                href={slot.targetHref}
                className="btn btn-secondary btn-sm"
                style={{ marginTop: 'auto', width: 'fit-content' }}
              >
                <span>Mở bài luyện</span>
                <LumiIcon name="arrowRight" size="sm" />
              </GuardedLink>
            </div>
          ))}
        </div>
      </div>
    </WorkbenchShell>
  );
}

export function NotebooksView() {
  const { authState, ownerNamespace, workspaceStore, pushToast } =
    useLumiBand();
  const isDemo = authState === 'demo_sandbox';

  const [tab, setTab] = useState<'mistakes' | 'vocab'>('mistakes');
  const [mistakes, setMistakes] = useState<ReadonlyArray<LocalMistakeNote>>([]);
  const [vocab, setVocab] = useState<ReadonlyArray<LocalVocabNote>>([]);

  const [newSkill, setNewSkill] = useState<'writing' | 'speaking'>('writing');
  const [newCrit, setNewCrit] = useState('GRA');
  const [newBefore, setNewBefore] = useState('');
  const [newAfter, setNewAfter] = useState('');
  const [newNote, setNewNote] = useState('');

  const [newPhrase, setNewPhrase] = useState('');
  const [newMeaning, setNewMeaning] = useState('');
  const [newExample, setNewExample] = useState('');

  useEffect(() => {
    setMistakes(workspaceStore.loadMistakeNotes(ownerNamespace, isDemo));
    setVocab(workspaceStore.loadVocabNotes(ownerNamespace, isDemo));
  }, [workspaceStore, ownerNamespace, isDemo]);

  const handleAddMistake = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newBefore.trim() || !newAfter.trim()) return;
    const item: LocalMistakeNote = {
      id: createStrongUuid(),
      skill: newSkill,
      criterion: newCrit,
      sourceTitle: 'Ghi chú cá nhân',
      beforeQuote: newBefore.trim(),
      upgradedSuggestion: newAfter.trim(),
      note: newNote.trim() || 'Cần rà soát lại trước khi nộp bài.',
      practiced: false,
    };
    const next = [item, ...mistakes];
    setMistakes(next);
    workspaceStore.saveMistakeNotes(ownerNamespace, next);
    setNewBefore('');
    setNewAfter('');
    setNewNote('');
    pushToast('Đã lưu thẻ lỗi sai vào sổ tay trên thiết bị này.', 'success');
  };

  const handleAddVocab = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newPhrase.trim() || !newMeaning.trim()) return;
    const item: LocalVocabNote = {
      id: createStrongUuid(),
      topic: 'Sổ tay cá nhân',
      phrase: newPhrase.trim(),
      meaningVi: newMeaning.trim(),
      exampleEn: newExample.trim() || newPhrase.trim(),
      mastered: false,
    };
    const next = [item, ...vocab];
    setVocab(next);
    workspaceStore.saveVocabNotes(ownerNamespace, next);
    setNewPhrase('');
    setNewMeaning('');
    setNewExample('');
    pushToast('Đã lưu cụm từ học thuật trên thiết bị này.', 'success');
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <span className="badge badge-neutral" style={{ width: 'fit-content' }}>
              Lưu trên thiết bị này · Tách biệt theo tài khoản
            </span>
            <h1>Sổ Tay Lỗi Sai &amp; Cụm Từ Học Thuật</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Ghi lại các câu cần nâng cấp từ bài đã chấm để ôn tập nhanh trước
              ngày thi.
            </p>
          </div>
          <div className="segmented-tabs" role="group" aria-label="Chọn sổ tay">
            <button
              type="button"
              className={`seg-tab${tab === 'mistakes' ? ' is-active' : ''}`}
              aria-pressed={tab === 'mistakes'}
              onClick={() => setTab('mistakes')}
            >
              Sổ tay lỗi sai ({mistakes.length})
            </button>
            <button
              type="button"
              className={`seg-tab${tab === 'vocab' ? ' is-active' : ''}`}
              aria-pressed={tab === 'vocab'}
              onClick={() => setTab('vocab')}
            >
              Cụm từ học thuật ({vocab.length})
            </button>
          </div>
        </div>

        {tab === 'mistakes' ? (
          <div className="grid-2" style={{ alignItems: 'start' }}>
            <form className="card stack-md" onSubmit={handleAddMistake}>
              <h3>Thêm thẻ sửa lỗi mới</h3>
              <div className="grid-2">
                <div className="field">
                  <label className="field-label" htmlFor="nb-skill">
                    Kỹ năng
                  </label>
                  <select
                    id="nb-skill"
                    className="select"
                    value={newSkill}
                    onChange={(e) =>
                      setNewSkill(
                        e.target.value === 'speaking' ? 'speaking' : 'writing',
                      )
                    }
                  >
                    <option value="writing">Writing</option>
                    <option value="speaking">Speaking</option>
                  </select>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="nb-crit">
                    Tiêu chí
                  </label>
                  <select
                    id="nb-crit"
                    className="select"
                    value={newCrit}
                    onChange={(e) => setNewCrit(e.target.value)}
                  >
                    {['GRA', 'LR', 'CC', 'TR', 'TA', 'FC', 'P'].map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="nb-before">
                  Câu gốc chưa tối ưu
                </label>
                <textarea
                  id="nb-before"
                  className="textarea"
                  rows={2}
                  value={newBefore}
                  onChange={(e) => setNewBefore(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="nb-after">
                  Cách diễn đạt nâng cấp
                </label>
                <textarea
                  id="nb-after"
                  className="textarea"
                  rows={2}
                  value={newAfter}
                  onChange={(e) => setNewAfter(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="nb-note">
                  Ghi chú ngắn
                </label>
                <input
                  id="nb-note"
                  className="input"
                  type="text"
                  value={newNote}
                  onChange={(e) => setNewNote(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-primary">
                Lưu vào Sổ tay trên thiết bị này
              </button>
            </form>

            <div className="stack-md">
              {mistakes.length === 0 ? (
                <div className="card mimi-companion">
                  <MimiMascot pose="empty" size="lg" />
                  <div className="mimi-companion-body stack-xs">
                    <strong>Chưa có thẻ lỗi sai nào trên thiết bị này</strong>
                    <p className="field-hint">
                      Bạn có thể lưu câu cần sửa ngay tại đây hoặc từ trang kết
                      quả chấm bài.
                    </p>
                  </div>
                </div>
              ) : (
                mistakes.map((m) => (
                  <div key={m.id} className="card stack-sm">
                    <div className="flex-between">
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <span
                          className={`badge ${m.skill === 'speaking' ? 'badge-speaking' : 'badge-writing'}`}
                        >
                          {m.skill.toUpperCase()} · {m.criterion}
                        </span>
                        {m.isStarterSample ? (
                          <span className="badge badge-warning">
                            Thẻ mẫu Demo
                          </span>
                        ) : null}
                      </div>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => {
                          const next = mistakes.map((x) =>
                            x.id === m.id ? { ...x, practiced: !x.practiced } : x,
                          );
                          setMistakes(next);
                          workspaceStore.saveMistakeNotes(ownerNamespace, next);
                        }}
                      >
                        {m.practiced ? 'Đã ôn kỹ' : 'Đánh dấu đã ôn'}
                      </button>
                    </div>
                    <div className="diff-del">{m.beforeQuote}</div>
                    <div className="diff-ins">{m.upgradedSuggestion}</div>
                    <p className="field-hint">{m.note}</p>
                  </div>
                ))
              )}
            </div>
          </div>
        ) : (
          <div className="grid-2" style={{ alignItems: 'start' }}>
            <form className="card stack-md" onSubmit={handleAddVocab}>
              <h3>Thêm cụm từ học thuật mới</h3>
              <div className="field">
                <label className="field-label" htmlFor="voc-phrase">
                  Cụm từ / Collocation tiếng Anh
                </label>
                <input
                  id="voc-phrase"
                  className="input"
                  type="text"
                  value={newPhrase}
                  onChange={(e) => setNewPhrase(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="voc-meaning">
                  Nghĩa tiếng Việt &amp; sắc thái dùng
                </label>
                <input
                  id="voc-meaning"
                  className="input"
                  type="text"
                  value={newMeaning}
                  onChange={(e) => setNewMeaning(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="voc-ex">
                  Câu ví dụ ngữ cảnh IELTS
                </label>
                <textarea
                  id="voc-ex"
                  className="textarea"
                  rows={2}
                  value={newExample}
                  onChange={(e) => setNewExample(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-primary">
                Lưu cụm từ trên thiết bị này
              </button>
            </form>

            <div className="stack-md">
              {vocab.length === 0 ? (
                <div className="card mimi-companion">
                  <MimiMascot pose="empty" size="lg" />
                  <div className="mimi-companion-body stack-xs">
                    <strong>Chưa có cụm từ nào trong sổ tay cá nhân</strong>
                    <p className="field-hint">
                      Hãy ghi lại các cụm từ hay bạn muốn áp dụng vào bài nói và
                      bài viết tiếp theo.
                    </p>
                  </div>
                </div>
              ) : (
                vocab.map((v) => (
                  <div key={v.id} className="card stack-xs">
                    <div className="flex-between">
                      <strong>{v.phrase}</strong>
                      {v.isStarterSample ? (
                        <span className="badge badge-warning">Thẻ mẫu Demo</span>
                      ) : null}
                    </div>
                    <p style={{ fontSize: '0.9rem', color: 'var(--ink-secondary)' }}>
                      {v.meaningVi}
                    </p>
                    <p className="field-hint">{v.exampleEn}</p>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}

/**
 * Compatibility skill chooser for legacy `/mock` link (§6 & §9):
 * Explains calibrated live `mock` gate honestly and routes to independent Speaking 3-Part or Writing 60-min studio rooms.
 */
export function SkillMockChooserView() {
  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="stack-xs">
          <span className="badge badge-warning" style={{ width: 'fit-content' }}>
            Mô phỏng phòng thi theo từng kỹ năng
          </span>
          <h1>Chọn Phòng Luyện Bấm Giờ Theo Kỹ Năng</h1>
          <p style={{ color: 'var(--ink-secondary)', maxWidth: 720 }}>
            Chế độ Thi thử hiệu chuẩn chính thức trên máy chủ hiện đang tạm đóng
            để chờ bộ dữ liệu đối chuẩn giám khảo. Bạn có thể luyện bấm giờ mô
            phỏng nghiêm túc cho từng kỹ năng riêng biệt bên dưới (chấm điểm ước
            lượng qua chế độ Luyện tập đã xác minh, không gộp điểm 4 kỹ năng).
          </p>
        </div>

        <div className="grid-2">
          <div className="studio-portal portal-speaking">
            <div className="stack-sm">
              <span
                className="badge badge-speaking"
                style={{ width: 'fit-content' }}
              >
                Speaking · Đủ 3 Parts
              </span>
              <h2>Phòng Mô Phỏng Full Speaking (Parts 1-3)</h2>
              <p style={{ fontSize: '0.88rem', color: 'var(--ink-secondary)' }}>
                Thu âm đủ 3 bản thu riêng biệt cho Part 1, Part 2 Cue Card và
                Part 3 trước khi gửi chấm trọn bài.
              </p>
              <GuardedLink href="/speaking/mock" className="btn btn-speaking">
                <span>Vào phòng Full Speaking</span>
                <LumiIcon name="arrowRight" size="sm" />
              </GuardedLink>
            </div>
            <img
              src={LUMIBAND_ORIGINAL_ASSETS.speakingStudio}
              alt=""
              width={960}
              height={720}
              className="studio-portal-art"
            />
          </div>

          <div className="studio-portal portal-writing">
            <div className="stack-sm">
              <span
                className="badge badge-writing"
                style={{ width: 'fit-content' }}
              >
                Writing · 60 phút · Gộp điểm 1:2
              </span>
              <h2>Phòng Mô Phỏng Full Writing (Task 1 &amp; Task 2)</h2>
              <p style={{ fontSize: '0.88rem', color: 'var(--ink-secondary)' }}>
                Đồng hồ 60 phút lưu bền vững qua tải lại trang, chấm độc lập hai
                phần và tính điểm gộp tỷ trọng 1:2 khi đủ cả hai kết quả.
              </p>
              <GuardedLink href="/writing/mock" className="btn btn-writing">
                <span>Vào phòng Full Writing 60 phút</span>
                <LumiIcon name="arrowRight" size="sm" />
              </GuardedLink>
            </div>
            <img
              src={LUMIBAND_ORIGINAL_ASSETS.writingStudio}
              alt=""
              width={960}
              height={720}
              className="studio-portal-art"
            />
          </div>
        </div>
      </div>
    </WorkbenchShell>
  );
}
