import { type PracticeMode } from '@/lib/contracts';
import { SYNTHETIC_QUESTION_BANK, type SyntheticPromptItem } from '@/lib/i18n';

/**
 * Single-active-destination navigation resolver (FE-006).
 * Guarantees at most ONE destination per navigation set has aria-current="page"
 * (e.g., on /writing/task2, ONLY /writing/task2 is current, never parent /writing).
 */
export function resolveActiveNavHref(
  pathname: string | null | undefined,
  hrefs: readonly string[],
): string | null {
  const raw = (pathname ?? '/').trim();
  const normalized = raw === '/' ? '/' : raw.replace(/\/+$/, '') || '/';

  for (const href of hrefs) {
    const normHref = href === '/' ? '/' : href.replace(/\/+$/, '') || '/';
    if (normalized === normHref) {
      return href;
    }
  }

  let bestMatch: string | null = null;
  let bestLen = -1;
  for (const href of hrefs) {
    const normHref = href === '/' ? '/' : href.replace(/\/+$/, '') || '/';
    if (normHref === '/') continue;
    if (normalized.startsWith(`${normHref}/`) && normHref.length > bestLen) {
      bestMatch = href;
      bestLen = normHref.length;
    }
  }

  return bestMatch;
}

export type WritingTaskKind = 'task1' | 'task2';
export type WritingModuleKind = 'academic' | 'general';

export interface WritingBankPromptMeta extends SyntheticPromptItem {
  readonly skill: 'writing';
  readonly task: WritingTaskKind;
  readonly module: WritingModuleKind;
}

export function sanitizeWritingPracticeMode(
  mode: unknown,
  fallback: PracticeMode = 'daily',
): PracticeMode {
  if (mode === 'daily' || mode === 'advanced' || mode === 'mock') {
    return mode;
  }
  return fallback;
}

export function findWritingBankPrompt(
  promptId: string | null | undefined,
): WritingBankPromptMeta | undefined {
  if (typeof promptId !== 'string' || promptId.length === 0) {
    return undefined;
  }
  const found = SYNTHETIC_QUESTION_BANK.find(
    (item) => item.skill === 'writing' && item.id === promptId,
  );
  if (
    found &&
    (found.task === 'task1' || found.task === 'task2') &&
    (found.module === 'academic' || found.module === 'general')
  ) {
    return found as WritingBankPromptMeta;
  }
  return undefined;
}

export function pickDefaultWritingPrompt(
  task: WritingTaskKind,
  moduleKind: WritingModuleKind,
): WritingBankPromptMeta {
  const exact = SYNTHETIC_QUESTION_BANK.find(
    (item) =>
      item.skill === 'writing' &&
      item.task === task &&
      item.module === moduleKind,
  );
  if (exact) {
    return exact as WritingBankPromptMeta;
  }
  const byTask = SYNTHETIC_QUESTION_BANK.find(
    (item) => item.skill === 'writing' && item.task === task,
  );
  if (byTask) {
    return byTask as WritingBankPromptMeta;
  }
  return SYNTHETIC_QUESTION_BANK[0] as WritingBankPromptMeta;
}

/**
 * Canonical Writing practice and draft-resume URL builder (FE-11B-01).
 * For known Writing prompts in SYNTHETIC_QUESTION_BANK, bankPrompt.task and
 * bankPrompt.module are authoritative so legacy drafts with mismatched stored
 * module metadata still emit a valid, consistent destination URL.
 */
export function buildWritingPracticeHref(input: {
  task: string;
  promptId?: string | null;
  module?: string | null;
  mode?: unknown;
}): string {
  if (input.promptId === undefined || input.promptId === null) {
    return input.task === 'task2' ? '/writing/task2' : '/writing';
  }

  const bankPrompt = findWritingBankPrompt(input.promptId);
  const resolvedTask: WritingTaskKind = bankPrompt
    ? bankPrompt.task
    : input.task === 'task1'
      ? 'task1'
      : 'task2';
  const resolvedModule: WritingModuleKind = bankPrompt
    ? bankPrompt.module
    : input.module === 'general'
      ? 'general'
      : 'academic';
  const resolvedMode = sanitizeWritingPracticeMode(input.mode, 'daily');
  const pathname = resolvedTask === 'task2' ? '/writing/task2' : '/writing';

  const params = new URLSearchParams();
  params.set('task', resolvedTask);
  params.set('module', resolvedModule);
  params.set('prompt', input.promptId);
  params.set('mode', resolvedMode);
  return `${pathname}?${params.toString()}`;
}

