/**
 * Spreadsheet-safe TSV exporter protecting against formula injection (=, +, -, @)
 * and embedded tab/newline column forging.
 */

const FORMULA_TRIGGER_CHARS = new Set(['=', '+', '-', '@', '\t', '\r', '\n']);

export function sanitizeTsvCell(
  raw: string | number | boolean | null | undefined,
): string {
  if (raw === null || raw === undefined) return '';
  if (typeof raw === 'number') {
    return Number.isFinite(raw) ? String(raw) : '';
  }
  if (typeof raw === 'boolean') {
    return raw ? 'true' : 'false';
  }

  const normalized = String(raw)
    .replace(/\r\n|\r|\n/g, ' ')
    .replace(/\t/g, ' ');

  if (normalized.length === 0) return '';

  const firstChar = normalized[0];
  const trimmedFirst = normalized.trimStart()[0];
  if (
    (firstChar && FORMULA_TRIGGER_CHARS.has(firstChar)) ||
    (trimmedFirst && FORMULA_TRIGGER_CHARS.has(trimmedFirst))
  ) {
    return `'${normalized}`;
  }

  return normalized;
}

export function serializeSafeTsv(
  headers: readonly string[],
  rows: readonly (readonly (string | number | boolean | null | undefined)[])[],
): string {
  const headerLine = headers.map((h) => sanitizeTsvCell(h)).join('\t');
  const bodyLines = rows.map((row) => row.map((cell) => sanitizeTsvCell(cell)).join('\t'));
  return [headerLine, ...bodyLines].join('\n');
}
