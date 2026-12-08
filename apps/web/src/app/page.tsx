'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
import { type AssessmentResponse, type PracticeMode } from '@/lib/contracts';
import {
  countWritingWords,
  type LocalHistorySummary,
} from '@/lib/draft-idempotency';
import { SYNTHETIC_FIXTURE_ACCOUNTS } from '@/lib/fixture-engine';
import {
  localizeApiErrorMessage,
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
} from '@/lib/i18n';
import { buildWritingPracticeHref } from '@/lib/nav-utils';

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
  const [password, setPassword] = useState<string>('InviteOnly-Demo-Pass-2026!');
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
    () => (activeUserId ? draftStore.listActiveDraftsForUser(activeUserId) : []),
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

  return (
    <div className="stack-lg">
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Bàn học IELTS Speaking & Writing'
            : 'IELTS Speaking & Writing Study Desk'}
        </h1>
        <p>
          {locale === 'vi'
            ? ' Bắt đầu viết hoặc thu âm ngay bên dưới. Ứng dụng này chỉ phục vụ luyện Speaking & Writing cho nhóm nhỏ, không phải dịch vụ chấm 4 kỹ năng.'
            : 'Continue your writing or speaking practice directly below. Scoped strictly to Speaking and Writing for small-cohort study.'}
        </p>

        <div className="row-wrap">
          <div className="stack-sm">
            <Link
              href="/writing/task2"
              className="btn btn-primary"
              aria-describedby={`${baseId}-cta-w-micro`}
              data-testid="primary-cta-writing-task2"
            >
              {locale === 'vi'
                ? 'Tiếp tục viết Writing Task 2'
                : 'Continue Writing Task 2'}
            </Link>
            <span id={`${baseId}-cta-w-micro`} className="microtext">
              {locale === 'vi'
                ? 'Mở ngay trình soạn thảo, giữ bản nháp riêng và nhận phiếu nhận xét 4 tiêu chí.'
                : 'Opens the plain-text sheet with isolated autosave and 4-criterion critique.'}
            </span>
          </div>

          <div className="stack-sm">
            <Link
              href="/speaking"
              className="btn"
              aria-describedby={`${baseId}-cta-s-micro`}
              data-testid="primary-cta-speaking"
            >
              {locale === 'vi'
                ? 'Luyện Speaking Part 1-3'
                : 'Practice Speaking Parts 1-3'}
            </Link>
            <span id={`${baseId}-cta-s-micro`} className="microtext">
              {locale === 'vi'
                ? 'Xin quyền micro sau thao tác bấm, nghe lại tệp thu và kiểm tra mốc thời gian.'
                : 'Requests microphone only on click, with local playback and timestamp review.'}
            </span>
          </div>
        </div>
      </header>

      {/* Invitation Session Login / Account Isolation Panel */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-auth-heading`}
      >
        <h2 id={`${baseId}-auth-heading`}>
          {locale === 'vi'
            ? 'Phiên đăng nhập theo mã mời (Invitation Session)'
            : 'Invitation-Only Session & Account Isolation'}
        </h2>

        {sessionLoading && !session ? (
          <div
            className="callout-box stack-sm"
            role="status"
            data-testid="overview-session-hydrating"
          >
            <strong>
              {locale === 'vi'
                ? 'Đang khôi phục phiên đăng nhập...'
                : 'Restoring active session...'}
            </strong>
            <small>
              {locale === 'vi'
                ? 'Đang xác minh phiên cookie hiện tại trước khi nạp bản nháp và lịch sử riêng của tài khoản.'
                : 'Verifying your active session cookie before loading account-isolated drafts and history.'}
            </small>
          </div>
        ) : session ? (
          <div className="stack-md" data-testid="overview-signed-in-panel">
            <div
              className="row-wrap"
              style={{ justifyContent: 'space-between', alignItems: 'center' }}
            >
              <p>
                {locale === 'vi' ? 'Đang đăng nhập:' : 'Signed in as:'}{' '}
                <strong data-testid="signed-in-email">{session.user.email}</strong> (
                {session.user.display_name})
              </p>
              <div className="stack-sm">
                <button
                  type="button"
                  className="btn"
                  disabled={logoutPending}
                  onClick={() => void handleLogout()}
                  aria-describedby={`${baseId}-ov-logout-micro`}
                  data-testid="overview-logout-button"
                >
                  {logoutPending
                    ? locale === 'vi'
                      ? 'Đang đăng xuất...'
                      : 'Signing out...'
                    : locale === 'vi'
                      ? 'Đăng xuất phiên này'
                      : 'Sign out of session'}
                </button>
                <span id={`${baseId}-ov-logout-micro`} className="microtext">
                  {locale === 'vi'
                    ? 'Thu hồi phiên trên máy chủ và xóa dữ liệu tạm của tài khoản này trên trình duyệt.'
                    : 'Revokes the server session and clears local drafts for this account.'}
                </span>
              </div>
            </div>

            {activeDrafts.length > 0 && (
              <div className="callout-box stack-sm" data-testid="user-active-drafts">
                <strong>
                  {locale === 'vi'
                    ? `Bạn có ${activeDrafts.length} bản nháp đang lưu trên thiết bị cho riêng tài khoản này:`
                    : `You have ${activeDrafts.length} local draft(s) isolated to this account:`}
                </strong>
                <ul className="stack-sm">
                  {activeDrafts.map((d) => {
                    const promptMeta = SYNTHETIC_QUESTION_BANK.find(
                      (p) => p.id === d.promptId,
                    );
                    const promptTitle = promptMeta
                      ? locale === 'vi'
                        ? promptMeta.titleVi
                        : promptMeta.titleEn
                      : d.promptId;
                    const wordCount = countWritingWords(d.answerText);
                    const resumeHref = resolvePracticeHref(d.skill, d.task, {
                      promptId: d.promptId,
                      module: d.module,
                      mode: d.mode,
                    });
                    const draftResumeMicroId = `${baseId}-resume-${d.task}-${d.promptId}`;
                    return (
                      <li key={`${d.task}-${d.promptId}`} className="stack-sm">
                        <span>
                          <strong>{d.task.toUpperCase()}</strong> ({d.mode}) -{' '}
                          {promptTitle} -{' '}
                          <span className="tabular-readout">
                            {wordCount} {locale === 'vi' ? 'từ' : 'words'}
                          </span>{' '}
                          - {copy.draftStatus[d.status]}
                        </span>
                        <div>
                          <Link
                            href={resumeHref}
                            className="btn"
                            aria-describedby={draftResumeMicroId}
                            data-testid={`resume-draft-${d.task}-${d.promptId}`}
                          >
                            {locale === 'vi'
                              ? 'Tiếp tục bản nháp'
                              : 'Continue draft'}
                          </Link>
                          <span id={draftResumeMicroId} className="microtext">
                            {locale === 'vi'
                              ? 'Mở đúng phần thi, đề bài và chế độ luyện tập với nội dung bản nháp đã lưu cục bộ.'
                              : 'Opens the matching task, prompt, and practice mode with your locally saved draft.'}
                          </span>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}

            <form
              onSubmit={handleSaveBandSignal}
              className="stack-md"
              aria-labelledby={`${baseId}-signal-heading`}
            >
              <h3 id={`${baseId}-signal-heading`}>
                {locale === 'vi'
                  ? 'Tín hiệu mục tiêu & band gần đây của người học'
                  : 'Learner Target & Recent Band Signal'}
              </h3>
              <div className="row-wrap">
                <div className="field-group" style={{ flex: '1 1 14rem' }}>
                  <label htmlFor={`${baseId}-target-band`} className="field-label">
                    {locale === 'vi' ? 'Target Band mong muốn' : 'Target Band'}
                  </label>
                  <select
                    id={`${baseId}-target-band`}
                    value={targetBand}
                    onChange={(e) => setTargetBand(e.target.value)}
                    aria-describedby={`${baseId}-target-micro`}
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
                  <span id={`${baseId}-target-micro`} className="microtext">
                    {locale === 'vi'
                      ? 'Dùng để gợi ý lộ trình ôn tập; tuyệt đối không truyền vào bộ chấm mù để nâng điểm.'
                      : 'Used only for study planning; never passed into blind rubric scoring.'}
                  </span>
                </div>

                <div className="field-group" style={{ flex: '1 1 14rem' }}>
                  <label htmlFor={`${baseId}-prior-band`} className="field-label">
                    {locale === 'vi'
                      ? 'Band kỳ thi gần đây tự khai (tùy chọn)'
                      : 'Self-reported recent test band (optional)'}
                  </label>
                  <select
                    id={`${baseId}-prior-band`}
                    value={priorBand}
                    onChange={(e) => setPriorBand(e.target.value)}
                    aria-describedby={`${baseId}-prior-micro`}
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
                  <span id={`${baseId}-prior-micro`} className="microtext">
                    {locale === 'vi'
                      ? 'Tín hiệu tự khai: nếu bài mới viết yếu hơn, kết quả vẫn chấm đúng thực chất bài nộp hiện tại.'
                      : 'Learner signal only: an underperforming new essay is still scored strictly on its own merits.'}
                  </span>
                </div>
              </div>

              <div className="stack-sm">
                <button
                  type="submit"
                  className="btn"
                  aria-describedby={`${baseId}-save-signal-micro`}
                  data-testid="save-band-signal-button"
                >
                  {locale === 'vi'
                    ? 'Lưu tín hiệu mục tiêu'
                    : 'Save target band signal'}
                </button>
                <span id={`${baseId}-save-signal-micro`} className="microtext">
                  {locale === 'vi'
                    ? 'Lưu riêng cho tài khoản hiện tại và tự xóa khi đăng xuất trên máy dùng chung.'
                    : 'Stored exclusively for the active user and cleared on sign-out.'}
                </span>
              </div>
            </form>
          </div>
        ) : (
          <form onSubmit={(e) => void handleLoginSubmit(e)} noValidate className="stack-md">
            <div className="field-group">
              <label htmlFor={`${baseId}-login-email`} className="field-label">
                Email *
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
                  if (emailErr && e.target.value.includes('@')) setEmailErr(null);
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
              <span id={`${baseId}-email-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Địa chỉ email tài khoản được mời sử dụng phòng luyện.'
                  : 'Email address associated with your lab invitation.'}
              </span>
              {emailErr && (
                <span id={`${baseId}-email-err`} className="field-error">
                  {emailErr}
                </span>
              )}
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-login-pass`} className="field-label">
                {locale === 'vi' ? 'Mật khẩu *' : 'Password *'}
              </label>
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
                  if (passErr && e.target.value.length >= 8) setPassErr(null);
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
              <div className="stack-sm">
                <button
                  type="button"
                  className="btn"
                  aria-pressed={showPassword}
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-describedby={`${baseId}-toggle-pass-micro`}
                  data-testid="toggle-password-visibility"
                >
                  {showPassword
                    ? locale === 'vi'
                      ? 'Ẩn mật khẩu'
                      : 'Hide password'
                    : locale === 'vi'
                      ? 'Hiện mật khẩu'
                      : 'Show password'}
                </button>
                <span id={`${baseId}-toggle-pass-micro`} className="microtext">
                  {locale === 'vi'
                    ? 'Lưu ý: Bật hiện mật khẩu sẽ hiển thị trực tiếp ký tự trên màn hình.'
                    : 'Note: Showing your password displays the characters on screen.'}
                </span>
              </div>
              <span id={`${baseId}-pass-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Thiết lập phiên cookie HttpOnly SameSite=Lax và cấp mã CSRF.'
                  : 'Establishes an HttpOnly SameSite=Lax cookie session with CSRF protection.'}
              </span>
              {passErr && (
                <span id={`${baseId}-pass-err`} className="field-error">
                  {passErr}
                </span>
              )}
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-login-inv`} className="field-label">
                {locale === 'vi' ? 'Mã mời (Invitation code)' : 'Invitation code'}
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
              <span id={`${baseId}-inv-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Dành cho nhóm học 3 đến 5 thành viên có mã mời hợp lệ.'
                  : 'Restricts access to invited small-group learners.'}
              </span>
            </div>

            {loginApiErr && (
              <div className="field-error" role="alert" data-testid="login-error-alert">
                {loginApiErr}
              </div>
            )}

            <div className="stack-sm">
              <button
                type="submit"
                className="btn btn-primary"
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
              <span id={`${baseId}-login-submit-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Không lưu mật khẩu hay khóa API trong bộ nhớ trình duyệt.'
                  : 'Never stores passwords or raw API keys in browser storage.'}
              </span>
            </div>
          </form>
        )}

        {adapterMode === 'fixture' && (
          <div className="stack-sm" data-testid="fixture-account-switcher">
            <small>
              <strong>
                {locale === 'vi'
                  ? 'Chuyển nhanh tài khoản Synthetic (kiểm chứng cô lập dữ liệu User A / User B / Admin):'
                  : 'Quick switch synthetic accounts (verifies User A vs User B vs Admin isolation):'}
              </strong>
            </small>
            <div className="row-wrap">
              {SYNTHETIC_FIXTURE_ACCOUNTS.map((acct) => {
                const swMicroId = `${baseId}-sw-${acct.role}-${acct.locale}`;
                return (
                  <div key={acct.user_id} className="stack-sm">
                    <button
                      type="button"
                      className="btn"
                      onClick={() => void handleQuickSwitchAccount(acct)}
                      aria-describedby={swMicroId}
                      data-testid={`switch-user-${acct.email}`}
                    >
                      {acct.display_name}
                    </button>
                    <span id={swMicroId} className="microtext">
                      {acct.email} ({acct.role})
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* Submission History Filtered by Protocol Mode (Zero Cross-Protocol Trend Charts!) */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-history-heading`}
      >
        <h2 id={`${baseId}-history-heading`}>
          {locale === 'vi'
            ? 'Lịch sử bài nộp của tài khoản hiện tại'
            : 'Submission History for Active Account'}
        </h2>
        <p className="microtext">
          {locale === 'vi'
            ? 'Không vẽ biểu đồ đường xu hướng gộp giữa Daily, Advanced và Mock vì mỗi chế độ dùng giao thức và điều kiện hỗ trợ khác nhau.'
            : 'Cross-protocol trend lines are intentionally omitted because Daily, Advanced, and Mock runs follow incomparable protocols.'}
        </p>

        <fieldset
          className="control-fieldset"
          aria-describedby={`${baseId}-hist-filter-micro`}
        >
          <legend>
            {locale === 'vi'
              ? 'Lọc lịch sử theo chế độ (Protocol Mode)'
              : 'Filter history by protocol mode'}
          </legend>
          <div className="choice-row">
            {(['all', 'daily', 'advanced', 'mock'] as const).map((m) => (
              <label key={m} className="choice-item">
                <input
                  type="radio"
                  name="history_mode_filter"
                  value={m}
                  checked={modeFilter === m}
                  onChange={() => setModeFilter(m)}
                  aria-describedby={`${baseId}-hist-filter-micro`}
                  data-testid={`history-filter-${m}`}
                />
                <span>{m.toUpperCase()}</span>
              </label>
            ))}
          </div>
          <span id={`${baseId}-hist-filter-micro`} className="microtext">
            {locale === 'vi'
              ? 'Chỉ đối chiếu các bài nộp trong cùng một chế độ giao thức.'
              : 'Compare submissions only within matching protocol conditions.'}
          </span>
        </fieldset>

        {filteredHistory.length === 0 ? (
          <div className="callout-box" data-testid="history-empty-state">
            <p>
              {locale === 'vi'
                ? 'Chưa có bài nộp nào trong bộ lọc hiện tại cho tài khoản này. Hãy mở Writing Task 2 hoặc Speaking để bắt đầu bài đầu tiên.'
                : 'No submissions recorded under this filter for the current account yet. Start a Writing Task 2 or Speaking session above.'}
            </p>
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
                <caption id={`${baseId}-hist-caption`}>
                  {locale === 'vi'
                    ? 'Danh sách bài đã chấm của tài khoản hiện tại'
                    : 'Completed assessments for current account'}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">{locale === 'vi' ? 'Đề bài' : 'Prompt'}</th>
                    <th scope="col">{locale === 'vi' ? 'Chế độ' : 'Mode'}</th>
                    <th scope="col">{locale === 'vi' ? 'Giao thức' : 'Protocol'}</th>
                    <th scope="col">
                      {locale === 'vi'
                        ? 'Ước lượng bài đơn lẻ'
                        : 'Single-Task Estimate'}
                    </th>
                    <th scope="col">{locale === 'vi' ? 'Chất lượng' : 'Quality'}</th>
                    <th scope="col">{locale === 'vi' ? 'Thời điểm' : 'Recorded'}</th>
                    <th scope="col">{locale === 'vi' ? 'Thao tác' : 'Actions'}</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredHistory.map((item) => {
                    const practiceHref = resolvePracticeHref(item.skill, item.task);
                    const isLoadingThis = inspectLoadingId === item.assessmentId;
                    const formattedTime = item.createdAtIso
                      ? item.createdAtIso.slice(0, 16).replace('T', ' ')
                      : '';
                    return (
                      <tr key={item.assessmentId}>
                        <th
                          scope="row"
                          data-label={locale === 'vi' ? 'Đề bài' : 'Prompt'}
                        >
                          {item.promptTitle}
                        </th>
                        <td data-label={locale === 'vi' ? 'Chế độ' : 'Mode'}>
                          {item.mode.toUpperCase()}
                        </td>
                        <td data-label={locale === 'vi' ? 'Giao thức' : 'Protocol'}>
                          {item.protocol}
                        </td>
                        <td
                          data-label={
                            locale === 'vi'
                              ? 'Ước lượng bài đơn lẻ'
                              : 'Single-Task Estimate'
                          }
                          className="tabular-readout"
                        >
                          {item.overallEstimate === null
                            ? locale === 'vi'
                              ? 'null (Để trống)'
                              : 'null (Withheld)'
                            : `Band ${item.overallEstimate.toFixed(1)}`}
                        </td>
                        <td data-label={locale === 'vi' ? 'Chất lượng' : 'Quality'}>
                          {item.quality}
                        </td>
                        <td
                          data-label={locale === 'vi' ? 'Thời điểm' : 'Recorded'}
                          className="tabular-readout"
                        >
                          {formattedTime}
                        </td>
                        <td data-label={locale === 'vi' ? 'Thao tác' : 'Actions'}>
                          <div className="row-wrap">
                            <button
                              type="button"
                              className="btn"
                              disabled={isLoadingThis}
                              onClick={() => void handleInspectHistoryItem(item)}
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
                              className="btn"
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
            <span id={`${baseId}-hist-actions-micro`} className="microtext">
              {locale === 'vi'
                ? 'Xem nhận xét tải lại kết quả GET /api/v1/assessments/{id} và đối chiếu nguyên văn với bài nộp gốc; Luyện lại mở bàn học tương ứng.'
                : 'View critique fetches GET /api/v1/assessments/{id} and verifies quotes against your saved raw answer; Practice again opens the desk.'}
            </span>

            {inspectError && (
              <div
                className="callout-box"
                role="alert"
                data-testid="history-inspect-error"
              >
                {inspectError}
              </div>
            )}

            {inspectedAssessment && inspectedHistoryItem && (
              <div
                className="stack-md"
                data-testid="overview-inspected-critique-panel"
              >
                <div
                  className="row-wrap"
                  style={{ justifyContent: 'space-between', alignItems: 'center' }}
                >
                  <h3>
                    {locale === 'vi'
                      ? `Đang xem lại: ${inspectedHistoryItem.promptTitle}`
                      : `Reviewing saved critique: ${inspectedHistoryItem.promptTitle}`}
                  </h3>
                  <div className="stack-sm">
                    <button
                      type="button"
                      className="btn"
                      onClick={() => {
                        setInspectedHistoryItem(null);
                        setInspectedAssessment(null);
                      }}
                      aria-describedby={`${baseId}-close-inspect-micro`}
                      data-testid="close-inspected-critique-button"
                    >
                      {locale === 'vi' ? 'Đóng phiếu xem lại' : 'Close critique'}
                    </button>
                    <span
                      id={`${baseId}-close-inspect-micro`}
                      className="microtext"
                    >
                      {locale === 'vi'
                        ? 'Ẩn phiếu nhận xét đang mở mà không xóa mục lịch sử.'
                        : 'Collapses the open critique sheet while keeping your history entry.'}
                    </span>
                  </div>
                </div>
                <AssessmentCritiqueSheet
                  originalText={inspectedHistoryItem.rawAnswer}
                  assessment={inspectedAssessment}
                  practiceAgainHref={resolvePracticeHref(
                    inspectedHistoryItem.skill,
                    inspectedHistoryItem.task,
                  )}
                />
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
