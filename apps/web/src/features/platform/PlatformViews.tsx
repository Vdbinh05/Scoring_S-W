'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { AtelierDialog } from '@/components/lumiband/AtelierDialog';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import {
  MimiMascot,
  type MimiPose,
} from '@/components/lumiband/MimiMascot';
import { PublicShell } from '@/components/lumiband/PublicShell';
import { WorkbenchShell } from '@/components/lumiband/WorkbenchShell';
import type {
  AdminProvidersV2Response,
  ByokConnectionV2Response,
  CustomPracticePrivacyExportV2Response,
  CustomPracticeQuestionBankItemV2,
} from '@/contracts/v2/sw-api-v2.types';
import { createStrongUuid } from '@/services/security-utils';

/* ==========================================================================
   1. Question Bank (/question-bank & /bank)
   Reproduces V2.1 09-question-bank-1440x900.png + CRUD/Archive + F07 Shared Visual Recovery
   ========================================================================== */

export function QuestionBankView() {
  const { adapter, guardedNavigate, pushToast } = useLumiBand();

  const [sourceFilter, setSourceFilter] = useState<'all' | 'custom' | 'catalog'>(
    'all',
  );
  const [skillFilter, setSkillFilter] = useState<'all' | 'speaking' | 'writing'>(
    'all',
  );
  const [includeArchived, setIncludeArchived] = useState(false);
  const [searchText, setSearchText] = useState('');
  const [items, setItems] = useState<
    ReadonlyArray<CustomPracticeQuestionBankItemV2>
  >([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newSkill, setNewSkill] = useState<'writing' | 'speaking'>('writing');
  const [newTask, setNewTask] = useState<'task2' | 'task1' | 'part1' | 'part2' | 'part3'>('task2');
  const [newTitle, setNewTitle] = useState('');
  const [newPrompt, setNewPrompt] = useState('');

  const [editItem, setEditItem] =
    useState<CustomPracticeQuestionBankItemV2 | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editPrompt, setEditPrompt] = useState('');

  const loadQuestions = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    const res = await adapter.listQuestions({
      source: sourceFilter,
      ...(skillFilter !== 'all' ? { skill: skillFilter } : {}),
      include_archived: includeArchived,
      ...(searchText.trim() ? { q: searchText.trim() } : {}),
      profileOverride: 'custom-practice-v1',
    });
    if (!res.ok) {
      setErrorMsg(res.error.userMessageVi);
      setLoading(false);
      return;
    }
    setItems(res.data.items);
    setLoading(false);
  }, [adapter, sourceFilter, skillFilter, includeArchived, searchText]);

  useEffect(() => {
    void loadQuestions();
  }, [loadQuestions]);

  const customItems = items.filter((i) => i.source === 'custom');
  const catalogItems = items.filter((i) => i.source !== 'custom');

  const handleQuickCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newPrompt.trim()) return;
    const res = await adapter.createCustomQuestion({
      idempotencyKey: createStrongUuid(),
      payload: {
        title: newTitle.trim() || newPrompt.trim().slice(0, 60),
        skill: newSkill,
        task: newTask,
        ...(newSkill === 'writing'
          ? {
              module: 'academic',
              task_subtype:
                newTask === 'task1'
                  ? 'academic_visual_report'
                  : 'academic_essay',
              stimulus_source: 'none',
            }
          : {}),
        prompt: newPrompt.trim(),
      },
    });
    if (!res.ok) {
      setErrorMsg(res.error.userMessageVi);
      return;
    }
    setCreateModalOpen(false);
    setNewTitle('');
    setNewPrompt('');
    pushToast('Đã thêm đề mới vào Kho đề của tôi.', 'success');
    await loadQuestions();
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editItem || !editPrompt.trim()) return;
    const res = await adapter.updateCustomQuestion({
      questionId: editItem.question_id,
      idempotencyKey: createStrongUuid(),
      payload: {
        title: editTitle.trim() || null,
        prompt: editPrompt.trim(),
      },
    });
    if (!res.ok) {
      setErrorMsg(res.error.userMessageVi);
      return;
    }
    setEditItem(null);
    pushToast(`Đã cập nhật đề lên phiên bản ${res.data.version}.`, 'success');
    await loadQuestions();
  };

  const handleToggleArchive = async (q: CustomPracticeQuestionBankItemV2) => {
    const res = await adapter.updateCustomQuestion({
      questionId: q.question_id,
      idempotencyKey: createStrongUuid(),
      payload: {
        is_archived: !q.is_archived,
      },
    });
    if (!res.ok) {
      pushToast(res.error.userMessageVi, 'danger');
      return;
    }
    pushToast(
      q.is_archived ? 'Đã khôi phục đề từ mục lưu trữ.' : 'Đã chuyển đề vào lưu trữ.',
      'success',
    );
    await loadQuestions();
  };

  const handleDeleteCustom = async (q: CustomPracticeQuestionBankItemV2) => {
    const res = await adapter.deleteCustomQuestion(q.question_id);
    if (!res.ok) {
      pushToast(res.error.userMessageVi, 'danger');
      return;
    }
    pushToast('Đã xóa đề tự tạo khỏi danh sách (lịch sử bài chấm cũ vẫn giữ nguyên).', 'success');
    await loadQuestions();
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <span className="badge badge-brand" style={{ width: 'fit-content' }}>
              Đề cá nhân tách biệt theo tài khoản · Danh mục hệ thống chỉ đọc
            </span>
            <h1>Kho Đề Luyện Tập &amp; Đề Tự Tạo Của Tôi</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Đề biên soạn sẵn luôn ở chế độ chỉ đọc; đề bạn tự lưu chỉ hiển thị
              trong tài khoản của bạn và giữ nguyên bản chụp lịch sử ngay cả khi
              sửa hoặc xóa.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => setCreateModalOpen(true)}
              data-testid="qbank-open-create-modal"
            >
              + Tạo nhanh đề mới
            </button>
            <GuardedLink
              href="/speaking/custom"
              className="btn btn-speaking btn-sm"
            >
              + Bàn tạo đề Nói
            </GuardedLink>
            <GuardedLink
              href="/writing/custom"
              className="btn btn-writing btn-sm"
            >
              + Bàn tạo đề Viết
            </GuardedLink>
          </div>
        </div>

        <div className="card stack-sm">
          <div className="flex-between">
            <div className="chip-row">
              {(
                [
                  { id: 'all', label: 'Tất cả nguồn' },
                  { id: 'custom', label: `Đề của tôi (${customItems.length})` },
                  {
                    id: 'catalog',
                    label: `Kho đề biên soạn sẵn (${catalogItems.length})`,
                  },
                ] as const
              ).map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={`chip${sourceFilter === s.id ? ' is-active' : ''}`}
                  aria-pressed={sourceFilter === s.id}
                  onClick={() => setSourceFilter(s.id)}
                >
                  {s.label}
                </button>
              ))}

              {(
                [
                  { id: 'all', label: 'Mọi kỹ năng' },
                  { id: 'speaking', label: 'Speaking' },
                  { id: 'writing', label: 'Writing' },
                ] as const
              ).map((sk) => (
                <button
                  key={sk.id}
                  type="button"
                  className={`chip${skillFilter === sk.id ? ' is-active' : ''}`}
                  aria-pressed={skillFilter === sk.id}
                  onClick={() => setSkillFilter(sk.id)}
                >
                  {sk.label}
                </button>
              ))}

              <button
                type="button"
                className={`chip${includeArchived ? ' is-active' : ''}`}
                aria-pressed={includeArchived}
                onClick={() => setIncludeArchived(!includeArchived)}
                data-testid="qbank-toggle-archived"
              >
                Hiện cả đề đã lưu trữ
              </button>
            </div>

            <div style={{ minWidth: 220, flex: 1, maxWidth: 320 }}>
              <label htmlFor="qbank-search" className="sr-only">
                Tìm trong kho đề
              </label>
              <input
                id="qbank-search"
                className="input"
                type="search"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Tìm theo tiêu đề hoặc nội dung đề..."
              />
            </div>
          </div>
        </div>

        {errorMsg ? (
          <div className="banner banner-danger" role="alert">
            <div>{errorMsg}</div>
          </div>
        ) : null}

        {loading ? (
          <div className="card">Đang tải Kho đề...</div>
        ) : (
          <>
            {sourceFilter !== 'catalog' ? (
              <section className="stack-md">
                <h2>Đề tự tạo của tôi ({customItems.length})</h2>
                {customItems.length === 0 ? (
                  <div className="card card-paper flex-between">
                    <div className="stack-xs">
                      <strong>Chưa có đề tự tạo nào trong danh sách này</strong>
                      <p className="field-hint">
                        Lưu các đề bài trên lớp hoặc đề tự sưu tầm để luyện và
                        theo dõi nhiều phiên bản sửa bài.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setCreateModalOpen(true)}
                    >
                      Tạo đề đầu tiên
                    </button>
                  </div>
                ) : (
                  <div className="grid-2">
                    {customItems.map((q) => {
                      const taskReadable =
                        q.task === 'task1'
                          ? 'Task 1'
                          : q.task === 'task2'
                            ? 'Task 2'
                            : q.task === 'part1'
                              ? 'Part 1'
                              : q.task === 'part2'
                                ? 'Part 2'
                                : 'Part 3';
                      const visualWasReset =
                        q.task_subtype === 'academic_visual_report' &&
                        q.stimulus_source === 'none' &&
                        (q.version_num ?? 1) > 1;

                      return (
                        <div
                          key={q.question_id}
                          className="card stack-sm"
                          data-testid={`custom-question-card-${q.question_id}`}
                        >
                          <div className="flex-between">
                            <div
                              style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}
                            >
                              <span
                                className={`badge ${q.skill === 'speaking' ? 'badge-speaking' : 'badge-writing'}`}
                              >
                                {q.skill === 'speaking'
                                  ? 'Speaking'
                                  : 'Writing'}{' '}
                                · {taskReadable}
                              </span>
                              <span className="badge badge-neutral">
                                Phiên bản {q.version}
                              </span>
                              {q.is_archived ? (
                                <span className="badge badge-warning">
                                  Đã lưu trữ
                                </span>
                              ) : null}
                            </div>
                          </div>

                          <h3>{q.title ?? 'Đề tự tạo không tiêu đề'}</h3>
                          <p
                            style={{
                              fontSize: '0.86rem',
                              color: 'var(--ink-secondary)',
                            }}
                          >
                            {q.prompt.slice(0, 180)}
                            {q.prompt.length > 180 ? '...' : ''}
                          </p>

                          {visualWasReset ? (
                            <div className="banner banner-warning">
                              <div>
                                Ảnh biểu đồ gắn trước đây đã được gỡ nên đề đã
                                chuyển về chế độ không ảnh (bạn có thể tải ảnh
                                mới khi mở bàn viết).
                              </div>
                            </div>
                          ) : null}

                          <div
                            className="flex-between"
                            style={{
                              paddingTop: 8,
                              borderTop: '1px solid var(--border-subtle)',
                            }}
                          >
                            <div
                              style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}
                            >
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                onClick={() => {
                                  setEditItem(q);
                                  setEditTitle(q.title ?? '');
                                  setEditPrompt(q.prompt);
                                }}
                              >
                                Sửa đề
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                onClick={() => void handleToggleArchive(q)}
                              >
                                {q.is_archived ? 'Khôi phục' : 'Lưu trữ'}
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                style={{ color: 'var(--status-danger-ink)' }}
                                onClick={() => void handleDeleteCustom(q)}
                              >
                                Xóa đề
                              </button>
                            </div>

                            <button
                              type="button"
                              className={`btn btn-sm ${q.skill === 'speaking' ? 'btn-speaking' : 'btn-writing'}`}
                              onClick={() =>
                                guardedNavigate(
                                  q.skill === 'speaking'
                                    ? `/speaking/custom?question_id=${encodeURIComponent(q.question_id)}`
                                    : `/writing/custom?question_id=${encodeURIComponent(q.question_id)}`,
                                )
                              }
                            >
                              <span>Luyện đề này</span>
                              <LumiIcon name="arrowRight" size="sm" />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            ) : null}

            {sourceFilter !== 'custom' ? (
              <section className="stack-md">
                <h2>Kho đề biên soạn sẵn ({catalogItems.length})</h2>
                <div className="grid-3">
                  {catalogItems.map((c) => (
                    <div key={c.question_id} className="card stack-sm">
                      <div className="flex-between">
                        <span
                          className={`badge ${c.skill === 'speaking' ? 'badge-speaking' : 'badge-writing'}`}
                        >
                          {c.skill === 'speaking' ? 'Speaking' : 'Writing'} ·{' '}
                          {c.task.toUpperCase()}
                        </span>
                        <span className="badge badge-neutral">Chỉ đọc</span>
                      </div>
                      <h3>{c.title ?? 'Đề luyện tập'}</h3>
                      <p
                        style={{
                          fontSize: '0.84rem',
                          color: 'var(--ink-secondary)',
                        }}
                      >
                        {c.prompt.slice(0, 140)}...
                      </p>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ marginTop: 'auto', width: 'fit-content' }}
                        onClick={() =>
                          guardedNavigate(
                            c.skill === 'speaking'
                              ? `/speaking/practice?topic=${encodeURIComponent(c.question_id)}`
                              : `/writing/editor?task=${c.task}&module=${c.module === 'general_training' ? 'general' : 'academic'}&prompt=${encodeURIComponent(c.question_id)}`,
                          )
                        }
                      >
                        <span>Mở luyện</span>
                        <LumiIcon name="arrowRight" size="sm" />
                      </button>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}
          </>
        )}
      </div>

      {/* Quick Create Custom Question Modal */}
      <AtelierDialog
        open={createModalOpen}
        title="Tạo đề tự luyện mới trong Kho đề của tôi"
        onClose={() => setCreateModalOpen(false)}
      >
        <form className="stack-md" onSubmit={(e) => void handleQuickCreate(e)}>
          <div className="grid-2">
            <div className="field">
              <label className="field-label" htmlFor="qb-new-skill">
                Kỹ năng
              </label>
              <select
                id="qb-new-skill"
                className="select"
                value={newSkill}
                onChange={(e) => {
                  const sk =
                    e.target.value === 'speaking' ? 'speaking' : 'writing';
                  setNewSkill(sk);
                  setNewTask(sk === 'speaking' ? 'part1' : 'task2');
                }}
              >
                <option value="writing">Writing</option>
                <option value="speaking">Speaking</option>
              </select>
            </div>
            <div className="field">
              <label className="field-label" htmlFor="qb-new-task">
                Phần thi
              </label>
              <select
                id="qb-new-task"
                className="select"
                value={newTask}
                onChange={(e) =>
                  setNewTask(
                    e.target.value as
                      | 'task2'
                      | 'task1'
                      | 'part1'
                      | 'part2'
                      | 'part3',
                  )
                }
              >
                {newSkill === 'writing' ? (
                  <>
                    <option value="task2">Task 2</option>
                    <option value="task1">Task 1</option>
                  </>
                ) : (
                  <>
                    <option value="part1">Part 1</option>
                    <option value="part2">Part 2</option>
                    <option value="part3">Part 3</option>
                  </>
                )}
              </select>
            </div>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="qb-new-title">
              Tiêu đề gợi nhớ
            </label>
            <input
              id="qb-new-title"
              className="input"
              type="text"
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="Ví dụ: Đề bài luận Môi trường đô thị"
              data-testid="qbank-create-title-input"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="qb-new-prompt">
              Nội dung đề bài tiếng Anh
            </label>
            <textarea
              id="qb-new-prompt"
              className="textarea"
              rows={4}
              value={newPrompt}
              onChange={(e) => setNewPrompt(e.target.value)}
              required
              data-testid="qbank-create-prompt-input"
            />
          </div>

          <button
            type="submit"
            className="btn btn-primary"
            data-testid="qbank-create-submit-button"
          >
            Lưu đề vào Kho đề cá nhân
          </button>
        </form>
      </AtelierDialog>

      {/* Edit Custom Question Modal */}
      <AtelierDialog
        open={editItem !== null}
        title="Chỉnh sửa đề tự tạo (Tăng phiên bản, giữ nguyên bài chấm cũ)"
        onClose={() => setEditItem(null)}
      >
        <form className="stack-md" onSubmit={(e) => void handleSaveEdit(e)}>
          <div className="field">
            <label className="field-label" htmlFor="qb-edit-title">
              Tiêu đề
            </label>
            <input
              id="qb-edit-title"
              className="input"
              type="text"
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="qb-edit-prompt">
              Nội dung đề bài tiếng Anh
            </label>
            <textarea
              id="qb-edit-prompt"
              className="textarea"
              rows={4}
              value={editPrompt}
              onChange={(e) => setEditPrompt(e.target.value)}
              required
            />
          </div>
          <button type="submit" className="btn btn-primary">
            Lưu phiên bản mới
          </button>
        </form>
      </AtelierDialog>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   2. AI Settings & Personal Azure Speech F0 BYOK Vault (/providers & /settings)
   Reproduces V2.1 08-providers-azure-f0-byok-1440x900.png
   ========================================================================== */

export function ProvidersAndByokView() {
  const { adapter, capabilities, refreshCapabilities, pushToast } =
    useLumiBand();

  const [connections, setConnections] = useState<
    ReadonlyArray<ByokConnectionV2Response>
  >([]);
  const [region, setRegion] = useState('southeastasia');
  const [resourceSlug, setResourceSlug] = useState('lumiband-speech-f0');
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [f0Ack, setF0Ack] = useState(true);
  const [audioConsent, setAudioConsent] = useState(true);
  const [verifyMsg, setVerifyMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadConnections = useCallback(async () => {
    const res = await adapter.listByokConnections();
    if (res.ok) setConnections(res.data.items);
  }, [adapter]);

  useEffect(() => {
    void loadConnections();
    void refreshCapabilities();
  }, [loadConnections, refreshCapabilities]);

  const activeConn =
    connections.find((c) => c.status === 'active') ?? null;

  const handleSaveByok = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setVerifyMsg(null);
    setBusy(true);
    try {
      const endpointUrl = `https://${region.trim().toLowerCase()}.stt.speech.microsoft.com`;
      const res = await adapter.upsertByokConnection({
        idempotencyKey: createStrongUuid(),
        payload: {
          region: region.trim(),
          resource_slug: resourceSlug.trim(),
          endpoint_url: endpointUrl,
          api_key: apiKeyInput,
          tier: 'F0',
          enable_paid_prosody: false,
          f0_portal_verified_ack: f0Ack,
          consent_cloud_audio: audioConsent,
        },
      });
      // §12.2: Always wipe raw key input immediately after submission!
      setApiKeyInput('');
      if (!res.ok) {
        setErrorMsg(`${res.error.userTitleVi}: ${res.error.userMessageVi}`);
        return;
      }
      pushToast('Đã lưu khóa kết nối Azure Speech F0 ở chế độ che kín (****).', 'success');
      await loadConnections();
      await refreshCapabilities();
    } finally {
      setBusy(false);
    }
  };

  const handleDryRunVerify = async (connId: string) => {
    setErrorMsg(null);
    setBusy(true);
    try {
      const res = await adapter.verifyByokConnection({
        connectionId: connId,
        idempotencyKey: createStrongUuid(),
        payload: {
          consent_cloud_audio: true,
          dry_run: true,
          f0_portal_verified_ack: true,
        },
      });
      if (!res.ok) {
        setErrorMsg(res.error.userMessageVi);
        return;
      }
      setVerifyMsg(
        `Đã kiểm tra cấu hình cục bộ (Dry-run, không gọi mạng trả phí): Trạng thái sẵn sàng khi được cấp quyền trên lượt nộp.`,
      );
      await loadConnections();
      await refreshCapabilities();
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnect = async (connId: string) => {
    setBusy(true);
    try {
      const res = await adapter.disconnectByokConnection({
        connectionId: connId,
        idempotencyKey: createStrongUuid(),
      });
      if (!res.ok) {
        setErrorMsg(res.error.userMessageVi);
        return;
      }
      setVerifyMsg(null);
      pushToast(
        'Đã ngắt kết nối Azure Speech F0 (các báo cáo kết quả lịch sử vẫn giữ nguyên nguồn gốc cũ).',
        'warning',
      );
      await loadConnections();
      await refreshCapabilities();
    } finally {
      setBusy(false);
    }
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="stack-xs">
          <span className="badge badge-brand" style={{ width: 'fit-content' }}>
            Ngân sách trả phí = 0 USD · Tự động chặn gói trả phí
          </span>
          <h1>Cài Đặt Trợ Lý Chấm Điểm &amp; Kết Nối Phát Âm Azure Speech F0</h1>
          <p style={{ color: 'var(--ink-secondary)', maxWidth: 820 }}>
            Các trợ lý chấm bài viết và gỡ băng giọng nói do máy chủ điều phối ở
            gói miễn phí (bạn không cần dán khóa ngôn ngữ cá nhân vào trình
            duyệt). Riêng tiêu chí Phát âm (P) hỗ trợ gắn tài nguyên Azure
            Speech gói miễn phí F0 của riêng bạn.
          </p>
        </div>

        {errorMsg ? (
          <div className="banner banner-danger" role="alert">
            <div>{errorMsg}</div>
          </div>
        ) : null}

        {verifyMsg ? (
          <div className="banner banner-success" role="status">
            <div>{verifyMsg}</div>
          </div>
        ) : null}

        <div className="grid-2" style={{ alignItems: 'start' }}>
          {/* Left: Basic Learner-Facing Readiness Overview */}
          <section className="card stack-md">
            <h2>1. Trạng thái sẵn sàng theo kỹ năng</h2>
            <div className="stack-sm">
              {(capabilities?.features ?? []).map((feat) => {
                const labelMap: Record<string, string> = {
                  'writing.task2.scoring': 'Chấm bài luận Writing Task 2',
                  'writing.task1.scoring':
                    'Chấm Academic Task 1 & Thư General Training',
                  'writing.task1.private_visual_verification':
                    'Bộ đối chiếu ảnh biểu đồ cột đơn / đường đơn / bảng số',
                  'writing.full_composite': 'Tính điểm gộp Writing tỷ trọng 1:2',
                  'speaking.practice.scoring':
                    'Chấm phản xạ Speaking (Parts 1-3 & Luyện một câu)',
                  'platform.mock_calibrated':
                    'Chế độ Thi thử hiệu chuẩn giám khảo (Mock)',
                };
                return (
                  <div key={feat.id} className="card card-paper stack-xs">
                    <div className="flex-between">
                      <strong>{labelMap[feat.id] ?? feat.id}</strong>
                      <span
                        className={`badge ${feat.status === 'ready' ? 'badge-success' : feat.status === 'experimental' ? 'badge-brand' : 'badge-warning'}`}
                      >
                        {feat.status === 'ready'
                          ? 'Sẵn sàng'
                          : feat.status === 'experimental'
                            ? 'Thử nghiệm'
                            : 'Đang tạm đóng'}
                      </span>
                    </div>
                    <p className="field-hint">
                      {feat.modes.length > 0
                        ? `Chế độ mở: ${feat.modes.map((m) => (m === 'daily' ? 'Luyện hằng ngày' : m === 'advanced' ? 'Phân tích sâu' : 'Thi thử')).join(', ')}`
                        : 'Chờ hoàn tất đối chuẩn giám khảo trên máy chủ'}
                    </p>
                  </div>
                );
              })}
            </div>

            {capabilities ? (
              <div
                className="card card-paper stack-xs"
                style={{ fontSize: '0.84rem' }}
              >
                <strong>Giới hạn dung lượng tệp trên máy chủ:</strong>
                <div className="mono">
                  Văn bản bài nộp: 64 KiB · Ảnh biểu đồ Task 1: 5 MiB · Tệp thu
                  âm Speaking: 25 MiB
                </div>
              </div>
            ) : null}
          </section>

          {/* Right: Advanced Personal Azure Speech F0 BYOK Setup */}
          <section className="card stack-md">
            <div className="flex-between">
              <h2>2. Kết nối Azure Speech F0 (Chấm Phát âm P)</h2>
              <span className="badge badge-speaking">Chỉ ghi một chiều</span>
            </div>
            <p style={{ fontSize: '0.88rem', color: 'var(--ink-secondary)' }}>
              Khóa kết nối được mã hóa trên máy chủ và luôn hiển thị dưới dạng{' '}
              <code>****</code>, tuyệt đối không lưu trong bộ nhớ trình duyệt và
              không đảm bảo hạn mức cố định nếu phía nhà cung cấp thay đổi.
            </p>

            {activeConn ? (
              <div
                className="card card-warm stack-sm"
                data-testid="active-byok-card"
              >
                <div className="flex-between">
                  <strong>{activeConn.stable_resource_key}</strong>
                  <span
                    className={`badge ${activeConn.f0_tier_verified ? 'badge-success' : 'badge-warning'}`}
                  >
                    {activeConn.f0_tier_verified
                      ? 'Sẵn sàng khi cấp quyền trên lượt nộp'
                      : 'Cần xác nhận gói miễn phí F0'}
                  </span>
                </div>

                <div
                  className="mono"
                  style={{ fontSize: '0.84rem', color: 'var(--ink-secondary)' }}
                >
                  Khóa đã che: {activeConn.masked_key} · Gói: {activeConn.tier}{' '}
                  · Phiên bản khóa: v{activeConn.key_version}
                </div>

                <div
                  className="card card-paper stack-xs"
                  style={{ padding: '10px 12px', fontSize: '0.82rem' }}
                >
                  <strong>Bộ đếm thời lượng âm thanh ghi nhận tại máy chủ:</strong>
                  <div className="mono">
                    Đã quan sát: {activeConn.quota.observed_seconds} giây · Đang
                    giữ chỗ: {activeConn.quota.reserved_seconds} giây · Phía
                    Azure báo về:{' '}
                    {typeof activeConn.quota.provider_reported_seconds ===
                    'number'
                      ? `${activeConn.quota.provider_reported_seconds} giây`
                      : 'Chưa xác định (Không tự suy diễn)'}
                  </div>
                </div>

                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={busy}
                    onClick={() =>
                      void handleDryRunVerify(activeConn.connection_id)
                    }
                    data-testid="byok-dry-run-verify-button"
                  >
                    Kiểm tra cấu hình F0 (Dry-run)
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={busy}
                    onClick={() =>
                      void handleDisconnect(activeConn.connection_id)
                    }
                    data-testid="byok-disconnect-button"
                  >
                    Ngắt kết nối khóa
                  </button>
                </div>
              </div>
            ) : (
              <form
                className="stack-sm"
                onSubmit={(e) => void handleSaveByok(e)}
                noValidate
              >
                <div className="grid-2">
                  <div className="field">
                    <label className="field-label" htmlFor="byok-region">
                      Vùng máy chủ Azure (Region)
                    </label>
                    <input
                      id="byok-region"
                      className="input mono"
                      type="text"
                      value={region}
                      onChange={(e) => setRegion(e.target.value)}
                      required
                      data-testid="byok-region-input"
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="byok-slug">
                      Tên tài nguyên (Resource Slug)
                    </label>
                    <input
                      id="byok-slug"
                      className="input mono"
                      type="text"
                      value={resourceSlug}
                      onChange={(e) => setResourceSlug(e.target.value)}
                      required
                      data-testid="byok-slug-input"
                    />
                  </div>
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="byok-key">
                    Khóa kết nối Azure Speech F0 (Không dán khóa thật khi đang
                    kiểm thử mẫu)
                  </label>
                  <input
                    id="byok-key"
                    className="input mono"
                    type="password"
                    value={apiKeyInput}
                    onChange={(e) => setApiKeyInput(e.target.value)}
                    autoComplete="off"
                    placeholder="Nhập khóa kết nối một chiều..."
                    required
                    data-testid="byok-key-input"
                  />
                </div>

                <label className="consent-check">
                  <input
                    type="checkbox"
                    checked={f0Ack}
                    onChange={(e) => setF0Ack(e.target.checked)}
                  />
                  <span>
                    Tôi đã kiểm tra tài nguyên này thuộc gói miễn phí{' '}
                    <strong>Free F0</strong> trên Azure Portal (không dùng gói
                    S0 trả phí).
                  </span>
                </label>

                <label className="consent-check">
                  <input
                    type="checkbox"
                    checked={audioConsent}
                    onChange={(e) => setAudioConsent(e.target.checked)}
                  />
                  <span>
                    Tôi đồng ý cho phép gửi âm thanh lượt nộp được chọn tới tài
                    nguyên Azure Speech này.
                  </span>
                </label>

                <button
                  type="submit"
                  className="btn btn-speaking"
                  disabled={busy}
                  data-testid="byok-save-button"
                >
                  Lưu khóa vào kho bảo mật &amp; Bật chấm Phát âm
                </button>
              </form>
            )}
          </section>
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   3. Privacy Self-Service Center (/privacy-center)
   ========================================================================== */

export function PrivacyCenterView() {
  const {
    adapter,
    user,
    preferences,
    ownerNamespace,
    legacyActorId,
    workspaceStore,
    audioRepo,
    updateUserPreferences,
    pushToast,
  } = useLumiBand();

  const [exportReceipt, setExportReceipt] =
    useState<CustomPracticePrivacyExportV2Response | null>(null);
  const [deletePassword, setDeletePassword] = useState('');
  const [deletePhrase, setDeletePhrase] = useState('');
  const [deleteMsg, setDeleteMsg] = useState<string | null>(null);

  const handleToggleDefaultPref = async (
    field:
      | 'default_cloud_text_consent'
      | 'default_cloud_image_consent'
      | 'default_cloud_audio_consent',
    checked: boolean,
  ) => {
    const res = await updateUserPreferences({ [field]: checked });
    if (res.ok) {
      pushToast('Đã cập nhật tùy chọn quyền xử lý mặc định.', 'success');
    }
  };

  const handleExportMetadata = async () => {
    const res = await adapter.exportPrivacyData({
      idempotencyKey: createStrongUuid(),
    });
    if (!res.ok) {
      pushToast(res.error.userMessageVi, 'danger');
      return;
    }
    setExportReceipt(res.data);
    if (typeof window !== 'undefined') {
      const blob = new Blob([JSON.stringify(res.data, null, 2)], {
        type: 'application/json;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `lumiband-privacy-export-${res.data.export_receipt_id.slice(0, 8)}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 500);
    }
    pushToast('Đã tải hồ sơ JSON siêu dữ liệu cá nhân.', 'success');
  };

  const handlePurgeLocalDrafts = async () => {
    const count = workspaceStore.purgeOwnerLocalData(
      ownerNamespace,
      legacyActorId,
    );
    await audioRepo.deleteOwnerNamespace(ownerNamespace);
    pushToast(
      `Đã xóa ${count} mục bản nháp cục bộ của riêng tài khoản này trên trình duyệt.`,
      'success',
    );
  };

  const handleAccountDelete = async (e: React.FormEvent) => {
    e.preventDefault();
    setDeleteMsg(null);
    if (deletePhrase !== 'DELETE MY ACCOUNT') {
      setDeleteMsg('Vui lòng gõ chính xác cụm từ in hoa: DELETE MY ACCOUNT');
      return;
    }
    const res = await adapter.deleteAccountPrivacy({
      idempotencyKey: createStrongUuid(),
      payload: {
        current_password: deletePassword,
        confirm_phrase: 'DELETE MY ACCOUNT',
      },
    });
    setDeletePassword('');
    if (!res.ok) {
      setDeleteMsg(res.error.userMessageVi);
      return;
    }
    workspaceStore.purgeOwnerLocalData(ownerNamespace, legacyActorId);
    await audioRepo.deleteOwnerNamespace(ownerNamespace);
    window.location.assign('/login');
  };

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="stack-xs">
          <h1>Trung Tâm Quyền Riêng Tư &amp; Kiểm Soát Dữ Liệu</h1>
          <p style={{ color: 'var(--ink-secondary)' }}>
            Quản lý tùy chọn quyền gửi dữ liệu mặc định, dọn dẹp bản nháp lưu
            trên trình duyệt của riêng bạn, xuất siêu dữ liệu hoặc xóa tài
            khoản.
          </p>
        </div>

        <div className="grid-2">
          <section className="card stack-md">
            <h3>1. Quyền xử lý dữ liệu điền sẵn mặc định</h3>
            <p className="field-hint">
              Thay đổi mặc định tại đây chỉ áp dụng cho các lượt mở bài mới,
              không thay đổi biên nhận chấp thuận trên các bài bạn đã nộp trước
              đó.
            </p>

            <div className="consent-box">
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={preferences.default_cloud_text_consent}
                  onChange={(e) =>
                    void handleToggleDefaultPref(
                      'default_cloud_text_consent',
                      e.target.checked,
                    )
                  }
                />
                <span>Mặc định cho phép xử lý văn bản bài làm</span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={preferences.default_cloud_image_consent}
                  onChange={(e) =>
                    void handleToggleDefaultPref(
                      'default_cloud_image_consent',
                      e.target.checked,
                    )
                  }
                />
                <span>Mặc định cho phép gửi ảnh biểu đồ tải lên</span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={preferences.default_cloud_audio_consent}
                  onChange={(e) =>
                    void handleToggleDefaultPref(
                      'default_cloud_audio_consent',
                      e.target.checked,
                    )
                  }
                />
                <span>Mặc định cho phép xử lý tệp thu âm bài nói</span>
              </label>
            </div>

            <div
              className="flex-between"
              style={{
                paddingTop: 10,
                borderTop: '1px solid var(--border-subtle)',
              }}
            >
              <span className="field-hint">
                Chỉ xóa nháp trình duyệt của{' '}
                <strong>{user?.display_name ?? 'bạn'}</strong> (không ảnh hưởng
                tài khoản khác):
              </span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void handlePurgeLocalDrafts()}
                data-testid="purge-scoped-local-drafts-button"
              >
                Xóa nháp trên thiết bị này
              </button>
            </div>
          </section>

          <section className="card stack-md">
            <h3>2. Xuất hồ sơ siêu dữ liệu cá nhân (JSON)</h3>
            <p
              style={{
                fontSize: '0.88rem',
                color: 'var(--ink-secondary)',
              }}
            >
              Tệp xuất bao gồm thông tin tài khoản, tùy chọn, toàn bộ văn bản
              bài nộp, báo cáo kết quả, đề tự tạo và trạng thái kết nối đã che
              khóa (không đóng gói kho tệp âm thanh/hình ảnh nhị phân gốc).
            </p>

            <div>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void handleExportMetadata()}
                data-testid="privacy-export-json-button"
              >
                <LumiIcon name="download" size="sm" />
                <span>Tải hồ sơ siêu dữ liệu (.json)</span>
              </button>
            </div>

            {exportReceipt ? (
              <div
                className="banner banner-success"
                role="status"
                data-testid="privacy-export-receipt-banner"
              >
                <div>
                  ✓ Đã xuất hồ sơ gồm {exportReceipt.submissions_count} bài nộp
                  và {exportReceipt.assessments_count} báo cáo kết quả.
                </div>
              </div>
            ) : null}
          </section>
        </div>

        <section
          className="card stack-md"
          style={{ borderColor: 'var(--status-danger-border)' }}
        >
          <h3>3. Xóa tài khoản &amp; Thu hồi dữ liệu cá nhân</h3>
          <p style={{ fontSize: '0.88rem', color: 'var(--ink-secondary)' }}>
            Để thực hiện xóa tài khoản vĩnh viễn, vui lòng xác nhận mật khẩu
            hiện tại và nhập chính xác cụm từ <code>DELETE MY ACCOUNT</code>.
            Phiên đăng nhập sẽ kết thúc ngay khi hoàn tất.
          </p>

          {deleteMsg ? (
            <div className="banner banner-danger" role="alert">
              <div>{deleteMsg}</div>
            </div>
          ) : null}

          <form
            className="grid-3"
            style={{ alignItems: 'end' }}
            onSubmit={(e) => void handleAccountDelete(e)}
            noValidate
          >
            <div className="field">
              <label className="field-label" htmlFor="del-acc-pw">
                Mật khẩu hiện tại
              </label>
              <input
                id="del-acc-pw"
                className="input"
                type="password"
                value={deletePassword}
                onChange={(e) => setDeletePassword(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="del-acc-phrase">
                Gõ cụm xác nhận bắt buộc
              </label>
              <input
                id="del-acc-phrase"
                className="input mono"
                type="text"
                value={deletePhrase}
                onChange={(e) => setDeletePhrase(e.target.value)}
                placeholder="DELETE MY ACCOUNT"
                required
              />
            </div>
            <button type="submit" className="btn btn-danger">
              Xóa tài khoản &amp; Đăng xuất
            </button>
          </form>
        </section>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   4. Account & Accessibility (/account)
   ========================================================================== */

export function AccountAndA11yView() {
  const {
    user,
    theme,
    setTheme,
    reduceMotion,
    setReduceMotion,
    targetBand,
    setTargetBand,
    pushToast,
  } = useLumiBand();

  const [bandChoice, setBandChoice] = useState(targetBand.toFixed(1));

  return (
    <WorkbenchShell studio="shared">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <span className="badge badge-neutral" style={{ width: 'fit-content' }}>
              Hồ sơ máy chủ chỉ đọc · Tùy chọn trợ năng lưu trên thiết bị này
            </span>
            <h1>Hồ Sơ Học Viên &amp; Trợ Năng</h1>
          </div>
          <GuardedLink
            href="/privacy-center"
            className="btn btn-secondary btn-sm"
          >
            <span>Trung tâm Quyền riêng tư</span>
            <LumiIcon name="arrowRight" size="sm" />
          </GuardedLink>
        </div>

        <div className="grid-2">
          <section className="card stack-md">
            <h3>Thông tin tài khoản &amp; Mục tiêu Band</h3>
            <div className="field">
              <label className="field-label" htmlFor="acc-email-ro">
                Email học viên (Cấp phát từ hệ thống - Chỉ đọc)
              </label>
              <input
                id="acc-email-ro"
                className="input"
                type="email"
                value={user?.email ?? ''}
                readOnly
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="acc-name-ro">
                Tên hiển thị (Chỉ đọc)
              </label>
              <input
                id="acc-name-ro"
                className="input"
                type="text"
                value={user?.display_name ?? ''}
                readOnly
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="acc-target-band">
                Band mục tiêu cá nhân (Lưu trên thiết bị này)
              </label>
              <select
                id="acc-target-band"
                className="select"
                value={bandChoice}
                onChange={(e) => setBandChoice(e.target.value)}
              >
                {['6.0', '6.5', '7.0', '7.5', '8.0'].map((b) => (
                  <option key={b} value={b}>
                    Band {b}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              className="btn btn-primary"
              style={{ width: 'fit-content' }}
              onClick={() => {
                setTargetBand(Number(bandChoice) || 7.0);
                pushToast('Đã cập nhật mục tiêu Band trên thiết bị này.', 'success');
              }}
            >
              Lưu mục tiêu học tập
            </button>
          </section>

          <section className="card stack-md">
            <h3>Trợ năng &amp; Trải nghiệm đọc tập trung (WCAG 2.2 AA)</h3>

            <div
              className="choice-tile"
              style={{
                flexDirection: 'row',
                alignItems: 'center',
                justifyContent: 'space-between',
              }}
            >
              <div className="stack-xs">
                <strong>Giảm chuyển động (Reduced Motion)</strong>
                <span className="field-hint">
                  Tắt toàn bộ hiệu ứng chuyển cảnh và chuyển động nhẹ của Mimi.
                </span>
              </div>
              <button
                type="button"
                className={`btn btn-sm ${reduceMotion ? 'btn-primary' : 'btn-secondary'}`}
                aria-pressed={reduceMotion}
                onClick={() => setReduceMotion(!reduceMotion)}
                data-testid="toggle-reduced-motion-button"
              >
                {reduceMotion ? 'Đang bật' : 'Đang tắt'}
              </button>
            </div>

            <div
              className="choice-tile"
              style={{
                flexDirection: 'row',
                alignItems: 'center',
                justifyContent: 'space-between',
              }}
            >
              <div className="stack-xs">
                <strong>Giao diện Sáng / Tối</strong>
                <span className="field-hint">
                  Giấy ấm Atelier ban ngày hoặc Tím đêm Midnight dịu mắt.
                </span>
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                data-testid="account-toggle-theme-button"
              >
                {theme === 'dark' ? 'Đang dùng: Tối' : 'Đang dùng: Sáng'}
              </button>
            </div>

            <div
              className="card card-paper stack-xs"
              style={{ fontSize: '0.86rem' }}
            >
              <strong>Phím tắt bàn phím hỗ trợ sẵn:</strong>
              <div>
                • <code>Tab</code> / <code>Shift + Tab</code>: Di chuyển tuần tự
                với vòng Focus rõ nét.
              </div>
              <div>
                • <code>Escape</code>: Đóng hộp thoại hoặc thoát Chế độ tập
                trung.
              </div>
              <div>
                • <code>←</code> / <code>→</code> trên thanh phân cách Bàn viết:
                Chỉnh tỷ lệ hai khung bằng bàn phím.
              </div>
            </div>
          </section>
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   5. Server-Probed Admin Gate (/admin - Never in learner nav, no mock privilege in live!)
   ========================================================================== */

export function AdminProvidersGateView() {
  const { adapter, authState } = useLumiBand();
  const [status, setStatus] = useState<'probing' | 'denied' | 'authorized'>(
    'probing',
  );
  const [data, setData] = useState<AdminProvidersV2Response | null>(null);
  const [denyReason, setDenyReason] = useState<string>(
    'Tài khoản hiện tại không có quyền quản trị hệ thống.',
  );

  useEffect(() => {
    if (authState === 'checking') return;
    if (authState === 'anonymous') {
      setStatus('denied');
      setDenyReason('Vui lòng đăng nhập bằng tài khoản quản trị viên được máy chủ xác thực.');
      return;
    }

    let cancelled = false;
    async function probeServerAuthority() {
      setStatus('probing');
      const res = await adapter.getAdminProviders();
      if (cancelled) return;
      if (!res.ok) {
        setStatus('denied');
        setDenyReason(res.error.userMessageVi);
        return;
      }
      setData(res.data);
      setStatus('authorized');
    }
    void probeServerAuthority();
    return () => {
      cancelled = true;
    };
  }, [adapter, authState]);

  return (
    <PublicShell>
      <main id="main-content" className="page-main" tabIndex={-1}>
        <div className="container">
          {status === 'probing' ? (
            <div className="card">Đang xác minh quyền quản trị từ máy chủ...</div>
          ) : status === 'denied' ? (
            <div
              className="card stack-md"
              style={{ maxWidth: 620, margin: '32px auto' }}
              data-testid="admin-access-denied-card"
            >
              <div className="mimi-companion">
                <MimiMascot pose="error" animated={false} />
                <div className="mimi-companion-body stack-xs">
                  <h1 style={{ fontSize: '1.3rem' }}>
                    Không có quyền truy cập trang Điều phối Quản trị
                  </h1>
                  <p style={{ color: 'var(--ink-secondary)' }}>{denyReason}</p>
                </div>
              </div>
              <div>
                <GuardedLink href="/" className="btn btn-primary">
                  Về trang chủ LumiBand
                </GuardedLink>
              </div>
            </div>
          ) : data ? (
            <div className="stack-lg" data-testid="admin-providers-dashboard">
              <div className="flex-between">
                <div className="stack-xs">
                  <span className="badge badge-brand" style={{ width: 'fit-content' }}>
                    Xác thực quyền Quản trị từ máy chủ
                  </span>
                  <h1>Trạng Thái Hàng Đợi &amp; Cầu Dao Nhà Cung Cấp</h1>
                </div>
                <GuardedLink href="/home" className="btn btn-secondary btn-sm">
                  Về bàn học
                </GuardedLink>
              </div>

              <div className="grid-4">
                <div className="card stack-xs">
                  <span className="field-hint">Đang xếp hàng</span>
                  <strong className="mono" style={{ fontSize: '1.8rem' }}>
                    {data.queue_summary.queued}
                  </strong>
                </div>
                <div className="card stack-xs">
                  <span className="field-hint">Đang xử lý</span>
                  <strong className="mono" style={{ fontSize: '1.8rem' }}>
                    {data.queue_summary.processing}
                  </strong>
                </div>
                <div className="card stack-xs">
                  <span className="field-hint">Tạm hoãn</span>
                  <strong className="mono" style={{ fontSize: '1.8rem' }}>
                    {data.queue_summary.deferred}
                  </strong>
                </div>
                <div className="card stack-xs">
                  <span className="field-hint">Bộ đối chuẩn hiệu chuẩn</span>
                  <strong className="mono" style={{ fontSize: '1.8rem' }}>
                    {data.calibration_registry_count}
                  </strong>
                </div>
              </div>

              <div className="card table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Mã trợ lý</th>
                      <th scope="col">Phương thức</th>
                      <th scope="col">Trạng thái</th>
                      <th scope="col">Cầu dao</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.providers.map((p) => (
                      <tr key={`${p.provider_id}-${p.modality}`}>
                        <td>
                          <strong>{p.provider_id}</strong>
                        </td>
                        <td>{p.modality}</td>
                        <td>{p.status}</td>
                        <td>{p.circuit_breaker_state}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
        </div>
      </main>
    </PublicShell>
  );
}

/* ==========================================================================
   6. Dev-Only Design System Showcase (/design-system - Isolated from Release Builds!)
   ========================================================================== */

export function DesignSystemDevView() {
  const { config } = useLumiBand();
  const poses: ReadonlyArray<MimiPose> = [
    'welcome',
    'speaking',
    'writing',
    'thinking',
    'processing',
    'celebration',
    'encouragement',
    'empty',
    'error',
  ];

  if (!config.isDevOrTest) {
    return (
      <PublicShell>
        <main id="main-content" className="page-main" tabIndex={-1}>
          <div className="container">
            <div
              className="card stack-md"
              style={{ maxWidth: 560, margin: '40px auto' }}
              data-testid="design-system-prod-locked"
            >
              <h1>Trang tài liệu kỹ thuật nội bộ đã tắt trên bản phát hành</h1>
              <p style={{ color: 'var(--ink-secondary)' }}>
                Thư viện kiểm thử thiết kế chỉ mở trong môi trường phát triển để
                giữ gọn gàng cho giao diện người học chính thức.
              </p>
              <div>
                <GuardedLink href="/" className="btn btn-primary">
                  Về trang chủ LumiBand
                </GuardedLink>
              </div>
            </div>
          </div>
        </main>
      </PublicShell>
    );
  }

  return (
    <PublicShell>
      <main id="main-content" className="page-main" tabIndex={-1}>
        <div className="container stack-lg">
          <div className="flex-between">
            <div className="stack-xs">
              <span className="badge badge-brand" style={{ width: 'fit-content' }}>
                Tài liệu thiết kế nội bộ (Chỉ bật ở chế độ Dev/Test)
              </span>
              <h1>LumiBand Editorial Study Atelier &amp; 9 Trạng Thái Mimi</h1>
              <p style={{ color: 'var(--ink-secondary)' }}>
                Bảng màu giấy ấm 0% Xanh lá, tỷ lệ tương phản chuẩn WCAG 2.2 AA
                và 9 tệp SVG gốc của cáo nhỏ Mimi.
              </p>
            </div>
            <GuardedLink href="/" className="btn btn-secondary btn-sm">
              Về Trang chủ
            </GuardedLink>
          </div>

          <div className="grid-4">
            <div className="card stack-xs">
              <div
                style={{
                  height: 42,
                  borderRadius: 10,
                  background: '#4E3EE0',
                }}
              />
              <strong>Iris Indigo (#4E3EE0)</strong>
              <span className="field-hint">Màu nhận diện thương hiệu</span>
            </div>
            <div className="card stack-xs">
              <div
                style={{
                  height: 42,
                  borderRadius: 10,
                  background: '#C43B22',
                }}
              />
              <strong>Terracotta Speaking (#C43B22)</strong>
              <span className="field-hint">Nhận diện Speaking Studio</span>
            </div>
            <div className="card stack-xs">
              <div
                style={{
                  height: 42,
                  borderRadius: 10,
                  background: '#2249C8',
                }}
              />
              <strong>Sapphire Writing (#2249C8)</strong>
              <span className="field-hint">Nhận diện Writing Studio</span>
            </div>
            <div className="card stack-xs">
              <div
                style={{
                  height: 42,
                  borderRadius: 10,
                  background: '#1D4ED8',
                }}
              />
              <strong>Royal Success (#1D4ED8)</strong>
              <span className="field-hint">
                Trạng thái hoàn thành (0% xanh lá)
              </span>
            </div>
          </div>

          <h2>9 Biểu cảm Vector SVG gốc của cáo nhỏ Mimi</h2>
          <div className="grid-3">
            {poses.map((pose) => (
              <div key={pose} className="card flex-between">
                <div className="stack-xs">
                  <strong>mimi-{pose}.svg</strong>
                  <span className="field-hint">Tài nguyên SVG nguyên bản</span>
                </div>
                <MimiMascot pose={pose} animated={false} />
              </div>
            ))}
          </div>
        </div>
      </main>
    </PublicShell>
  );
}
