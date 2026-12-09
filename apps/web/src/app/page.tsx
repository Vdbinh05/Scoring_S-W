'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconBookmark,
  IconCheck,
  IconClock,
  IconClose,
  IconEye,
  IconEyeOff,
  IconFileText,
  IconLogOut,
  IconQuote,
  IconSpeaking,
  IconWritingFull,
  IconWritingTask2,
} from '@/components/StudioIcons';
import { type AssessmentResponse, type PracticeMode } from '@/lib/contracts';
import {
  countWritingWords,
  formatMinutesSeconds,
  type LocalHistorySummary,
  type PersistedDraftRecord,
} from '@/lib/draft-idempotency';
import { SYNTHETIC_FIXTURE_ACCOUNTS } from '@/lib/fixture-engine';
import {
  localizeApiErrorMessage,
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
  type UiLocale,
} from '@/lib/i18n';
import {
  buildWritingPracticeHref,
  findWritingBankPrompt,
} from '@/lib/nav-utils';

function formatDraftTaskLabel(
  draft: Pick<PersistedDraftRecord, 'skill' | 'task' | 'module' | 'promptId'>,
): string {
  if (draft.skill === 'speaking') {
    if (draft.task === 'part1') return 'Speaking · Part 1';
    if (draft.task === 'part2') return 'Speaking · Part 2';
    if (draft.task === 'part3') return 'Speaking · Part 3';
    return 'Speaking';
  }
  const bankPrompt = findWritingBankPrompt(draft.promptId);
  const resolvedTask = bankPrompt
    ? bankPrompt.task
    : draft.task === 'task1'
      ? 'task1'
      : 'task2';
  const resolvedModule = bankPrompt
    ? bankPrompt.module
    : draft.module === 'general'
      ? 'general'
      : 'academic';
  const taskName =
    resolvedTask === 'task1' ? 'Writing Task 1' : 'Writing Task 2';
  const moduleName =
    resolvedModule === 'general' ? 'General Training' : 'Academic';
  return `${taskName} · ${moduleName}`;
}

function resolveWritingWordTarget(
  draft: Pick<PersistedDraftRecord, 'skill' | 'task' | 'promptId'>,
): number | null {
  if (draft.skill !== 'writing') return null;
  const bankPrompt = findWritingBankPrompt(draft.promptId);
  const resolvedTask = bankPrompt
    ? bankPrompt.task
    : draft.task === 'task1'
      ? 'task1'
      : 'task2';
  return resolvedTask === 'task1' ? 150 : 250;
}

function formatPracticeModeLabel(mode: PracticeMode, locale: UiLocale): string {
  if (mode === 'daily') {
    return locale === 'vi' ? 'Luyện hằng ngày' : 'Daily practice';
  }
  if (mode === 'advanced') {
    return locale === 'vi' ? 'Phân tích sâu' : 'In-depth review';
  }
  return locale === 'vi' ? 'Thi thử' : 'Exam Mock';
}

function formatHistoryFilterLabel(
  filter: 'all' | PracticeMode,
  locale: UiLocale,
): string {
  if (filter === 'all') return locale === 'vi' ? 'Tất cả' : 'All';
  if (filter === 'daily') return locale === 'vi' ? 'Luyện hằng ngày' : 'Daily';
  if (filter === 'advanced') {
    return locale === 'vi' ? 'Phân tích sâu' : 'In-depth';
  }
  return locale === 'vi' ? 'Thi thử' : 'Mock';
}

function formatHistoryTaskMeta(skill: string, task: string): string {
  if (skill === 'speaking') {
    if (task === 'part1') return 'Speaking Part 1';
    if (task === 'part2') return 'Speaking Part 2';
    if (task === 'part3') return 'Speaking Part 3';
    return 'Speaking';
  }
  return task === 'task1' ? 'Writing Task 1' : 'Writing Task 2';
}

function formatProtocolLabel(
  protocol: string | null | undefined,
  locale: UiLocale,
): string {
  if (!protocol) return '';
  const lower = protocol.toLowerCase();
  if (lower.includes('mock')) {
    return locale === 'vi'
      ? 'Chuẩn Thi thử độc lập'
      : 'Exam Mock blind rubric';
  }
  if (lower.includes('advanced')) {
    return locale === 'vi'
      ? 'Phân tích sâu 4 tiêu chí'
      : 'In-depth 4-criterion rubric';
  }
  if (lower.includes('daily') || lower.includes('blind-rubric')) {
    return locale === 'vi'
      ? 'Chấm độc lập 4 tiêu chí'
      : '4-criterion blind rubric';
  }
  return locale === 'vi'
    ? 'Đánh giá theo bài đơn lẻ'
    : 'Single-task rubric review';
}

function formatQualityBadge(
  quality: string,
  locale: UiLocale,
): { className: string; label: string } {
  if (quality === 'calibrated') {
    return {
      className: 'badge badge-success',
      label: locale === 'vi' ? 'Đã hiệu chuẩn' : 'Calibrated',
    };
  }
  if (quality === 'provisional') {
    return {
      className: 'badge badge-info',
      label: locale === 'vi' ? 'Ước lượng sơ bộ' : 'Provisional',
    };
  }
  if (quality === 'needs_human_review') {
    return {
      className: 'badge badge-warning',
      label: locale === 'vi' ? 'Cần giáo viên xem lại' : 'Needs tutor review',
    };
  }
  if (quality === 'incomplete') {
    return {
      className: 'badge badge-neutral',
      label: locale === 'vi' ? 'Chưa đủ dữ liệu' : 'Incomplete',
    };
  }
  return {
    className: 'badge badge-neutral',
    label: quality,
  };
}

