'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconBookmark,
  IconFileText,
  IconSpeaking,
  IconWritingTask2,
} from '@/components/StudioIcons';
import {
  SYNTHETIC_QUESTION_BANK,
  type SyntheticPromptItem,
  type UiLocale,
} from '@/lib/i18n';
import { buildWritingPracticeHref } from '@/lib/nav-utils';
import { serializeSafeTsv } from '@/lib/tsv-export';

interface VocabEntry {
  id: string;
  term: string;
  collocationEn: string;
  meaningVi: string;
  exampleEn: string;
  sourceTag: string;
}

const STARTER_VOCAB: readonly VocabEntry[] = [
  {
    id: 'voc-1',
    term: 'induced demand',
    collocationEn: 'trigger induced demand on arterial roads',
    meaningVi: 'nhu cầu phát sinh thêm khi mở rộng làn đường giao thông',
    exampleEn:
      'Widening highways can trigger induced demand within a few years.',
    sourceTag: 'Study Note (Local)',
  },
  {
    id: 'voc-2',
    term: 'municipal budget',
    collocationEn: 'allocate municipal budgets equitably',
    meaningVi: 'phân bổ ngân sách đô thị một cách công bằng',
    exampleEn:
      'Planners should allocate municipal budgets equitably across districts.',
    sourceTag: 'Study Note (Local)',
  },
];

function formatSkillTaskBadge(item: SyntheticPromptItem): string {
  switch (item.task) {
    case 'task1':
      return 'Writing · Task 1';
    case 'task2':
      return 'Writing · Task 2';
    case 'part1':
      return 'Speaking · Part 1';
    case 'part2':
      return 'Speaking · Part 2';
    case 'part3':
      return 'Speaking · Part 3';
  }
}

function formatModuleBadge(
  item: SyntheticPromptItem,
  locale: UiLocale,
): string | null {
  if (item.skill !== 'writing') return null;
  if (item.module === 'academic') return 'Academic';
  return locale === 'vi' ? 'General Training' : 'General Training';
}

function stripPromptPrefix(rawPrompt: string): string {
  return rawPrompt.replace(/^\[Synthetic Practice Item\]\s*/i, '');
}

function stripViGuidancePrefix(rawGuidance: string): string {
  return rawGuidance.replace(
    /^Gợi ý cấu trúc \(chỉ hiện ở chế độ Luyện tập\):\s*/i,
    '',
  );
}

function stripEnGuidancePrefix(rawGuidance: string): string {
  return rawGuidance.replace(/^Practice tip \(hidden in Mock mode\):\s*/i, '');
}

function formatProtocolModeLabel(
  mode: 'daily' | 'advanced' | 'mock',
  locale: UiLocale,
): string {
  if (mode === 'daily') {
    return locale === 'vi' ? 'Luyện hằng ngày · Daily' : 'Daily practice';
  }
  if (mode === 'advanced') {
    return locale === 'vi' ? 'Phân tích sâu · Advanced' : 'In-depth review';
  }
  return locale === 'vi' ? 'Thi thử · Mock' : 'Exam Mock';
}