export const buildWritingResumeHref = buildWritingPracticeHref;

export type WritingDestinationErrorCode =
  | 'duplicate_param'
  | 'conflicting_prompt_param'
  | 'conflicting_mode_param'
  | 'invalid_task'
  | 'route_task_mismatch'
  | 'invalid_module'
  | 'invalid_prompt'
  | 'unknown_prompt'
  | 'route_prompt_task_mismatch'
  | 'task_prompt_mismatch'
  | 'module_prompt_mismatch';

export interface WritingDestinationFallback {
  readonly task: WritingTaskKind;
  readonly module: WritingModuleKind;
  readonly promptId: string;
}

export interface WritingDestinationError {
  readonly ok: false;
  readonly code: WritingDestinationErrorCode;
  readonly messageVi: string;
  readonly messageEn: string;
  readonly fallback: WritingDestinationFallback;
}

export interface WritingDestinationValid {
  readonly ok: true;
  readonly task: WritingTaskKind;
  readonly module: WritingModuleKind;
  readonly promptId: string;
  readonly modeOverride: PracticeMode | null;
}

export type ResolvedWritingDestination =
  | WritingDestinationValid
  | WritingDestinationError;

function buildDestinationError(
  code: WritingDestinationErrorCode,
  fixedTask: 'task2' | undefined,
  messageVi: string,
  messageEn: string,
): WritingDestinationError {
  const fallbackTask: WritingTaskKind = fixedTask ?? 'task2';
  const fallbackModule: WritingModuleKind = 'academic';
  const fallbackPrompt = pickDefaultWritingPrompt(fallbackTask, fallbackModule);
  return {
    ok: false,
    code,
    messageVi,
    messageEn,
    fallback: {
      task: fallbackTask,
      module: fallbackModule,
      promptId: fallbackPrompt.id,
    },
  };
}

/**
 * Fail-closed Writing destination validator (FE-11B-01).
 * Validates task, module, prompt existence (skill === 'writing'), route task
 * lock (fixedTask === 'task2'), and cross-parameter task/module/prompt consistency
 * BEFORE any draft scope is hydrated.
 */