export default function OverviewPage() {
  const {
    locale,
    adapterMode,
    apiClient,
    session,
    sessionLoading,
    logoutPending,
    handleLoginSuccess,
    handleLogout,
    draftStore,
    announcePolite,
    announceAssertive,
  } = useLab();

  const copy = UI_COPY[locale];
  const baseId = useId();

  const [email, setEmail] = useState<string>('learner.demo@example.invalid');
  const [password, setPassword] = useState<string>(
    'InviteOnly-Demo-Pass-2026!',
  );
  const [inviteCode, setInviteCode] = useState<string>('INV-SW-2026-DEMO');
  const [emailErr, setEmailErr] = useState<string | null>(null);
  const [passErr, setPassErr] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState<boolean>(false);
  const [loginApiErr, setLoginApiErr] = useState<string | null>(null);
  const [loggingIn, setLoggingIn] = useState<boolean>(false);

  const emailRef = useRef<HTMLInputElement | null>(null);
  const passRef = useRef<HTMLInputElement | null>(null);

  const [targetBand, setTargetBand] = useState<string>('7.5');
  const [priorBand, setPriorBand] = useState<string>('');
  const [bandSavedTick, setBandSavedTick] = useState<boolean>(false);
  const [modeFilter, setModeFilter] = useState<'all' | PracticeMode>('all');
  const [historyItems, setHistoryItems] = useState<LocalHistorySummary[]>([]);
  const [inspectedHistoryItem, setInspectedHistoryItem] =
    useState<LocalHistorySummary | null>(null);
  const [inspectedAssessment, setInspectedAssessment] =
    useState<AssessmentResponse | null>(null);
  const [inspectLoadingId, setInspectLoadingId] = useState<string | null>(null);
  const [inspectError, setInspectError] = useState<string | null>(null);

  const activeUserId = session?.user.user_id ?? null;
  const activeUserIdRef = useRef<string | null>(activeUserId);
  activeUserIdRef.current = activeUserId;

  useEffect(() => {
    setInspectedHistoryItem(null);
    setInspectedAssessment(null);
    setInspectLoadingId(null);
    setInspectError(null);
    setBandSavedTick(false);
    if (!activeUserId) {
      setHistoryItems([]);
      setTargetBand('7.5');
      setPriorBand('');
      return;
    }
    const prefs = draftStore.loadUserTargetBand(activeUserId);
    setTargetBand(prefs.targetBand ? prefs.targetBand.toFixed(1) : '7.5');
    setPriorBand(prefs.priorBand ? prefs.priorBand.toFixed(1) : '');
    setHistoryItems(draftStore.loadUserHistory(activeUserId));
  }, [activeUserId, draftStore]);

  const activeDrafts = useMemo(
    () =>
      activeUserId ? draftStore.listActiveDraftsForUser(activeUserId) : [],
    [activeUserId, draftStore],
  );

  const filteredHistory = useMemo(
    () =>
      modeFilter === 'all'
        ? historyItems
        : historyItems.filter((h) => h.mode === modeFilter),
    [historyItems, modeFilter],
  );

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginApiErr(null);

    let ok = true;
    if (!email.includes('@')) {
      setEmailErr(
        locale === 'vi'
          ? 'Vui lòng nhập địa chỉ email hợp lệ.'
          : 'Please enter a valid email address.',
      );
      emailRef.current?.focus();
      ok = false;
    } else {
      setEmailErr(null);
    }

    if (password.length < 8) {
      setPassErr(
        locale === 'vi'
          ? 'Mật khẩu cần ít nhất 8 ký tự.'
          : 'Password must be at least 8 characters.',
      );
      if (ok) passRef.current?.focus();
      ok = false;
    } else {
      setPassErr(null);
    }

    if (!ok) return;

    setLoggingIn(true);
    const res = await apiClient.login({
      email: email.trim(),
      password,
      invitation_code: inviteCode.trim() || null,
    });
    setLoggingIn(false);

    if (res.ok) {
      // Wipe guest drafts exclusively before activating authenticated user context
      draftStore.wipeScope({ kind: 'guest' }, { includeConsent: false });
      handleLoginSuccess(res.data);
    } else {
      const localized = localizeApiErrorMessage(res.error, locale);
      setLoginApiErr(`${localized} (${res.error.code})`);
      announceAssertive(localized);
    }
  };

  const resolvePracticeHref = (
    skill: string,
    task: string,
    options?: {
      promptId?: string;
      module?: 'academic' | 'general';
      mode?: PracticeMode;
    },
  ) => {
    if (skill === 'speaking') {
      const params = new URLSearchParams({ part: task });
      if (options?.promptId) params.set('prompt', options.promptId);
      if (
        options?.mode === 'daily' ||
        options?.mode === 'advanced' ||
        options?.mode === 'mock'
      ) {
        params.set('mode', options.mode);
      }
      return `/speaking?${params.toString()}`;
    }
    return buildWritingPracticeHref({
      task,
      promptId: options?.promptId,
      module: options?.module,
      mode: options?.mode,
    });
  };

  const handleInspectHistoryItem = async (item: LocalHistorySummary) => {
    const requestedUserId = activeUserIdRef.current;
    if (!requestedUserId) return;
    setInspectLoadingId(item.assessmentId);
    setInspectError(null);
    const res = await apiClient.getAssessmentResult(item.assessmentId);
    if (activeUserIdRef.current !== requestedUserId) return;
    setInspectLoadingId(null);

    if (res.ok) {
      setInspectedHistoryItem(item);
      setInspectedAssessment(res.data);
      announcePolite(
        locale === 'vi'
          ? `Đã mở lại phiếu nhận xét ${item.promptTitle}.`
          : `Loaded saved critique sheet for ${item.promptTitle}.`,
      );
      return;
    }

    setInspectedHistoryItem(null);
    setInspectedAssessment(null);
    const localized = localizeApiErrorMessage(res.error, locale);
    const msg =
      locale === 'vi'
        ? `Không tải lại được phiếu chi tiết từ máy chủ cho mã ${item.assessmentId}: ${localized} [${res.error.code}]. Bạn vẫn có thể bấm Luyện lại để mở bàn học.`
        : `Could not reload full critique from backend for ${item.assessmentId}: ${localized} [${res.error.code}]. You can still select Practice again to open the desk.`;
    setInspectError(msg);
    announceAssertive(msg);
  };

  const handleSaveBandSignal = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeUserId) return;
    const tb = targetBand ? Number(targetBand) : null;
    const pb = priorBand ? Number(priorBand) : null;
    draftStore.saveUserTargetBand(activeUserId, {
      targetBand: tb,
      priorBand: pb,
    });
    setBandSavedTick(true);
    announcePolite(
      locale === 'vi'
        ? 'Đã lưu tín hiệu mục tiêu học tập. Hệ thống chấm mù không dùng số này để nâng điểm bài làm.'
        : 'Saved learner target band signal. Blind scoring never uses this figure to anchor or inflate estimates.',
    );
  };

  const handleQuickSwitchAccount = async (
    acct: (typeof SYNTHETIC_FIXTURE_ACCOUNTS)[number],
  ) => {
    if (session) {
      const loggedOut = await handleLogout();
      if (!loggedOut) return;
    }
    setEmail(acct.email);
    setPassword(acct.password);
    setInviteCode(acct.invitation_code);
    const res = await apiClient.login({
      email: acct.email,
      password: acct.password,
      invitation_code: acct.invitation_code,
    });
    if (res.ok) {
      handleLoginSuccess(res.data, acct.role);
    }
  };

  const renderPracticeLaunchers = (hasActiveDraftsAbove: boolean) => (
    <section
      className="stack-sm"
      aria-labelledby={`${baseId}-launchers-heading`}
    >
      <div className="row-between">
        <div
          className="row-wrap"
          style={{ gap: 'var(--space-2)', alignItems: 'baseline' }}
        >
          <h2 id={`${baseId}-launchers-heading`}>
            {locale === 'vi'
              ? 'Bắt đầu phiên luyện mới'
              : 'Start a new practice session'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Chọn kỹ năng và khung thời gian phù hợp'
              : 'Focused Speaking and Writing desks'}
          </small>
        </div>
      </div>

      <div className="overview-launchers-grid">
        {/* 1. Writing Task 2 */}
        <article
          className="sheet-card stack-sm"
          style={{
            padding: 'var(--space-4)',
            justifyContent: 'space-between',
          }}
        >
          <div className="stack-xs">
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <span
                className="badge badge-spruce"
                style={{
                  width: '2rem',
                  height: '2rem',
                  padding: 0,
                  justifyContent: 'center',
                }}
                aria-hidden="true"
              >
                <IconWritingTask2 size={16} />
              </span>
              <h3>Writing Task 2</h3>
            </div>
            <small className="tabular-nums">
              {locale === 'vi'
                ? 'Nghị luận học thuật & xã hội · 250+ từ · ~40 phút'
                : 'Discursive & opinion essays · 250+ words · ~40 min'}
            </small>
          </div>
          <div>
            <Link
              href="/writing/task2"
              className={
                hasActiveDraftsAbove
                  ? 'btn btn-secondary btn-sm'
                  : 'btn btn-primary btn-sm'
              }
              aria-describedby={`${baseId}-cta-w2-micro`}
              data-testid="primary-cta-writing-task2"
            >
              {locale === 'vi' ? 'Mở bàn viết Task 2' : 'Open Task 2 desk'}
            </Link>
            <span id={`${baseId}-cta-w2-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Mở trình soạn thảo Writing Task 2 với tự động lưu cục bộ và nhận xét 4 tiêu chí.'
                : 'Opens the Writing Task 2 sheet with isolated local autosave and 4-criterion feedback.'}
            </span>
          </div>
        </article>

        {/* 2. Writing Task 1 */}
        <article
          className="sheet-card stack-sm"
          style={{
            padding: 'var(--space-4)',
            justifyContent: 'space-between',
          }}
        >
          <div className="stack-xs">
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <span
                className="badge badge-neutral"
                style={{
                  width: '2rem',
                  height: '2rem',
                  padding: 0,
                  justifyContent: 'center',
                }}
                aria-hidden="true"
              >
                <IconWritingFull size={16} />
              </span>
              <h3>Writing Task 1</h3>
            </div>
            <small className="tabular-nums">
              {locale === 'vi'
                ? 'Biểu đồ Academic & Thư General · 150+ từ · ~20 phút'
                : 'Academic charts & General letters · 150+ words · ~20 min'}
            </small>
          </div>
          <div>
            <Link
              href="/writing?task=task1&module=academic"
              className="btn btn-secondary btn-sm"
              aria-describedby={`${baseId}-cta-w1-micro`}
              data-testid="primary-cta-writing-task1"
            >
              {locale === 'vi' ? 'Mở bàn viết Task 1' : 'Open Task 1 desk'}
            </Link>
            <span id={`${baseId}-cta-w1-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Mở bàn viết Writing Task 1 cho biểu đồ Academic hoặc thư General Training.'
                : 'Opens the Writing Task 1 workspace for Academic charts or General Training letters.'}
            </span>
          </div>
        </article>

        {/* 3. Speaking Part 1-3 */}
        <article
          className="sheet-card stack-sm"
          style={{
            padding: 'var(--space-4)',
            justifyContent: 'space-between',
          }}
        >
          <div className="stack-xs">
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <span
                className="badge badge-neutral"
                style={{
                  width: '2rem',
                  height: '2rem',
                  padding: 0,
                  justifyContent: 'center',
                }}
                aria-hidden="true"
              >
                <IconSpeaking size={16} />
              </span>
              <h3>Speaking Part 1-3</h3>
            </div>
            <small className="tabular-nums">
              {locale === 'vi'
                ? 'Cue Card 1 phút nháp, thu âm & phản xạ · 11-14 phút'
                : 'Cue Card prep, local recording & reflection · 11-14 min'}
            </small>
          </div>
          <div>
            <Link
              href="/speaking"
              className="btn btn-secondary btn-sm"
              aria-describedby={`${baseId}-cta-s-micro`}
              data-testid="primary-cta-speaking"
            >
              {locale === 'vi' ? 'Mở phòng luyện nói' : 'Open Speaking studio'}
            </Link>
            <span id={`${baseId}-cta-s-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Chỉ kích hoạt micro khi bạn bấm thu âm, hỗ trợ nghe lại và rà soát theo mốc thời gian.'
                : 'Requests microphone access only on click, with local playback and timestamp review.'}
            </span>
          </div>
        </article>
      </div>
    </section>
  );

  const renderFixtureAccountSwitcher = () => {
    if (adapterMode !== 'fixture') return null;
    return (
      <section
        className="dev-fixture-strip"
        style={{ marginBlockEnd: 0 }}
        aria-labelledby={`${baseId}-fixture-switch-heading`}
        data-testid="fixture-account-switcher"
      >
        <span
          id={`${baseId}-fixture-switch-heading`}
          className="dev-fixture-label"
        >
          {locale === 'vi'
            ? 'Chuyển nhanh tài khoản mẫu (Dev Fixture):'
            : 'Quick switch preview accounts (Dev Fixture):'}
        </span>
        <div className="dev-fixture-controls">
          {SYNTHETIC_FIXTURE_ACCOUNTS.map((acct) => {
            const swMicroId = `${baseId}-sw-${acct.user_id}`;
            const isActiveAccount = session?.user.email === acct.email;
            return (
              <React.Fragment key={acct.user_id}>
                <button
                  type="button"
                  className={
                    isActiveAccount
                      ? 'btn btn-soft btn-sm'
                      : 'btn btn-secondary btn-sm'
                  }
                  onClick={() => void handleQuickSwitchAccount(acct)}
                  aria-describedby={swMicroId}
                  data-testid={`switch-user-${acct.email}`}
                >
                  <span>{acct.display_name}</span>
                  {acct.role === 'admin' ? (
                    <span className="badge badge-neutral">Admin</span>
                  ) : null}
                </button>
                <span id={swMicroId} className="sr-only">
                  {`${acct.email} (${acct.role})`}
                </span>
              </React.Fragment>
            );
          })}
        </div>
      </section>
    );
  };

  if (sessionLoading && !session) {
    return (
      <div className="overview-shell stack-lg">
        <header className="stack-xs">
          <small>
            {locale === 'vi'
              ? 'Không gian luyện IELTS Speaking & Writing cá nhân'
              : 'Personal IELTS Speaking & Writing Studio'}
          </small>
          <h1>
            {locale === 'vi'
              ? 'Tiếp tục mạch luyện tập của bạn'
              : 'Continue your study practice'}
          </h1>
        </header>

        <section
          className="sheet-card stack-xs"
          role="status"
          data-testid="overview-session-hydrating"
        >
          <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
            <span className="status-dot-saved" aria-hidden="true" />
            <strong>
              {locale === 'vi'
                ? 'Đang khôi phục phiên làm việc...'
                : 'Restoring active session...'}
            </strong>
          </div>
          <small>
            {locale === 'vi'
              ? 'Đang xác minh phiên cookie hiện tại trước khi nạp bản nháp và lịch sử riêng của tài khoản.'
              : 'Verifying your active session cookie before loading account-isolated drafts and history.'}
          </small>
        </section>

        {renderPracticeLaunchers(false)}
        {renderFixtureAccountSwitcher()}
      </div>
    );
  }

  if (!session) {
    const togglePassLabel = showPassword
      ? locale === 'vi'
        ? 'Ẩn mật khẩu'
        : 'Hide password'
      : locale === 'vi'
        ? 'Hiện mật khẩu'
        : 'Show password';

    return (
      <div className="overview-shell stack-lg">
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'flex-start',
            gap: 'var(--space-6)',
          }}
        >
          {/* Left Column: Calm Modern Focus Lab Studio Welcome */}
          <section
            className="stack-md"
            style={{
              flex: '1 1 min(100%, 22rem)',
              minInlineSize: 0,
              maxInlineSize: '100%',
            }}
            aria-labelledby={`${baseId}-guest-welcome-heading`}
          >
            <div className="stack-sm">
              <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                <span className="badge badge-spruce">Speaking &amp; Writing</span>
                <span className="badge badge-neutral">
                  {locale === 'vi'
                    ? 'Phòng luyện theo mã mời'
                    : 'Invitation cohort studio'}
                </span>
              </div>
              <h1 id={`${baseId}-guest-welcome-heading`}>
                {locale === 'vi'
                  ? 'Không gian luyện IELTS Speaking & Writing cá nhân'
                  : 'Personal IELTS Speaking & Writing Studio'}
              </h1>
              <p
                style={{
                  color: 'var(--fg-secondary)',
                  maxInlineSize: '56ch',
                }}
              >
                {locale === 'vi'
                  ? 'Bàn viết tập trung, phòng thu âm chủ động theo thao tác bấm và phiếu nhận xét 4 tiêu chí đối chiếu trích dẫn nguyên văn. Phạm vi thiết kế riêng cho Speaking & Writing, không suy diễn điểm IELTS Overall 4 kỹ năng.'
                  : 'Distraction-free writing sheets, click-initiated speaking recording, and 4-criterion rubric feedback anchored to verbatim quotes. Scoped strictly to Speaking and Writing without extrapolating a 4-skill IELTS Overall score.'}
              </p>
            </div>

            <div
              className="parchment-card folio-accent-rule stack-sm"
              style={{
                padding: 'var(--space-4) var(--space-5)',
                borderRadius: 'var(--radius-card)',
              }}
            >
              <h2 style={{ fontSize: 'var(--text-subhead)' }}>
                {locale === 'vi'
                  ? 'Nguyên tắc bàn học tập trung'
                  : 'Studio practice principles'}
              </h2>
              <ul
                className="stack-sm"
                style={{
                  listStyle: 'none',
                  padding: 0,
                  margin: 0,
                }}
              >
                <li
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 'var(--space-3)',
                  }}
                >
                  <span
                    style={{
                      color: 'var(--accent-ink)',
                      flexShrink: 0,
                      marginBlockStart: '0.125rem',
                    }}
                  >
                    <IconWritingTask2 size={18} />
                  </span>
                  <div className="stack-xs">
                    <strong>
                      {locale === 'vi'
                        ? 'Tự động lưu cục bộ theo từng tài khoản'
                        : 'Account-isolated local draft autosave'}
                    </strong>
                    <small>
                      {locale === 'vi'
                        ? 'Bản nháp được cô lập theo đề bài trên thiết bị, giữ nguyên cách xuống dòng và chỉ gửi khi bạn xác nhận.'
                        : 'Drafts remain isolated per prompt on this device with exact line breaks preserved until you choose to submit.'}
                    </small>
                  </div>
                </li>

                <li
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 'var(--space-3)',
                  }}
                >
                  <span
                    style={{
                      color: 'var(--accent-ink)',
                      flexShrink: 0,
                      marginBlockStart: '0.125rem',
                    }}
                  >
                    <IconQuote size={18} />
                  </span>
                  <div className="stack-xs">
                    <strong>
                      {locale === 'vi'
                        ? 'Nhận xét gắn với trích dẫn nguyên văn'
                        : 'Feedback verified against verbatim quotes'}
                    </strong>
                    <small>
                      {locale === 'vi'
                        ? 'Mọi minh chứng theo 4 tiêu chí đều đối chiếu vị trí ký tự thực tế trong bài nộp gốc của bạn.'
                        : 'Criterion evidence spans are verified directly against exact character offsets in your submission.'}
                    </small>
                  </div>
                </li>

                <li
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 'var(--space-3)',
                  }}
                >
                  <span
                    style={{
                      color: 'var(--accent-ink)',
                      flexShrink: 0,
                      marginBlockStart: '0.125rem',
                    }}
                  >
                    <IconSpeaking size={18} />
                  </span>
                  <div className="stack-xs">
                    <strong>
                      {locale === 'vi'
                        ? 'Minh bạch về giới hạn dữ liệu chấm'
                        : 'Honest null bands when inputs are absent'}
                    </strong>
                    <small>
                      {locale === 'vi'
                        ? 'Tiêu chí thiếu dữ liệu âm thanh hoặc chờ giáo viên xem lại được để trống trung thực, không bao giờ gán Band 0.'
                        : 'Criteria lacking verified audio or awaiting tutor review stay honestly blank, never assigned Band 0.'}
                    </small>
                  </div>
                </li>
              </ul>
            </div>

            <div className="stack-xs">
              <small>
                {locale === 'vi'
                  ? 'Bạn cũng có thể mở thử bàn nháp cục bộ trước khi đăng nhập:'
                  : 'You can also preview the local practice desks before signing in:'}
              </small>
              <div className="row-wrap">
                <Link
                  href="/writing/task2"
                  className="btn btn-secondary btn-sm"
                  aria-describedby={`${baseId}-guest-cta-w2-micro`}
                  data-testid="primary-cta-writing-task2"
                >
                  <IconWritingTask2 size={16} />
                  <span>
                    {locale === 'vi' ? 'Mở bàn viết Task 2' : 'Open Task 2 desk'}
                  </span>
                </Link>
                <span id={`${baseId}-guest-cta-w2-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Mở trình soạn thảo Writing Task 2 ở chế độ lưu nháp cục bộ.'
                    : 'Opens the Writing Task 2 editor in local draft mode.'}
                </span>

                <Link
                  href="/speaking"
                  className="btn btn-secondary btn-sm"
                  aria-describedby={`${baseId}-guest-cta-s-micro`}
                  data-testid="primary-cta-speaking"
                >
                  <IconSpeaking size={16} />
                  <span>
                    {locale === 'vi'
                      ? 'Mở phòng luyện nói'
                      : 'Open Speaking studio'}
                  </span>
                </Link>
                <span id={`${baseId}-guest-cta-s-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Mở phòng luyện Speaking Part 1-3 với đồng hồ chuẩn bị và thu âm cục bộ.'
                    : 'Opens Speaking Parts 1-3 with preparation timer and local recording.'}
                </span>
              </div>
            </div>
          </section>

          {/* Right Column: Clean <= 28rem Invitation Sign-In Sheet */}
          <section
            className="sheet-card stack-md"
            style={{
              flex: '1 1 min(100%, 20rem)',
              maxInlineSize: 'min(100%, 28rem)',
              width: '100%',
              minInlineSize: 0,
            }}
            aria-labelledby={`${baseId}-auth-heading`}
          >
            <div className="stack-xs">
              <h2 id={`${baseId}-auth-heading`}>
                {locale === 'vi'
                  ? 'Đăng nhập theo mã mời'
                  : 'Invitation sign-in'}
              </h2>
              <small>
                {locale === 'vi'
                  ? 'Khôi phục bản nháp và lịch sử chấm bài cô lập riêng cho tài khoản của bạn'
                  : 'Accesses drafts and feedback history isolated to your invited account'}
              </small>
            </div>

            <form
              onSubmit={(e) => void handleLoginSubmit(e)}
              noValidate
              className="stack-md"
            >
              <div className="field-group">
                <label
                  htmlFor={`${baseId}-login-email`}
                  className="field-label"
                >
                  Email
                </label>
                <input
                  ref={emailRef}
                  id={`${baseId}-login-email`}
                  name="email"
                  type="email"
                  autoComplete="username"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  required
                  value={email}
                  aria-invalid={emailErr ? 'true' : 'false'}
                  aria-describedby={
                    emailErr
                      ? `${baseId}-email-micro ${baseId}-email-err`
                      : `${baseId}-email-micro`
                  }
                  onChange={(e) => {
                    setEmail(e.target.value);
                    if (emailErr && e.target.value.includes('@')) {
                      setEmailErr(null);
                    }
                  }}
                  onBlur={() => {
                    if (email.length > 0 && !email.includes('@')) {
                      setEmailErr(
                        locale === 'vi'
                          ? 'Vui lòng nhập địa chỉ email hợp lệ.'
                          : 'Please enter a valid email address.',
                      );
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                      e.preventDefault();
                    }
                  }}
                  data-testid="login-email-input"
                />
                <span id={`${baseId}-email-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Địa chỉ email tài khoản được mời sử dụng phòng luyện.'
                    : 'Email address associated with your studio invitation.'}
                </span>
                {emailErr && (
                  <span id={`${baseId}-email-err`} className="field-error">
                    <IconAlert size={16} />
                    <span>{emailErr}</span>
                  </span>
                )}
              </div>

              <div className="field-group">
                <label htmlFor={`${baseId}-login-pass`} className="field-label">
                  {locale === 'vi' ? 'Mật khẩu' : 'Password'}
                </label>
                <div className="input-inline-group">
                  <input
                    ref={passRef}
                    id={`${baseId}-login-pass`}
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    minLength={8}
                    required
                    value={password}
                    aria-invalid={passErr ? 'true' : 'false'}
                    aria-describedby={
                      passErr
                        ? `${baseId}-pass-micro ${baseId}-pass-err`
                        : `${baseId}-pass-micro`
                    }
                    onChange={(e) => {
                      setPassword(e.target.value);
                      if (passErr && e.target.value.length >= 8) {
                        setPassErr(null);
                      }
                    }}
                    onBlur={() => {
                      if (password.length > 0 && password.length < 8) {
                        setPassErr(
                          locale === 'vi'
                            ? 'Mật khẩu cần ít nhất 8 ký tự.'
                            : 'Password must be at least 8 characters.',
                        );
                      }
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                        e.preventDefault();
                      }
                    }}
                    data-testid="login-password-input"
                  />
                  <button
                    type="button"
                    className="input-inline-btn"
                    aria-pressed={showPassword}
                    aria-label={togglePassLabel}
                    title={togglePassLabel}
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-describedby={`${baseId}-toggle-pass-micro`}
                    data-testid="toggle-password-visibility"
                  >
                    {showPassword ? (
                      <IconEyeOff size={15} />
                    ) : (
                      <IconEye size={15} />
                    )}
                    <span>
                      {showPassword
                        ? locale === 'vi'
                          ? 'Ẩn'
                          : 'Hide'
                        : locale === 'vi'
                          ? 'Hiện'
                          : 'Show'}
                    </span>
                  </button>
                </div>
                <span id={`${baseId}-toggle-pass-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Chuyển đổi ẩn hoặc hiện trực tiếp ký tự mật khẩu trên màn hình.'
                    : 'Toggles whether password characters are visible on screen.'}
                </span>
                <span id={`${baseId}-pass-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Thiết lập phiên cookie HttpOnly an toàn, không lưu mật khẩu vào trình duyệt.'
                    : 'Establishes an HttpOnly cookie session without storing passwords in browser storage.'}
                </span>
                {passErr && (
                  <span id={`${baseId}-pass-err`} className="field-error">
                    <IconAlert size={16} />
                    <span>{passErr}</span>
                  </span>
                )}
              </div>

              <div className="field-group">
                <label htmlFor={`${baseId}-login-inv`} className="field-label">
                  {locale === 'vi' ? 'Mã mời phòng luyện' : 'Invitation code'}
                </label>
                <input
                  id={`${baseId}-login-inv`}
                  name="invitation_code"
                  type="text"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={inviteCode}
                  aria-invalid="false"
                  aria-describedby={`${baseId}-inv-micro`}
                  onChange={(e) => setInviteCode(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                      e.preventDefault();
                    }
                  }}
                  data-testid="login-invite-input"
                />
                <span id={`${baseId}-inv-micro`} className="field-hint">
                  {locale === 'vi'
                    ? 'Dành cho học viên trong nhóm mời hợp lệ'
                    : 'For invited small-cohort members'}
                </span>
              </div>

              {loginApiErr && (
                <div
                  className="callout-banner callout-banner--danger row-wrap"
                  style={{ padding: 'var(--space-3)' }}
                  role="alert"
                  data-testid="login-error-alert"
                >
                  <IconAlert size={18} />
                  <span>{loginApiErr}</span>
                </div>
              )}

              <button
                type="submit"
                className="btn btn-primary"
                style={{ width: '100%' }}
                disabled={loggingIn}
                aria-describedby={`${baseId}-login-submit-micro`}
                data-testid="login-submit-button"
              >
                {loggingIn
                  ? locale === 'vi'
                    ? 'Đang xác thực...'
                    : 'Signing in...'
                  : locale === 'vi'
                    ? 'Đăng nhập phiên mời'
                    : 'Sign in with invitation'}
              </button>
              <span id={`${baseId}-login-submit-micro`} className="sr-only">
                {locale === 'vi'
                  ? 'Không lưu mật khẩu hay khóa API trong bộ nhớ trình duyệt.'
                  : 'Never stores passwords or raw API keys in browser storage.'}
              </span>
            </form>
          </section>
        </div>

        {renderFixtureAccountSwitcher()}
      </div>
    );
  }

  return (
    <div
      className="overview-shell stack-lg"
      style={{ gap: 'var(--space-5)' }}
    >
      {/* Compact Studio Header Row: Welcome + Quiet Session Chip (left) & Compact Personal Band Goal Folio (right) */}
      <header
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 'var(--space-4)',
        }}
      >
        <div
          className="stack-xs"
          style={{
            flex: '1 1 min(100%, 20rem)',
            minInlineSize: 0,
            maxInlineSize: '100%',
          }}
        >
          <small>
            {locale === 'vi'
              ? `Không gian tự học cá nhân · ${session.user.display_name}`
              : `Personal study studio · ${session.user.display_name}`}
          </small>
          <h1>
            {locale === 'vi'
              ? 'Tiếp tục mạch luyện tập của bạn'
              : 'Continue your study practice'}
          </h1>
          <div
            className="row-wrap"
            style={{
              gap: 'var(--space-2)',
              marginBlockStart: 'var(--space-1)',
              maxInlineSize: '100%',
            }}
            data-testid="overview-signed-in-panel"
          >
            <span
              className="badge badge-neutral"
              style={{ minInlineSize: 0, maxInlineSize: '100%' }}
            >
              <span
                className="status-dot-saved"
                style={{ flexShrink: 0 }}
                aria-hidden="true"
              />
              <strong data-testid="signed-in-email">
                {session.user.email}
              </strong>
            </span>
            <button
              type="button"
              className="btn btn-ghost btn-sm overview-inline-logout"
              disabled={logoutPending}
              onClick={() => void handleLogout()}
              aria-describedby={`${baseId}-ov-logout-micro`}
              data-testid="overview-logout-button"
            >
              <IconLogOut size={14} />
              <span>
                {logoutPending
                  ? locale === 'vi'
                    ? 'Đang đăng xuất...'
                    : 'Signing out...'
                  : locale === 'vi'
                    ? 'Đăng xuất'
                    : 'Sign out'}
              </span>
            </button>
            <span id={`${baseId}-ov-logout-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Thu hồi phiên trên máy chủ và xóa dữ liệu tạm của tài khoản này trên trình duyệt.'
                : 'Revokes the server session and clears local drafts for this account.'}
            </span>
          </div>
        </div>

        <form
          onSubmit={handleSaveBandSignal}
          className="parchment-card stack-xs"
          style={{
            flex: '1 1 min(100%, 25rem)',
            minInlineSize: 0,
            maxInlineSize: '100%',
            padding: 'var(--space-3) var(--space-4)',
            borderRadius: 'var(--radius-card)',
          }}
          aria-labelledby={`${baseId}-signal-heading`}
        >
          <div className="row-between" style={{ gap: 'var(--space-2)' }}>
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <IconBookmark size={16} />
              <h2
                id={`${baseId}-signal-heading`}
                style={{ fontSize: 'var(--text-subhead)' }}
              >
                {locale === 'vi'
                  ? 'Mục tiêu học tập cá nhân'
                  : 'Personal band goal'}
              </h2>
            </div>
            <span className="badge badge-spruce">Speaking &amp; Writing</span>
          </div>

          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'flex-end',
              gap: 'var(--space-2)',
            }}
          >
            <div
              className="field-group"
              style={{ flex: '1 1 min(100%, 8.5rem)', gap: '0.25rem' }}
            >
              <label
                htmlFor={`${baseId}-target-band`}
                className="field-label"
                style={{
                  fontSize: 'var(--text-micro)',
                  color: 'var(--fg-secondary)',
                }}
              >
                {locale === 'vi' ? 'Mục tiêu' : 'Target band'}
              </label>
              <select
                id={`${baseId}-target-band`}
                value={targetBand}
                onChange={(e) => {
                  setTargetBand(e.target.value);
                  setBandSavedTick(false);
                }}
                aria-describedby={`${baseId}-signal-honesty-note`}
                data-testid="target-band-select"
              >
                {['5.5', '6.0', '6.5', '7.0', '7.5', '8.0', '8.5', '9.0'].map(
                  (b) => (
                    <option key={b} value={b}>
                      Band {b}
                    </option>
                  ),
                )}
              </select>
            </div>

            <div
              className="field-group"
              style={{ flex: '1 1 min(100%, 10rem)', gap: '0.25rem' }}
            >
              <label
                htmlFor={`${baseId}-prior-band`}
                className="field-label"
                style={{
                  fontSize: 'var(--text-micro)',
                  color: 'var(--fg-secondary)',
                }}
              >
                {locale === 'vi'
                  ? 'Band gần đây (tùy chọn)'
                  : 'Recent band (optional)'}
              </label>
              <select
                id={`${baseId}-prior-band`}
                value={priorBand}
                onChange={(e) => {
                  setPriorBand(e.target.value);
                  setBandSavedTick(false);
                }}
                aria-describedby={`${baseId}-signal-honesty-note`}
                data-testid="prior-band-select"
              >
                <option value="">
                  {locale === 'vi' ? 'Chưa khai báo' : 'Not specified'}
                </option>
                {['5.0', '5.5', '6.0', '6.5', '7.0', '7.5', '8.0', '8.5'].map(
                  (b) => (
                    <option key={b} value={b}>
                      Band {b}
                    </option>
                  ),
                )}
              </select>
            </div>

            <button
              type="submit"
              className="btn btn-secondary"
              aria-describedby={`${baseId}-save-signal-micro`}
              data-testid="save-band-signal-button"
            >
              {bandSavedTick ? <IconCheck size={16} /> : null}
              <span>
                {bandSavedTick
                  ? locale === 'vi'
                    ? 'Đã lưu'
                    : 'Saved'
                  : locale === 'vi'
                    ? 'Lưu mục tiêu'
                    : 'Save goal'}
              </span>
            </button>
            <span id={`${baseId}-save-signal-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Lưu riêng cho tài khoản hiện tại và tự xóa khi đăng xuất trên thiết bị dùng chung.'
                : 'Stored exclusively for the active user and cleared on sign-out.'}
            </span>
          </div>

          <small id={`${baseId}-signal-honesty-note`}>
            {locale === 'vi'
              ? 'Định hướng lộ trình cá nhân; mỗi bài nộp đều được chấm độc lập theo tiêu chí, không dùng mục tiêu này để nâng điểm.'
              : 'Guides personal study planning only; blind scoring evaluates each submission independently without anchoring to this goal.'}
          </small>
        </form>
      </header>

      {/* Zone 1: Active Saved Drafts (Top Focal Zone whenever activeDrafts.length > 0) */}
      {activeDrafts.length > 0 && (
        <section
          className="stack-sm"
          aria-labelledby={`${baseId}-drafts-heading`}
          data-testid="user-active-drafts"
        >
          <div className="row-between">
            <div
              className="row-wrap"
              style={{ gap: 'var(--space-2)', alignItems: 'baseline' }}
            >
              <h2 id={`${baseId}-drafts-heading`}>
                {locale === 'vi'
                  ? 'Tiếp tục bài đang viết'
                  : 'Continue your active drafts'}
              </h2>
              <small>
                {locale === 'vi'
                  ? 'Lưu riêng cho tài khoản của bạn trên thiết bị này'
                  : 'Isolated to your account on this device'}
              </small>
            </div>
          </div>

          <div
            className="overview-drafts-grid"
            style={
              activeDrafts.length === 1
                ? { gridTemplateColumns: 'minmax(0, 1fr)' }
                : undefined
            }
          >
            {activeDrafts.map((d, index) => {
              const promptMeta = SYNTHETIC_QUESTION_BANK.find(
                (p) => p.id === d.promptId,
              );
              const promptTitle = promptMeta
                ? locale === 'vi'
                  ? promptMeta.titleVi
                  : promptMeta.titleEn
                : d.promptId;
              const secondaryTitle =
                promptMeta && locale === 'vi' ? promptMeta.titleEn : null;
              const wordCount = countWritingWords(d.answerText);
              const wordTarget = resolveWritingWordTarget(d);
              const progressRatio = wordTarget
                ? Math.min(1, wordCount / wordTarget)
                : 1;
              const elapsedSeconds = Math.floor(
                Math.max(0, d.elapsedBeforePauseMs) / 1000,
              );
              const trimmedPreview = d.answerText.trim();
              const resumeHref = resolvePracticeHref(d.skill, d.task, {
                promptId: d.promptId,
                module: d.module,
                mode: d.mode,
              });
              const draftResumeMicroId = `${baseId}-resume-${d.task}-${d.promptId}`;
              const isPrimaryDraft = index === 0;

              return (
                <article
                  key={`${d.skill}-${d.task}-${d.promptId}`}
                  className={
                    isPrimaryDraft
                      ? 'sheet-card folio-accent-rule stack-sm'
                      : 'sheet-card stack-sm'
                  }
                  style={{
                    padding: 'var(--space-4) var(--space-5)',
                    justifyContent: 'space-between',
                  }}
                >
                  <div className="stack-sm">
                    <div
                      className="row-between"
                      style={{ gap: 'var(--space-2)' }}
                    >
                      <div
                        className="row-wrap"
                        style={{ gap: 'var(--space-2)' }}
                      >
                        <span
                          className={
                            isPrimaryDraft
                              ? 'badge badge-spruce'
                              : 'badge badge-neutral'
                          }
                        >
                          {formatDraftTaskLabel(d)}
                        </span>
                        <span className="badge badge-neutral">
                          {formatPracticeModeLabel(d.mode, locale)}
                        </span>
                      </div>

                      <small
                        className="row-wrap"
                        style={{ gap: 'var(--space-1)' }}
                      >
                        <span
                          className="status-dot-saved"
                          aria-hidden="true"
                        />
                        <span>{copy.draftStatus[d.status]}</span>
                      </small>
                    </div>

                    <div className="stack-xs">
                      <h3>{promptTitle}</h3>
                      {secondaryTitle ? <small>{secondaryTitle}</small> : null}
                    </div>

                    {trimmedPreview.length > 0 ? (
                      <blockquote
                        lang="en"
                        className="folio-quote"
                        style={{
                          padding: 'var(--space-2) var(--space-3)',
                        }}
                      >
                        <p
                          className="line-clamp-2"
                          style={{
                            fontSize: 'var(--text-body)',
                            lineHeight: 1.6,
                            color: 'var(--fg-secondary)',
                          }}
                        >
                          {trimmedPreview}
                        </p>
                      </blockquote>
                    ) : null}
                  </div>

                  <div
                    className="row-between"
                    style={{
                      paddingBlockStart: 'var(--space-2)',
                      borderBlockStart: '1px solid var(--border-hairline)',
                    }}
                  >
                    <div className="row-wrap" style={{ gap: 'var(--space-3)' }}>
                      <div
                        className="row-wrap"
                        style={{ gap: 'var(--space-2)' }}
                      >
                        <span className="tabular-readout">
                          {wordTarget
                            ? `${wordCount} / ${wordTarget}+ ${locale === 'vi' ? 'từ' : 'words'}`
                            : `${wordCount} ${locale === 'vi' ? 'từ' : 'words'}`}
                        </span>
                        {wordTarget ? (
                          <span
                            className="word-progress-track"
                            aria-hidden="true"
                          >
                            <span
                              className="word-progress-fill"
                              style={{
                                display: 'block',
                                width: '100%',
                                transformOrigin: 'left center',
                                transform: `scaleX(${progressRatio})`,
                              }}
                            />
                          </span>
                        ) : null}
                      </div>

                      {elapsedSeconds > 0 ? (
                        <small
                          className="row-wrap tabular-nums"
                          style={{ gap: 'var(--space-1)' }}
                        >
                          <IconClock size={14} />
                          <span>{formatMinutesSeconds(elapsedSeconds)}</span>
                        </small>
                      ) : null}
                    </div>

                    <div>
                      <Link
                        href={resumeHref}
                        className={
                          isPrimaryDraft
                            ? 'btn btn-primary btn-sm'
                            : 'btn btn-secondary btn-sm'
                        }
                        aria-describedby={draftResumeMicroId}
                        data-testid={`resume-draft-${d.task}-${d.promptId}`}
                      >
                        {locale === 'vi'
                          ? 'Tiếp tục bản nháp'
                          : 'Continue draft'}
                      </Link>
                      <span id={draftResumeMicroId} className="sr-only">
                        {locale === 'vi'
                          ? 'Mở đúng phần thi, đề bài và chế độ luyện tập với nội dung bản nháp đã lưu cục bộ.'
                          : 'Opens the matching task, prompt, and practice mode with your locally saved draft.'}
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      )}

      {/* Zone 2: Start New Practice Launchers */}
      {renderPracticeLaunchers(activeDrafts.length > 0)}

      {/* Zone 3: Recent Assessments Filtered by Protocol Mode */}
      <section
        className="stack-sm"
        aria-labelledby={`${baseId}-history-heading`}
      >
        <div className="row-between" style={{ gap: 'var(--space-3)' }}>
          <div className="stack-xs">
            <h2 id={`${baseId}-history-heading`}>
              {locale === 'vi' ? 'Bài đã chấm gần đây' : 'Recent assessments'}
            </h2>
            <small>
              {locale === 'vi'
                ? 'Phân tách minh bạch theo từng chế độ luyện tập, không gộp biểu đồ xu hướng liên giao thức'
                : 'Separated transparently by practice protocol without cross-mode trend charts'}
            </small>
          </div>

          <fieldset aria-describedby={`${baseId}-hist-filter-micro`}>
            <legend className="sr-only">
              {locale === 'vi'
                ? 'Lọc bài đã chấm theo chế độ luyện tập'
                : 'Filter assessments by practice mode'}
            </legend>
            <div className="segmented-control">
              {(['all', 'daily', 'advanced', 'mock'] as const).map((m) => (
                <label key={m} className="segmented-choice">
                  <input
                    type="radio"
                    name="history_mode_filter"
                    value={m}
                    checked={modeFilter === m}
                    onChange={() => setModeFilter(m)}
                    aria-describedby={`${baseId}-hist-filter-micro`}
                    data-testid={`history-filter-${m}`}
                  />
                  <span>{formatHistoryFilterLabel(m, locale)}</span>
                </label>
              ))}
            </div>
            <span id={`${baseId}-hist-filter-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Chỉ đối chiếu các bài nộp trong cùng một chế độ giao thức.'
                : 'Compare submissions only within matching protocol conditions.'}
            </span>
          </fieldset>
        </div>

        {filteredHistory.length === 0 ? (
          <div
            className="empty-state-sheet stack-sm"
            style={{ padding: 'var(--space-5)' }}
            data-testid="history-empty-state"
          >
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <span style={{ color: 'var(--accent-ink)' }}>
                <IconFileText size={20} />
              </span>
              <h3>
                {modeFilter !== 'all' && historyItems.length > 0
                  ? locale === 'vi'
                    ? `Chưa có bài chấm ở chế độ ${formatHistoryFilterLabel(modeFilter, locale)}`
                    : `No assessments recorded in ${formatHistoryFilterLabel(modeFilter, locale)} mode`
                  : locale === 'vi'
                    ? 'Chưa có bài chấm hoàn tất cho tài khoản này'
                    : 'No completed assessments for this account yet'}
              </h3>
            </div>
            <p style={{ color: 'var(--fg-secondary)', maxInlineSize: '62ch' }}>
              {modeFilter !== 'all' && historyItems.length > 0
                ? locale === 'vi'
                  ? 'Bạn có thể chuyển bộ lọc về Tất cả để xem các bài đã chấm ở chế độ khác, hoặc mở bàn luyện tập phía trên.'
                  : 'Switch the filter back to All to view assessments from other practice modes, or start a new session above.'
                : locale === 'vi'
                  ? 'Khi bạn gửi bài Writing hoặc lượt nói Speaking, phiếu nhận xét 4 tiêu chí kèm trích dẫn nguyên văn sẽ hiển thị tại đây.'
                  : 'Once you submit a Writing essay or Speaking response, your 4-criterion feedback and verified quotes will appear here.'}
            </p>
            {modeFilter !== 'all' && historyItems.length > 0 ? (
              <div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setModeFilter('all')}
                  aria-describedby={`${baseId}-hist-reset-micro`}
                >
                  {locale === 'vi'
                    ? 'Xem tất cả bài đã chấm'
                    : 'View all assessments'}
                </button>
                <span id={`${baseId}-hist-reset-micro`} className="sr-only">
                  {locale === 'vi'
                    ? 'Đặt lại bộ lọc chế độ để hiển thị toàn bộ bài đã chấm của tài khoản.'
                    : 'Resets the mode filter to show all completed assessments for your account.'}
                </span>
              </div>
            ) : null}
          </div>
        ) : (
          <div className="stack-md">
            <div
              tabIndex={0}
              role="region"
              aria-labelledby={`${baseId}-hist-caption`}
              className="table-wrapper"
            >
              <table className="data-table" data-testid="history-table">
                <caption id={`${baseId}-hist-caption`} className="sr-only">
                  {locale === 'vi'
                    ? 'Danh sách bài đã chấm gần đây của tài khoản hiện tại'
                    : 'Recent completed assessments for the active account'}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">
                      {locale === 'vi' ? 'Bài luyện tập' : 'Practice item'}
                    </th>
                    <th scope="col">
                      {locale === 'vi' ? 'Chế độ' : 'Mode'}
                    </th>
                    <th scope="col">
                      {locale === 'vi'
                        ? 'Ước lượng bài này'
                        : 'Single-task estimate'}
                    </th>
                    <th scope="col">
                      {locale === 'vi'
                        ? 'Trạng thái & Thời điểm'
                        : 'Status & Recorded'}
                    </th>
                    <th scope="col">
                      {locale === 'vi' ? 'Thao tác' : 'Actions'}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredHistory.map((item) => {
                    const practiceHref = resolvePracticeHref(
                      item.skill,
                      item.task,
                    );
                    const isLoadingThis =
                      inspectLoadingId === item.assessmentId;
                    const formattedTime = item.createdAtIso
                      ? item.createdAtIso.slice(0, 16).replace('T', ' ')
                      : '';
                    const qualityBadge = formatQualityBadge(
                      item.quality,
                      locale,
                    );

                    return (
                      <tr key={item.assessmentId}>
                        <th scope="row">
                          <div className="stack-xs">
                            <span>{item.promptTitle}</span>
                            <small style={{ fontSize: 'var(--text-micro)' }}>
                              {formatHistoryTaskMeta(item.skill, item.task)}
                              {item.protocol
                                ? ` · ${formatProtocolLabel(item.protocol, locale)}`
                                : ''}
                            </small>
                          </div>
                        </th>
                        <td>
                          <span className="badge badge-neutral">
                            {formatPracticeModeLabel(item.mode, locale)}
                          </span>
                        </td>
                        <td className="tabular-nums">
                          {item.overallEstimate === null ? (
                            <span className="badge badge-neutral">
                              {locale === 'vi'
                                ? 'Chưa gán điểm'
                                : 'Band not assigned'}
                            </span>
                          ) : (
                            <span className="badge badge-spruce tabular-nums">
                              {`Band ${item.overallEstimate.toFixed(1)}`}
                            </span>
                          )}
                        </td>
                        <td>
                          <div className="stack-xs">
                            <div>
                              <span className={qualityBadge.className}>
                                {qualityBadge.label}
                              </span>
                            </div>
                            {formattedTime ? (
                              <small className="tabular-nums">
                                {formattedTime}
                              </small>
                            ) : null}
                          </div>
                        </td>
                        <td>
                          <div
                            className="row-wrap"
                            style={{ gap: 'var(--space-2)' }}
                          >
                            <button
                              type="button"
                              className="btn btn-soft btn-sm"
                              disabled={isLoadingThis}
                              onClick={() =>
                                void handleInspectHistoryItem(item)
                              }
                              aria-describedby={`${baseId}-hist-actions-micro`}
                              data-testid={`history-inspect-${item.assessmentId}`}
                            >
                              {isLoadingThis
                                ? locale === 'vi'
                                  ? 'Đang tải...'
                                  : 'Loading...'
                                : locale === 'vi'
                                  ? 'Xem nhận xét'
                                  : 'View critique'}
                            </button>
                            <Link
                              href={practiceHref}
                              className="btn btn-ghost btn-sm"
                              aria-describedby={`${baseId}-hist-actions-micro`}
                              data-testid={`history-practice-${item.assessmentId}`}
                            >
                              {locale === 'vi' ? 'Luyện lại' : 'Practice again'}
                            </Link>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <span id={`${baseId}-hist-actions-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Xem nhận xét tải lại phiếu đánh giá chi tiết và đối chiếu nguyên văn với bài nộp gốc; Luyện lại mở bàn học tương ứng.'
                : 'View critique reloads the full rubric evaluation and verifies quotes against your saved submission; Practice again opens the desk.'}
            </span>

            {inspectError && (
              <div
                className="callout-banner callout-banner--danger row-wrap"
                role="alert"
                data-testid="history-inspect-error"
              >
                <IconAlert size={18} />
                <span>{inspectError}</span>
              </div>
            )}

            {inspectedAssessment && inspectedHistoryItem && (
              <section
                className="sheet-card stack-md"
                aria-labelledby={`${baseId}-inspected-heading`}
                data-testid="overview-inspected-critique-panel"
              >
                <div className="row-between">
                  <h3 id={`${baseId}-inspected-heading`}>
                    {locale === 'vi'
                      ? `Phiếu nhận xét đã lưu: ${inspectedHistoryItem.promptTitle}`
                      : `Saved feedback: ${inspectedHistoryItem.promptTitle}`}
                  </h3>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setInspectedHistoryItem(null);
                      setInspectedAssessment(null);
                    }}
                    aria-describedby={`${baseId}-close-inspect-micro`}
                    data-testid="close-inspected-critique-button"
                  >
                    <IconClose size={16} />
                    <span>
                      {locale === 'vi' ? 'Đóng phiếu xem lại' : 'Close critique'}
                    </span>
                  </button>
                  <span
                    id={`${baseId}-close-inspect-micro`}
                    className="sr-only"
                  >
                    {locale === 'vi'
                      ? 'Ẩn phiếu nhận xét đang mở mà không xóa mục lịch sử.'
                      : 'Collapses the open critique sheet while keeping your history entry.'}
                  </span>
                </div>
                <AssessmentCritiqueSheet
                  originalText={inspectedHistoryItem.rawAnswer}
                  assessment={inspectedAssessment}
                  practiceAgainHref={resolvePracticeHref(
                    inspectedHistoryItem.skill,
                    inspectedHistoryItem.task,
                  )}
                />
              </section>
            )}
          </div>
        )}
      </section>

      {/* Quiet Compact Single-Row Dev Fixture Account Switcher */}
      {renderFixtureAccountSwitcher()}
    </div>
  );
}