export default function QuestionBankVocabPage() {
  const { locale, session, draftStore, announcePolite, announceAssertive } =
    useLab();
  const baseId = useId();
  const userId = session?.user.user_id ?? 'guest_device_only';

  const [query, setQuery] = useState<string>('');
  const [skillFilter, setSkillFilter] = useState<'all' | 'writing' | 'speaking'>(
    'all',
  );
  const [onlyFavorites, setOnlyFavorites] = useState<boolean>(false);
  const [favoriteIds, setFavoriteIds] = useState<string[]>([]);

  const [vocabList, setVocabList] = useState<VocabEntry[]>([...STARTER_VOCAB]);
  const [newTerm, setNewTerm] = useState<string>('');
  const [newColloc, setNewColloc] = useState<string>('');
  const [newMeaningVi, setNewMeaningVi] = useState<string>('');
  const [newExampleEn, setNewExampleEn] = useState<string>('');
  const [vocabErr, setVocabErr] = useState<string | null>(null);
  const [exportedTsvPreview, setExportedTsvPreview] = useState<string | null>(
    null,
  );
  const vocabTermRef = useRef<HTMLInputElement | null>(null);
  const vocabMeaningRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const savedVocab = draftStore.loadUserVocabItems(userId);
    if (savedVocab.length > 0) {
      setVocabList(savedVocab);
    } else {
      setVocabList([...STARTER_VOCAB]);
    }
    setFavoriteIds([]);
    setExportedTsvPreview(null);
  }, [draftStore, userId]);

  const userHistory = useMemo(
    () => (session ? draftStore.loadUserHistory(session.user.user_id) : []),
    [draftStore, session],
  );

  const filteredPrompts = useMemo(() => {
    const q = query.trim().toLowerCase();
    return SYNTHETIC_QUESTION_BANK.filter((item) => {
      if (skillFilter !== 'all' && item.skill !== skillFilter) return false;
      if (onlyFavorites && !favoriteIds.includes(item.id)) return false;
      if (!q) return true;
      return (
        item.titleVi.toLowerCase().includes(q) ||
        item.titleEn.toLowerCase().includes(q) ||
        item.promptEn.toLowerCase().includes(q) ||
        item.topicTag.toLowerCase().includes(q)
      );
    });
  }, [favoriteIds, onlyFavorites, query, skillFilter]);

  const toggleFavorite = (id: string) => {
    setFavoriteIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  };

  const resetPromptFilters = () => {
    setQuery('');
    setSkillFilter('all');
    setOnlyFavorites(false);
  };

  const handleAddVocab = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTerm.trim() || !newMeaningVi.trim()) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng nhập từ vựng tiếng Anh và giải nghĩa tiếng Việt.'
          : 'Please enter both the English term and Vietnamese explanation.';
      setVocabErr(msg);
      if (!newTerm.trim()) {
        vocabTermRef.current?.focus();
      } else {
        vocabMeaningRef.current?.focus();
      }
      announceAssertive(msg);
      return;
    }
    setVocabErr(null);

    const entry: VocabEntry = {
      id: `voc-${Date.now()}`,
      term: newTerm.trim(),
      collocationEn: newColloc.trim() || newTerm.trim(),
      meaningVi: newMeaningVi.trim(),
      exampleEn: newExampleEn.trim(),
      sourceTag: 'Personal Notebook',
    };
    const next = [entry, ...vocabList];
    setVocabList(next);
    draftStore.saveUserVocabItems(userId, next);
    setNewTerm('');
    setNewColloc('');
    setNewMeaningVi('');
    setNewExampleEn('');
    announcePolite(
      locale === 'vi'
        ? 'Đã lưu mục từ vựng vào sổ cá nhân trên thiết bị này.'
        : 'Saved vocabulary entry to your personal notebook on this device.',
    );
  };

  const handleDeleteVocab = (id: string) => {
    const next = vocabList.filter((v) => v.id !== id);
    setVocabList(next);
    draftStore.saveUserVocabItems(userId, next);
  };

  const handleExportSafeTsv = () => {
    const tsv = serializeSafeTsv(
      ['Term_EN', 'Collocation_EN', 'Meaning_VI', 'Example_EN', 'Source'],
      vocabList.map((v) => [
        v.term,
        v.collocationEn,
        v.meaningVi,
        v.exampleEn,
        v.sourceTag,
      ]),
    );
    setExportedTsvPreview(tsv);

    if (typeof window !== 'undefined' && typeof Blob !== 'undefined') {
      const blob = new Blob([tsv], {
        type: 'text/tab-separated-values;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'ielts-ai-lab-vocabulary-safe.tsv';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }

    announcePolite(
      locale === 'vi'
        ? 'Đã tải xuống tệp bảng từ vựng .tsv sẵn sàng cho Excel, Google Sheets hoặc Anki.'
        : 'Downloaded spreadsheet-ready .tsv vocabulary file for Excel, Google Sheets, or Anki.',
    );
  };

  return (
    <div
      className="stack-lg"
      style={{ width: '100%', maxWidth: '72rem', minInlineSize: 0 }}
      data-testid="question-bank-page"
    >
      <header className="stack-xs">
        <h1>
          {locale === 'vi'
            ? 'Ngân hàng đề & Sổ từ vựng cá nhân'
            : 'Practice Prompt Bank & Personal Vocabulary'}
        </h1>
        <p className="field-hint" style={{ fontSize: 'var(--text-body)' }}>
          {locale === 'vi'
            ? 'Khám phá bộ đề Speaking & Writing biên soạn độc lập và lưu lại các cụm collocation đắt giá trên thiết bị của bạn.'
            : 'Explore original Speaking and Writing practice prompts and curate natural collocations privately on this device.'}
        </p>
      </header>

      {/* Prompt Discovery Toolbar & Card Grid */}
      <section className="stack-md" aria-labelledby={`${baseId}-bank-h`}>
        <div className="sheet-card stack-md">
          <div className="row-between">
            <div className="stack-xs">
              <h2 id={`${baseId}-bank-h`}>
                {locale === 'vi' ? 'Bộ đề luyện tập' : 'Practice Prompts'}
              </h2>
              <small>
                {locale === 'vi'
                  ? 'Chọn đề bài để mở trực tiếp bàn viết hoặc phòng luyện nói tương ứng.'
                  : 'Select any prompt to launch its dedicated Writing desk or Speaking studio.'}
              </small>
            </div>
            <span className="status-badge status-badge--spruce tabular-nums">
              {locale === 'vi'
                ? `${filteredPrompts.length} / ${SYNTHETIC_QUESTION_BANK.length} đề`
                : `${filteredPrompts.length} of ${SYNTHETIC_QUESTION_BANK.length} prompts`}
            </span>
          </div>

          <search>
            <form
              onSubmit={(e) => e.preventDefault()}
              className="stack-md"
              aria-labelledby={`${baseId}-bank-h`}
            >
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns:
                    'repeat(auto-fit, minmax(min(100%, 16rem), 1fr))',
                  gap: 'var(--space-3)',
                  alignItems: 'end',
                }}
              >
                <div className="field-group">
                  <label htmlFor={`${baseId}-bank-q`} className="field-label">
                    {locale === 'vi'
                      ? 'Tìm theo chủ đề hoặc nội dung đề'
                      : 'Search by topic or prompt keywords'}
                  </label>
                  <input
                    id={`${baseId}-bank-q`}
                    type="search"
                    autoCorrect="off"
                    placeholder={
                      locale === 'vi'
                        ? 'Ví dụ: giao thông, library, Part 2...'
                        : 'e.g., transit, remote work, Part 2...'
                    }
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    aria-invalid="false"
                    aria-describedby={`${baseId}-q-micro`}
                    data-testid="bank-search-input"
                  />
                  <span id={`${baseId}-q-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Lọc tức thì danh sách đề luyện tập theo từ khóa.'
                      : 'Filters practice prompts immediately as you type.'}
                  </span>
                </div>

                <div className="row-wrap" style={{ alignItems: 'center' }}>
                  <fieldset aria-describedby={`${baseId}-sf-micro`}>
                    <legend className="sr-only">
                      {locale === 'vi' ? 'Lọc theo kỹ năng' : 'Filter by skill'}
                    </legend>
                    <div className="segmented-track">
                      {(['all', 'writing', 'speaking'] as const).map((sk) => {
                        const labelText =
                          sk === 'all'
                            ? locale === 'vi'
                              ? 'Tất cả'
                              : 'All'
                            : sk === 'writing'
                              ? 'Writing'
                              : 'Speaking';
                        return (
                          <label key={sk} className="segmented-choice">
                            <input
                              type="radio"
                              name="bank_skill_filter"
                              value={sk}
                              checked={skillFilter === sk}
                              onChange={() => setSkillFilter(sk)}
                              aria-describedby={`${baseId}-sf-micro`}
                            />
                            <span>{labelText}</span>
                          </label>
                        );
                      })}
                    </div>
                    <span id={`${baseId}-sf-micro`} className="sr-only">
                      {locale === 'vi'
                        ? 'Giới hạn trong hai kỹ năng Writing và Speaking.'
                        : 'Filters prompts across Writing and Speaking.'}
                    </span>
                  </fieldset>

                  <label
                    className="choice-item"
                    htmlFor={`${baseId}-fav-only`}
                    style={{ minHeight: '2.5rem', paddingBlock: '0.375rem' }}
                  >
                    <input
                      id={`${baseId}-fav-only`}
                      type="checkbox"
                      checked={onlyFavorites}
                      onChange={(e) => setOnlyFavorites(e.target.checked)}
                      aria-describedby={`${baseId}-fav-micro`}
                      data-testid="bank-favorites-only-checkbox"
                    />
                    <IconBookmark size={16} />
                    <span>
                      {locale === 'vi' ? 'Đã đánh dấu' : 'Saved only'}
                    </span>
                  </label>
                  <span id={`${baseId}-fav-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Chỉ hiển thị các đề bạn đã đánh dấu trong phiên xem hiện tại.'
                      : 'Shows prompts bookmarked in your current browsing view.'}
                  </span>
                </div>
              </div>
            </form>
          </search>
        </div>

        {filteredPrompts.length === 0 ? (
          <div className="empty-state-sheet stack-sm">
            <h3>
              {locale === 'vi'
                ? 'Không tìm thấy đề luyện tập phù hợp'
                : 'No matching practice prompts'}
            </h3>
            <p className="field-hint">
              {onlyFavorites
                ? locale === 'vi'
                  ? 'Bạn chưa đánh dấu đề nào trong bộ lọc hiện tại. Hãy bỏ lọc Đã đánh dấu hoặc xem lại toàn bộ danh sách.'
                  : 'You have no saved prompts matching this filter yet. Reset the filter to browse all items.'
                : locale === 'vi'
                  ? 'Thử đổi từ khóa tìm kiếm hoặc chuyển bộ lọc kỹ năng về Tất cả.'
                  : 'Try adjusting your search keywords or switching the skill filter back to All.'}
            </p>
            <div>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={resetPromptFilters}
                aria-describedby={`${baseId}-reset-filter-m`}
              >
                {locale === 'vi' ? 'Xem tất cả đề luyện' : 'Show all prompts'}
              </button>
              <span id={`${baseId}-reset-filter-m`} className="sr-only">
                {locale === 'vi'
                  ? 'Đặt lại từ khóa và bộ lọc kỹ năng.'
                  : 'Clears search text and resets skill filters.'}
              </span>
            </div>
          </div>
        ) : (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns:
                'repeat(auto-fit, minmax(min(100%, 26rem), 1fr))',
              gap: 'var(--space-4)',
            }}
          >
            {filteredPrompts.map((item) => {
              const isFav = favoriteIds.includes(item.id);
              const favMicroId = `${baseId}-fav-btn-${item.id}`;
              const openMicroId = `${baseId}-open-btn-${item.id}`;
              const moduleLabel = formatModuleBadge(item, locale);
              const destHref =
                item.skill === 'speaking'
                  ? `/speaking?part=${encodeURIComponent(item.task)}&prompt=${encodeURIComponent(item.id)}`
                  : buildWritingPracticeHref({
                      task: item.task,
                      module: item.module,
                      promptId: item.id,
                      mode: 'daily',
                    });

              return (
                <article
                  key={item.id}
                  className="sheet-card"
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 'var(--space-3)',
                  }}
                  data-testid={`bank-item-${item.id}`}
                >
                  <div className="row-between" style={{ gap: 'var(--space-2)' }}>
                    <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                      <span className="status-badge status-badge--spruce">
                        {item.skill === 'writing' ? (
                          <IconWritingTask2 size={14} />
                        ) : (
                          <IconSpeaking size={14} />
                        )}
                        <span>{formatSkillTaskBadge(item)}</span>
                      </span>
                      {moduleLabel && (
                        <span className="status-badge status-badge--neutral">
                          {moduleLabel}
                        </span>
                      )}
                    </div>
                    <span className="status-badge status-badge--info">
                      {item.topicTag}
                    </span>
                  </div>

                  <h3>{locale === 'vi' ? item.titleVi : item.titleEn}</h3>

                  <blockquote
                    className="folio-quote"
                    lang="en"
                    style={{ fontSize: 'var(--text-body)' }}
                  >
                    {stripPromptPrefix(item.promptEn)}
                  </blockquote>

                  {locale === 'vi' ? (
                    <p
                      className="field-hint"
                      style={{ color: 'var(--fg-secondary)' }}
                    >
                      <strong>Gợi ý luyện tập:</strong>{' '}
                      {stripViGuidancePrefix(item.guidanceVi)}
                    </p>
                  ) : (
                    <p
                      className="field-hint"
                      lang="en"
                      style={{ color: 'var(--fg-secondary)' }}
                    >
                      <strong>Practice guidance:</strong>{' '}
                      {stripEnGuidancePrefix(item.guidanceEn)}
                    </p>
                  )}

                  <div
                    className="stack-sm"
                    style={{
                      marginBlockStart: 'auto',
                      paddingBlockStart: 'var(--space-3)',
                      borderBlockStart: '1px solid var(--border-hairline)',
                    }}
                  >
                    <small>
                      {locale === 'vi'
                        ? 'Đề luyện tập biên soạn độc lập · CC0'
                        : 'Original practice prompt · CC0'}
                    </small>

                    <div
                      className="row-wrap"
                      style={{
                        justifyContent: 'space-between',
                        gap: 'var(--space-2)',
                      }}
                    >
                      <Link
                        href={destHref}
                        className="btn btn-primary"
                        aria-describedby={openMicroId}
                      >
                        {locale === 'vi'
                          ? 'Mở bàn luyện đề này'
                          : 'Open practice desk'}
                      </Link>
                      <span id={openMicroId} className="sr-only">
                        {locale === 'vi'
                          ? 'Mở không gian luyện tập tương ứng với đề bài đã chọn.'
                          : 'Opens the dedicated study workspace for this prompt.'}
                      </span>

                      <button
                        type="button"
                        className={isFav ? 'btn btn-soft' : 'btn btn-secondary'}
                        aria-pressed={isFav}
                        onClick={() => toggleFavorite(item.id)}
                        aria-describedby={favMicroId}
                        data-testid={`fav-toggle-${item.id}`}
                      >
                        <IconBookmark size={16} />
                        <span>
                          {isFav
                            ? locale === 'vi'
                              ? 'Đã lưu đề'
                              : 'Saved'
                            : locale === 'vi'
                              ? 'Lưu đề'
                              : 'Save prompt'}
                        </span>
                      </button>
                      <span id={favMicroId} className="sr-only">
                        {locale === 'vi'
                          ? 'Đánh dấu đề bài tạm thời trong phiên duyệt hiện tại trên thiết bị.'
                          : 'Bookmarks this prompt locally in the current browsing view.'}
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Personal Vocabulary Notebook & Spreadsheet Export */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-voc-h`}
      >
        <div className="row-between">
          <div className="stack-xs">
            <h2 id={`${baseId}-voc-h`}>
              {locale === 'vi'
                ? 'Sổ từ vựng & Collocation cá nhân'
                : 'Personal Vocabulary & Collocation Notebook'}
            </h2>
            <small>
              {locale === 'vi'
                ? 'Lưu riêng cho tài khoản của bạn trên thiết bị này; sẵn sàng xuất bảng tính sạch cho Excel, Google Sheets hoặc thẻ ôn tập Anki.'
                : 'Saved privately for your account on this device and ready to export cleanly into Excel, Google Sheets, or Anki flashcards.'}
            </small>
          </div>

          <div>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleExportSafeTsv}
              aria-describedby={`${baseId}-v-tsv-m`}
              data-testid="export-safe-tsv-button"
            >
              <IconFileText size={16} />
              <span>
                {locale === 'vi'
                  ? 'Xuất bảng từ vựng (.tsv)'
                  : 'Export vocabulary (.tsv)'}
              </span>
            </button>
            <span id={`${baseId}-v-tsv-m`} className="sr-only">
              {locale === 'vi'
                ? 'Tải tệp bảng tính .tsv an toàn để mở trực tiếp trên Excel, Google Sheets hoặc nhập vào Anki.'
                : 'Downloads a clean, spreadsheet-safe .tsv file ready for Excel, Google Sheets, or Anki.'}
            </span>
          </div>
        </div>

        <form
          onSubmit={handleAddVocab}
          noValidate
          className="parchment-card stack-md"
          style={{ padding: 'var(--space-4)' }}
        >
          <div
            style={{
              display: 'grid',
              gridTemplateColumns:
                'repeat(auto-fit, minmax(min(100%, 24rem), 1fr))',
              gap: 'var(--space-3)',
            }}
          >
            <div className="field-group">
              <label htmlFor={`${baseId}-v-term`} className="field-label">
                {locale === 'vi'
                  ? 'Từ / Cụm từ tiếng Anh *'
                  : 'English term *'}
              </label>
              <input
                ref={vocabTermRef}
                id={`${baseId}-v-term`}
                type="text"
                lang="en"
                required
                placeholder="urban sprawl"
                value={newTerm}
                aria-invalid={vocabErr && !newTerm.trim() ? 'true' : 'false'}
                aria-describedby={
                  vocabErr
                    ? `${baseId}-v-term-m ${baseId}-vocab-err`
                    : `${baseId}-v-term-m`
                }
                onChange={(e) => {
                  const val = e.target.value;
                  setNewTerm(val);
                  if (vocabErr && val.trim() && newMeaningVi.trim()) {
                    setVocabErr(null);
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                    e.preventDefault();
                  }
                }}
                data-testid="vocab-term-input"
              />
              <span id={`${baseId}-v-term-m`} className="field-hint">
                {locale === 'vi'
                  ? 'Từ vựng trọng tâm cho bài viết hoặc nói.'
                  : 'Target lexical phrase for Speaking or Writing.'}
              </span>
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-v-colloc`} className="field-label">
                {locale === 'vi'
                  ? 'Kết hợp từ tự nhiên (Collocation)'
                  : 'Natural collocation (EN)'}
              </label>
              <input
                id={`${baseId}-v-colloc`}
                type="text"
                lang="en"
                placeholder="curb urban sprawl"
                value={newColloc}
                aria-invalid="false"
                aria-describedby={`${baseId}-v-colloc-m`}
                onChange={(e) => setNewColloc(e.target.value)}
                data-testid="vocab-colloc-input"
              />
              <span id={`${baseId}-v-colloc-m`} className="field-hint">
                {locale === 'vi'
                  ? 'Ghi cả cụm động từ + danh từ đi kèm.'
                  : 'Record verb and noun partnerships together.'}
              </span>
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-v-vi`} className="field-label">
                {locale === 'vi'
                  ? 'Giải nghĩa tiếng Việt *'
                  : 'Vietnamese meaning *'}
              </label>
              <input
                ref={vocabMeaningRef}
                id={`${baseId}-v-vi`}
                type="text"
                required
                placeholder={
                  locale === 'vi'
                    ? 'đô thị mở rộng thiếu quy hoạch'
                    : 'unplanned urban expansion'
                }
                value={newMeaningVi}
                aria-invalid={
                  vocabErr && !newMeaningVi.trim() ? 'true' : 'false'
                }
                aria-describedby={
                  vocabErr
                    ? `${baseId}-v-vi-m ${baseId}-vocab-err`
                    : `${baseId}-v-vi-m`
                }
                onChange={(e) => {
                  const val = e.target.value;
                  setNewMeaningVi(val);
                  if (vocabErr && newTerm.trim() && val.trim()) {
                    setVocabErr(null);
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && e.nativeEvent.isComposing) {
                    e.preventDefault();
                  }
                }}
                data-testid="vocab-meaning-input"
              />
              <span id={`${baseId}-v-vi-m`} className="field-hint">
                {locale === 'vi'
                  ? 'Ghi rõ sắc thái nghĩa và ngữ cảnh dùng.'
                  : 'Note meaning and register nuance clearly.'}
              </span>
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-v-ex`} className="field-label">
                {locale === 'vi'
                  ? 'Câu ví dụ áp dụng (EN)'
                  : 'Example sentence (EN)'}
              </label>
              <input
                id={`${baseId}-v-ex`}
                type="text"
                lang="en"
                placeholder="Greenbelts help curb urban sprawl."
                value={newExampleEn}
                aria-invalid="false"
                aria-describedby={`${baseId}-v-ex-m`}
                onChange={(e) => setNewExampleEn(e.target.value)}
                data-testid="vocab-example-input"
              />
              <span id={`${baseId}-v-ex-m`} className="field-hint">
                {locale === 'vi'
                  ? 'Đặt câu hoàn chỉnh để nhớ cách dùng trong bài.'
                  : 'Write a full sentence to anchor exam usage.'}
              </span>
            </div>
          </div>

          {vocabErr && (
            <div
              id={`${baseId}-vocab-err`}
              className="field-error"
              role="alert"
              data-testid="vocab-form-error"
            >
              <IconAlert size={16} />
              <span>{vocabErr}</span>
            </div>
          )}

          <div className="row-between">
            <small>
              {locale === 'vi'
                ? 'Sổ từ vựng được tách riêng theo tài khoản đang đăng nhập và tự dọn sạch khi đăng xuất.'
                : 'Entries stay isolated to your active account on this browser and clear on sign-out.'}
            </small>
            <div>
              <button
                type="submit"
                className="btn btn-primary"
                aria-describedby={`${baseId}-v-add-m`}
                data-testid="vocab-add-button"
              >
                {locale === 'vi' ? 'Lưu vào sổ từ vựng' : 'Add to notebook'}
              </button>
              <span id={`${baseId}-v-add-m`} className="sr-only">
                {locale === 'vi'
                  ? 'Lưu mục từ vựng mới vào sổ cá nhân trên thiết bị này.'
                  : 'Saves this lexical item to your local account notebook.'}
              </span>
            </div>
          </div>
        </form>

        {exportedTsvPreview !== null && (
          <div className="callout-banner callout-banner--info stack-xs">
            <strong>
              {locale === 'vi'
                ? 'Xem trước bảng từ vựng (.tsv sẵn sàng cho Excel, Google Sheets & Anki):'
                : 'Spreadsheet-ready .tsv preview (Excel, Google Sheets & Anki):'}
            </strong>
            <pre data-testid="tsv-export-preview">{exportedTsvPreview}</pre>
          </div>
        )}

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-voc-cap`}
          className="table-wrapper"
          style={{
            width: '100%',
            maxInlineSize: '100%',
            minInlineSize: 0,
            overflowX: 'auto',
          }}
        >
          <table className="data-table" data-testid="vocab-table">
            <caption id={`${baseId}-voc-cap`}>
              {locale === 'vi'
                ? `Danh mục từ vựng đã lưu (${vocabList.length} mục)`
                : `Saved vocabulary entries (${vocabList.length})`}
            </caption>
            <thead>
              <tr>
                <th scope="col">
                  {locale === 'vi' ? 'Từ vựng (EN)' : 'Term (EN)'}
                </th>
                <th scope="col">
                  {locale === 'vi'
                    ? 'Collocation & Câu ví dụ'
                    : 'Collocation & Example'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Giải nghĩa (VI)' : 'Vietnamese Meaning'}
                </th>
                <th scope="col">{locale === 'vi' ? 'Thao tác' : 'Action'}</th>
              </tr>
            </thead>
            <tbody>
              {vocabList.length === 0 ? (
                <tr>
                  <td colSpan={4}>
                    {locale === 'vi'
                      ? 'Sổ từ vựng đang trống. Hãy lưu cụm từ đầu tiên ở khung phía trên.'
                      : 'Your vocabulary notebook is empty. Add your first phrase above.'}
                  </td>
                </tr>
              ) : (
                vocabList.map((v) => {
                  const delMicro = `${baseId}-del-v-${v.id}`;
                  return (
                    <tr key={v.id}>
                      <th
                        scope="row"
                        data-label={
                          locale === 'vi' ? 'Từ vựng (EN)' : 'Term (EN)'
                        }
                        lang="en"
                      >
                        {v.term}
                      </th>
                      <td
                        data-label={
                          locale === 'vi'
                            ? 'Collocation & Câu ví dụ'
                            : 'Collocation & Example'
                        }
                        lang="en"
                      >
                        <div className="stack-xs">
                          <span>{v.collocationEn}</span>
                          {v.exampleEn && <small>{v.exampleEn}</small>}
                        </div>
                      </td>
                      <td
                        data-label={
                          locale === 'vi'
                            ? 'Giải nghĩa (VI)'
                            : 'Vietnamese Meaning'
                        }
                      >
                        {v.meaningVi}
                      </td>
                      <td
                        data-label={locale === 'vi' ? 'Thao tác' : 'Action'}
                      >
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => handleDeleteVocab(v.id)}
                          aria-describedby={delMicro}
                        >
                          {locale === 'vi' ? 'Xóa' : 'Remove'}
                        </button>
                        <span id={delMicro} className="sr-only">
                          {locale === 'vi'
                            ? `Xóa mục ${v.term} khỏi sổ từ vựng trên thiết bị.`
                            : `Removes ${v.term} from your local vocabulary notebook.`}
                        </span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Protocol-Separated Completed Practice Summary */}
      <section
        className="sheet-card stack-md"
        aria-labelledby={`${baseId}-prog-h`}
      >
        <div className="stack-xs">
          <h2 id={`${baseId}-prog-h`}>
            {locale === 'vi'
              ? 'Tổng hợp lượt chấm theo chế độ luyện tập'
              : 'Completed Practice Sessions by Mode'}
          </h2>
          <small>
            {locale === 'vi'
              ? 'Thống kê trung thực các bài đã hoàn tất trên thiết bị này theo từng chế độ riêng biệt; không gộp chung điểm luyện tập với bài Thi thử Mock.'
              : 'Counts completed assessments on this device separated by mode, keeping guided practice distinct from strict Exam Mock attempts.'}
          </small>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-prog-cap`}
          className="table-wrapper"
          style={{
            width: '100%',
            maxInlineSize: '100%',
            minInlineSize: 0,
            overflowX: 'auto',
          }}
        >
          <table className="data-table">
            <caption id={`${baseId}-prog-cap`}>
              {locale === 'vi'
                ? 'Số bài đã hoàn thành theo từng chế độ'
                : 'Completed assessments separated by practice mode'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Chế độ' : 'Mode'}</th>
                <th scope="col">
                  {locale === 'vi' ? 'Bài đã chấm' : 'Completed'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Nguyên tắc đối chiếu' : 'Study Scope'}
                </th>
              </tr>
            </thead>
            <tbody>
              {(['daily', 'advanced', 'mock'] as const).map((m) => {
                const count = userHistory.filter((h) => h.mode === m).length;
                return (
                  <tr key={m}>
                    <th
                      scope="row"
                      data-label={locale === 'vi' ? 'Chế độ' : 'Mode'}
                    >
                      <span
                        className={
                          m === 'mock'
                            ? 'status-badge status-badge--spruce'
                            : 'status-badge status-badge--neutral'
                        }
                      >
                        {formatProtocolModeLabel(m, locale)}
                      </span>
                    </th>
                    <td
                      data-label={
                        locale === 'vi' ? 'Bài đã chấm' : 'Completed'
                      }
                      className="tabular-readout"
                    >
                      {count}
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Nguyên tắc đối chiếu' : 'Study Scope'
                      }
                    >
                      {m === 'mock'
                        ? locale === 'vi'
                          ? 'Không hiển thị gợi ý; giữ nguyên chuẩn chấm thi thử'
                          : 'Hint-free exam sitting with strict scoring model preservation'
                        : locale === 'vi'
                          ? 'Có gợi ý ôn tập; thống kê độc lập với chế độ Thi thử'
                          : 'Guided study mode tracked separately from Exam Mock'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