export function resolveWritingDestination(input: {
  fixedTask?: 'task2';
  search: string | URLSearchParams;
}): ResolvedWritingDestination {
  const qs =
    typeof input.search === 'string'
      ? new URLSearchParams(input.search)
      : input.search;

  const taskValues = qs.getAll('task');
  const moduleValues = qs.getAll('module');
  const promptValues = qs.getAll('prompt');
  const promptIdValues = qs.getAll('promptId');
  const modeValues = qs.getAll('mode');

  if (
    taskValues.length > 1 ||
    moduleValues.length > 1 ||
    promptValues.length > 1 ||
    promptIdValues.length > 1
  ) {
    return buildDestinationError(
      'duplicate_param',
      input.fixedTask,
      'URL chứa nhiều tham số đích trùng lặp (task, module hoặc prompt). Hệ thống đã khóa vùng soạn thảo để bảo vệ bản nháp đã lưu.',
      'The URL contains duplicate destination parameters (task, module, or prompt). The editor is locked to protect your saved drafts.',
    );
  }

  if (
    qs.has('prompt') &&
    qs.has('promptId') &&
    qs.get('prompt') !== qs.get('promptId')
  ) {
    return buildDestinationError(
      'conflicting_prompt_param',
      input.fixedTask,
      'Tham số prompt và promptId trên URL xung đột với nhau. Vui lòng đặt lại về đề bài hợp lệ.',
      'The prompt and promptId URL parameters conflict with each other. Please reset to a valid prompt.',
    );
  }

  if (modeValues.length > 1 && new Set(modeValues).size > 1) {
    return buildDestinationError(
      'conflicting_mode_param',
      input.fixedTask,
      'URL chứa nhiều tham số chế độ (mode) xung đột. Vui lòng đặt lại về bàn viết hợp lệ.',
      'The URL contains conflicting practice mode parameters. Please reset to a valid writing destination.',
    );
  }

  const hasTask = qs.has('task');
  const rawTask = hasTask ? (qs.get('task') ?? '') : null;
  if (hasTask && rawTask !== 'task1' && rawTask !== 'task2') {
    return buildDestinationError(
      'invalid_task',
      input.fixedTask,
      'Tham số phần thi (task) trên URL không hợp lệ; chỉ chấp nhận task1 hoặc task2.',
      'The task parameter in the URL is invalid; only task1 or task2 is supported.',
    );
  }

  if (input.fixedTask === 'task2' && rawTask === 'task1') {
    return buildDestinationError(
      'route_task_mismatch',
      input.fixedTask,
      'Đường dẫn /writing/task2 chỉ dành cho Writing Task 2 và không mở được tham số task=task1.',
      'The /writing/task2 route is dedicated to Writing Task 2 and rejects task=task1.',
    );
  }

  const hasModule = qs.has('module');
  const rawModule = hasModule ? (qs.get('module') ?? '') : null;
  if (hasModule && rawModule !== 'academic' && rawModule !== 'general') {
    return buildDestinationError(
      'invalid_module',
      input.fixedTask,
      'Tham số hình thức thi (module) trên URL không hợp lệ; chỉ chấp nhận academic hoặc general.',
      'The module parameter in the URL is invalid; only academic or general is supported.',
    );
  }

  const hasPrompt = qs.has('prompt') || qs.has('promptId');
  const rawPrompt = qs.has('prompt')
    ? (qs.get('prompt') ?? '')
    : hasPrompt
      ? (qs.get('promptId') ?? '')
      : null;

  const rawMode = qs.get('mode');
  const modeOverride: PracticeMode | null =
    rawMode === 'daily' || rawMode === 'advanced' || rawMode === 'mock'
      ? rawMode
      : null;

  if (hasPrompt) {
    if (!rawPrompt || rawPrompt.trim().length === 0) {
      return buildDestinationError(
        'invalid_prompt',
        input.fixedTask,
        'Mã đề bài (prompt) trên URL đang để trống. Vùng soạn thảo được giữ trống để tránh ghi đè nhầm bản nháp khác.',
        'The prompt parameter in the URL is empty. The editor remains locked and empty so existing drafts are never overwritten.',
      );
    }

    const bankPrompt = findWritingBankPrompt(rawPrompt);
    if (!bankPrompt) {
      return buildDestinationError(
        'unknown_prompt',
        input.fixedTask,
        'Không tìm thấy mã đề viết này trong ngân hàng đề Writing. Hệ thống không tự chuyển sang đề mặc định để bảo vệ bản nháp đã lưu.',
        'This writing prompt ID does not exist in the Writing question bank. Automatic fallback is blocked to protect your saved drafts.',
      );
    }

    if (input.fixedTask === 'task2' && bankPrompt.task !== 'task2') {
      return buildDestinationError(
        'route_prompt_task_mismatch',
        input.fixedTask,
        'Đề bài trên URL thuộc Task 1 nên không khớp với bàn viết /writing/task2.',
        'The requested prompt belongs to Task 1 and cannot be opened on /writing/task2.',
      );
    }

    if (rawTask !== null && rawTask !== bankPrompt.task) {
      return buildDestinationError(
        'task_prompt_mismatch',
        input.fixedTask,
        `Tham số task=${rawTask} không khớp với đề bài thuộc ${bankPrompt.task.toUpperCase()}.`,
        `URL parameter task=${rawTask} does not match the selected ${bankPrompt.task.toUpperCase()} prompt.`,
      );
    }

    if (rawModule !== null && rawModule !== bankPrompt.module) {
      return buildDestinationError(
        'module_prompt_mismatch',
        input.fixedTask,
        `Tham số module=${rawModule} không khớp với đề bài thuộc hệ ${bankPrompt.module}.`,
        `URL parameter module=${rawModule} does not match the ${bankPrompt.module} module of this prompt.`,
      );
    }

    return {
      ok: true,
      task: bankPrompt.task,
      module: bankPrompt.module,
      promptId: bankPrompt.id,
      modeOverride,
    };
  }

  const resolvedTask: WritingTaskKind =
    input.fixedTask ?? (rawTask === 'task1' ? 'task1' : 'task2');
  const resolvedModule: WritingModuleKind =
    rawModule === 'general' ? 'general' : 'academic';
  const defaultPrompt = pickDefaultWritingPrompt(resolvedTask, resolvedModule);

  return {
    ok: true,
    task: resolvedTask,
    module: resolvedModule,
    promptId: defaultPrompt.id,
    modeOverride,
  };
}
