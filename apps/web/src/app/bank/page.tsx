'use client';

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useLab } from '@/components/LabProvider';
import { SYNTHETIC_QUESTION_BANK } from '@/lib/i18n';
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
    sourceTag: 'Synthetic Study Note (Local)',
  },
  {
    id: 'voc-2',
    term: 'municipal budget',
    collocationEn: 'allocate municipal budgets equitably',
    meaningVi: 'phân bổ ngân sách đô thị một cách công bằng',
    exampleEn:
      'Planners should allocate municipal budgets equitably across districts.',
    sourceTag: 'Synthetic Study Note (Local)',
  },
];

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
      sourceTag: 'Learner Local Notebook',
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
        ? 'Đã thêm mục từ vựng vào sổ cục bộ của tài khoản hiện tại.'
        : 'Added vocabulary entry to your local account notebook.',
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
        ? 'Đã xuất tệp TSV an toàn chống thực thi công thức bảng tính.'
        : 'Exported formula-injection-safe TSV file.',
    );
  };

  return (
    <div className="stack-lg" data-testid="question-bank-page">
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Ngân hàng đề Synthetic, Sổ từ vựng & Tiến độ theo bằng chứng'
            : 'Synthetic Question Bank, Vocabulary Notebook & Evidence Progress'}
        </h1>
        <p>
          {locale === 'vi'
            ? 'Mọi đề luyện tập đều gắn nhãn nguồn gốc và bản quyền rõ ràng (không lưu trữ trái phép đề thi có bản quyền). Các mục đánh dấu và sổ từ vựng hiện lưu cục bộ theo tài khoản trên trình duyệt.'
            : 'Every prompt carries explicit source and license metadata (zero unlicensed copyrighted exam papers). Favorites and vocabulary notes operate locally per user.'}
        </p>
      </header>

      {/* Question Bank Search & Filter */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-bank-h`}
      >
        <h2 id={`${baseId}-bank-h`}>
          {locale === 'vi'
            ? 'Tìm kiếm & lọc ngân hàng đề tự biên soạn (Synthetic)'
            : 'Search & Filter Synthetic Prompt Bank'}
        </h2>

        <search>
          <form
            onSubmit={(e) => e.preventDefault()}
            className="stack-md"
            aria-labelledby={`${baseId}-bank-h`}
          >
            <div className="field-group">
              <label htmlFor={`${baseId}-bank-q`} className="field-label">
                {locale === 'vi'
                  ? 'Từ khóa chủ đề hoặc nội dung đề'
                  : 'Search topic or prompt text'}
              </label>
              <input
                id={`${baseId}-bank-q`}
                type="search"
                autoCorrect="off"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-invalid="false"
                aria-describedby={`${baseId}-q-micro`}
                data-testid="bank-search-input"
              />
              <span id={`${baseId}-q-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Lọc tức thì trên danh mục đề gốc an toàn bản quyền.'
                  : 'Filters licensed synthetic items immediately.'}
              </span>
            </div>

            <div className="row-wrap">
              <fieldset
                className="control-fieldset"
                aria-describedby={`${baseId}-sf-micro`}
              >
                <legend>
                  {locale === 'vi' ? 'Kỹ năng' : 'Skill filter'}
                </legend>
                <div className="choice-row">
                  {(['all', 'writing', 'speaking'] as const).map((sk) => (
                    <label key={sk} className="choice-item">
                      <input
                        type="radio"
                        name="bank_skill_filter"
                        value={sk}
                        checked={skillFilter === sk}
                        onChange={() => setSkillFilter(sk)}
                        aria-describedby={`${baseId}-sf-micro`}
                      />
                      <span>{sk.toUpperCase()}</span>
                    </label>
                  ))}
                </div>
                <span id={`${baseId}-sf-micro`} className="microtext">
                  {locale === 'vi'
                    ? 'Chỉ gồm Writing và Speaking đúng phạm vi dự án.'
                    : 'Scoped strictly to Writing and Speaking.'}
                </span>
              </fieldset>

              <div className="field-group">
                <label className="choice-item" htmlFor={`${baseId}-fav-only`}>
                  <input
                    id={`${baseId}-fav-only`}
                    type="checkbox"
                    checked={onlyFavorites}
                    onChange={(e) => setOnlyFavorites(e.target.checked)}
                    aria-describedby={`${baseId}-fav-micro`}
                    data-testid="bank-favorites-only-checkbox"
                  />
                  <span>
                    {locale === 'vi'
                      ? 'Chỉ hiện đề đã đánh dấu yêu thích (lưu cục bộ)'
                      : 'Show local favorites only'}
                  </span>
                </label>
                <span id={`${baseId}-fav-micro`} className="microtext">
                  {locale === 'vi'
                    ? 'Giữ trạng thái lọc yêu thích tạm thời trong khung xem hiện tại (chưa bật đồng bộ đám mây).'
                    : 'Holds favorite filter marks temporarily in the current view (cloud sync is not enabled in v1).'}
                </span>
              </div>
            </div>
          </form>
        </search>

        <div className="stack-md">
          {filteredPrompts.length === 0 ? (
            <div className="callout-box">
              {locale === 'vi'
                ? 'Không có đề nào khớp bộ lọc hiện tại.'
                : 'No prompts match your current search filter.'}
            </div>
          ) : (
            filteredPrompts.map((item) => {
              const isFav = favoriteIds.includes(item.id);
              const favMicroId = `${baseId}-fav-btn-${item.id}`;
              const openMicroId = `${baseId}-open-btn-${item.id}`;
              const destHref =
                item.skill === 'speaking'
                  ? `/speaking?part=${encodeURIComponent(item.task)}&prompt=${encodeURIComponent(item.id)}`
                  : item.task === 'task2'
                    ? '/writing/task2'
                    : '/writing';

              return (
                <article
                  key={item.id}
                  className="callout-box stack-sm"
                  data-testid={`bank-item-${item.id}`}
                >
                  <div
                    className="row-wrap"
                    style={{ justifyContent: 'space-between' }}
                  >
                    <h3>
                      {locale === 'vi' ? item.titleVi : item.titleEn} (
                      {item.task.toUpperCase()})
                    </h3>
                    <small>
                      <strong>{item.topicTag}</strong>
                    </small>
                  </div>
                  <p lang="en">
                    <strong>EN Prompt:</strong> {item.promptEn}
                  </p>
                  {locale === 'vi' ? (
                    <p>
                      <strong>VI Giải thích:</strong> {item.guidanceVi}
                    </p>
                  ) : (
                    <p lang="en">
                      <strong>Practice guidance:</strong> {item.guidanceEn}
                    </p>
                  )}
                  <small>
                    Source: <strong>{item.sourceLabel}</strong> | License:{' '}
                    <strong>{item.licenseLabel}</strong>
                  </small>

                  <div className="row-wrap">
                    <div className="stack-sm">
                      <Link
                        href={destHref}
                        className="btn btn-primary"
                        aria-describedby={openMicroId}
                      >
                        {locale === 'vi'
                          ? 'Mở bàn luyện cho đề này'
                          : 'Open practice desk'}
                      </Link>
                      <span id={openMicroId} className="microtext">
                        {locale === 'vi'
                          ? `Chuyển tới ${destHref} để làm bài.`
                          : `Opens ${destHref} to practice this task.`}
                      </span>
                    </div>

                    <div className="stack-sm">
                      <button
                        type="button"
                        className="btn"
                        aria-pressed={isFav}
                        onClick={() => toggleFavorite(item.id)}
                        aria-describedby={favMicroId}
                        data-testid={`fav-toggle-${item.id}`}
                      >
                        {isFav
                          ? locale === 'vi'
                            ? 'Bỏ đánh dấu yêu thích (Cục bộ)'
                            : 'Remove local favorite'
                          : locale === 'vi'
                            ? 'Đánh dấu yêu thích (Cục bộ)'
                            : 'Mark local favorite'}
                      </button>
                      <span id={favMicroId} className="microtext">
                        {locale === 'vi'
                          ? 'Nhãn trung thực: Đánh dấu tạm thời trong khung xem hiện tại (chưa có API đồng bộ đám mây).'
                          : 'Honest label: Marked temporarily in the current view (cloud sync route not enabled).'}
                      </span>
                    </div>
                  </div>
                </article>
              );
            })
          )}
        </div>
      </section>

      {/* Vocabulary Notebook & Formula-Safe TSV Export */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-voc-h`}
      >
        <h2 id={`${baseId}-voc-h`}>
          {locale === 'vi'
            ? 'Sổ từ vựng cá nhân (Lưu cục bộ) & Xuất TSV an toàn bảng tính'
            : 'Personal Vocabulary Notebook (Local) & Formula-Safe TSV Export'}
        </h2>

        <form onSubmit={handleAddVocab} noValidate className="stack-md">
          <div className="row-wrap">
            <div className="field-group" style={{ flex: '1 1 14rem' }}>
              <label htmlFor={`${baseId}-v-term`} className="field-label">
                {locale === 'vi' ? 'Từ / Cụm từ tiếng Anh *' : 'English Term *'}
              </label>
              <input
                ref={vocabTermRef}
                id={`${baseId}-v-term`}
                type="text"
                lang="en"
                required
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
              <span id={`${baseId}-v-term-m`} className="microtext">
                {locale === 'vi'
                  ? 'Từ mục tiêu dùng trong bài viết hoặc nói tiếng Anh.'
                  : 'Target English lexical item.'}
              </span>
            </div>

            <div className="field-group" style={{ flex: '1 1 16rem' }}>
              <label htmlFor={`${baseId}-v-colloc`} className="field-label">
                {locale === 'vi' ? 'Kết hợp từ (Collocation EN)' : 'Collocation (EN)'}
              </label>
              <input
                id={`${baseId}-v-colloc`}
                type="text"
                value={newColloc}
                aria-invalid="false"
                aria-describedby={`${baseId}-v-colloc-m`}
                onChange={(e) => setNewColloc(e.target.value)}
                data-testid="vocab-colloc-input"
              />
              <span id={`${baseId}-v-colloc-m`} className="microtext">
                {locale === 'vi'
                  ? 'Ghi cả cụm động từ + danh từ để tránh ghép từ sai tự nhiên.'
                  : 'Record natural verb/noun collocations.'}
              </span>
            </div>
          </div>

          <div className="row-wrap">
            <div className="field-group" style={{ flex: '1 1 16rem' }}>
              <label htmlFor={`${baseId}-v-vi`} className="field-label">
                {locale === 'vi'
                  ? 'Giải nghĩa tiếng Việt *'
                  : 'Vietnamese Explanation *'}
              </label>
              <input
                ref={vocabMeaningRef}
                id={`${baseId}-v-vi`}
                type="text"
                required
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
              <span id={`${baseId}-v-vi-m`} className="microtext">
                {locale === 'vi'
                  ? 'Giải thích sắc thái nghĩa bằng tiếng Việt rõ ràng.'
                  : 'Clear nuance note in Vietnamese.'}
              </span>
            </div>

            <div className="field-group" style={{ flex: '1 1 18rem' }}>
              <label htmlFor={`${baseId}-v-ex`} className="field-label">
                {locale === 'vi' ? 'Câu ví dụ tiếng Anh' : 'English Example Sentence'}
              </label>
              <input
                id={`${baseId}-v-ex`}
                type="text"
                value={newExampleEn}
                aria-invalid="false"
                aria-describedby={`${baseId}-v-ex-m`}
                onChange={(e) => setNewExampleEn(e.target.value)}
                data-testid="vocab-example-input"
              />
              <span id={`${baseId}-v-ex-m`} className="microtext">
                {locale === 'vi'
                  ? 'Ví dụ câu hoàn chỉnh bằng tiếng Anh.'
                  : 'Complete English sentence context.'}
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
              {vocabErr}
            </div>
          )}

          <div className="row-wrap">
            <div className="stack-sm">
              <button
                type="submit"
                className="btn btn-primary"
                aria-describedby={`${baseId}-v-add-m`}
                data-testid="vocab-add-button"
              >
                {locale === 'vi' ? 'Lưu vào sổ từ vựng cục bộ' : 'Add to local notebook'}
              </button>
              <span id={`${baseId}-v-add-m`} className="microtext">
                {locale === 'vi'
                  ? 'Tách riêng theo tài khoản đang đăng nhập và xóa khi đăng xuất.'
                  : 'Isolated to the signed-in user and cleared on sign-out.'}
              </span>
            </div>

            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={handleExportSafeTsv}
                aria-describedby={`${baseId}-v-tsv-m`}
                data-testid="export-safe-tsv-button"
              >
                {locale === 'vi'
                  ? 'Xuất tệp TSV an toàn cho Excel / Sheets'
                  : 'Export Spreadsheet-Safe TSV'}
              </button>
              <span id={`${baseId}-v-tsv-m`} className="microtext">
                {locale === 'vi'
                  ? 'Tự động vô hiệu hóa ký tự đầu dòng nguy hiểm (=, +, -, @) để chống Formula Injection.'
                  : 'Neutralizes leading =, +, -, and @ characters against spreadsheet formula injection.'}
              </span>
            </div>
          </div>
        </form>

        {exportedTsvPreview !== null && (
          <div className="callout-box stack-sm">
            <strong>
              {locale === 'vi'
                ? 'Nội dung TSV đã khử công thức (Sanitized TSV Output):'
                : 'Sanitized TSV Output Preview:'}
            </strong>
            <pre data-testid="tsv-export-preview">{exportedTsvPreview}</pre>
          </div>
        )}

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-voc-cap`}
          className="table-wrapper"
        >
          <table className="data-table" data-testid="vocab-table">
            <caption id={`${baseId}-voc-cap`}>
              {locale === 'vi'
                ? 'Danh mục từ vựng trong sổ cục bộ'
                : 'Entries in your local vocabulary notebook'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Từ vựng (EN)' : 'Term (EN)'}</th>
                <th scope="col">
                  {locale === 'vi' ? 'Kết hợp từ (EN)' : 'Collocation (EN)'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Giải nghĩa (VI)' : 'Vietnamese Meaning'}
                </th>
                <th scope="col">{locale === 'vi' ? 'Thao tác' : 'Action'}</th>
              </tr>
            </thead>
            <tbody>
              {vocabList.map((v) => {
                const delMicro = `${baseId}-del-v-${v.id}`;
                return (
                  <tr key={v.id}>
                    <th
                      scope="row"
                      data-label={locale === 'vi' ? 'Từ vựng (EN)' : 'Term (EN)'}
                      lang="en"
                    >
                      {v.term}
                    </th>
                    <td
                      data-label={
                        locale === 'vi' ? 'Kết hợp từ (EN)' : 'Collocation (EN)'
                      }
                      lang="en"
                    >
                      {v.collocationEn}
                    </td>
                    <td
                      data-label={
                        locale === 'vi' ? 'Giải nghĩa (VI)' : 'Vietnamese Meaning'
                      }
                    >
                      {v.meaningVi}
                    </td>
                    <td data-label={locale === 'vi' ? 'Thao tác' : 'Action'}>
                      <div className="stack-sm">
                        <button
                          type="button"
                          className="btn"
                          onClick={() => handleDeleteVocab(v.id)}
                          aria-describedby={delMicro}
                        >
                          {locale === 'vi' ? 'Xóa mục' : 'Remove'}
                        </button>
                        <span id={delMicro} className="microtext">
                          {locale === 'vi'
                            ? 'Gỡ khỏi sổ từ vựng cục bộ.'
                            : 'Removes from local notebook.'}
                        </span>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Honest Evidence-Based Progress Summary */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-prog-h`}
      >
        <h2 id={`${baseId}-prog-h`}>
          {locale === 'vi'
            ? 'Thống kê phiên luyện theo bằng chứng thật (Không gộp lệch giao thức)'
            : 'Evidence-Scoped Progress Summary (Separated by Protocol)'}
        </h2>
        <p className="microtext">
          {locale === 'vi'
            ? 'Chỉ tổng hợp số bài đã chấm thật của phiên hiện tại theo từng chế độ riêng biệt; không tính trung bình cộng giả tạo qua các giao thức khác nhau.'
            : 'Counts only completed assessments for the active account separated strictly by mode; never averages incomparable protocols.'}
        </p>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={`${baseId}-prog-cap`}
          className="table-wrapper"
        >
          <table className="data-table">
            <caption id={`${baseId}-prog-cap`}>
              {locale === 'vi'
                ? 'Số bài đã hoàn thành theo chế độ giao thức'
                : 'Completed submissions by protocol mode'}
            </caption>
            <thead>
              <tr>
                <th scope="col">{locale === 'vi' ? 'Chế độ' : 'Mode'}</th>
                <th scope="col">
                  {locale === 'vi' ? 'Số bài hoàn tất' : 'Completed Count'}
                </th>
                <th scope="col">
                  {locale === 'vi' ? 'Phạm vi đối chiếu' : 'Comparability Scope'}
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
                      {m.toUpperCase()}
                    </th>
                    <td
                      data-label={
                        locale === 'vi' ? 'Số bài hoàn tất' : 'Completed Count'
                      }
                      className="tabular-readout"
                    >
                      {count}
                    </td>
                    <td
                      data-label={
                        locale === 'vi'
                          ? 'Phạm vi đối chiếu'
                          : 'Comparability Scope'
                      }
                    >
                      {m === 'mock'
                        ? locale === 'vi'
                          ? 'Không gợi ý, bảo toàn model chuẩn thi thử'
                          : 'Zero hints, strict mock protocol'
                        : locale === 'vi'
                          ? 'Có hướng dẫn ôn tập; không gộp chung với Mock'
                          : 'Guided practice; never merged into Mock metrics'}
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
