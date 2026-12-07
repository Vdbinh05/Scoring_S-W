/**
 * Unicode code-point [start, end) evidence verifier and lossless React text-node segmenter.
 *
 * Contract invariants (sw-api-v1):
 * - Offsets are 0-based Unicode code points (Array.from(text)), end exclusive.
 * - Operates on the exact original string: never normalizes (NFC/NFD preserved) and never alters \r\n CRLF.
 * - Never calls UTF-16 slice(start, end) with code-point indices.
 * - Validates exact quote match before highlighting; refuses mismatched or out-of-bounds spans.
 */

export interface RawTextEvidenceSpan {
  id: string;
  criterion: string;
  quote: string;
  start: number;
  end: number;
}

export type EvidenceErrorCode =
  | 'NON_INTEGER_OFFSET'
  | 'EMPTY_QUOTE'
  | 'INVALID_RANGE'
  | 'OUT_OF_BOUNDS'
  | 'QUOTE_MISMATCH';

export interface VerifiedTextEvidenceSpan extends RawTextEvidenceSpan {
  startUtf16: number;
  endUtf16: number;
}

export interface EvidenceVerificationFailure {
  evidenceId: string;
  criterion: string;
  errorCode: EvidenceErrorCode;
  start: number;
  end: number;
  expectedQuote: string;
  actualSlice: string | null;
  codePointLength: number;
  message: string;
}

export type SingleEvidenceVerification =
  | { ok: true; span: VerifiedTextEvidenceSpan }
  | { ok: false; failure: EvidenceVerificationFailure };

export interface TextNodeSegment {
  startCp: number;
  endCp: number;
  startUtf16: number;
  endUtf16: number;
  text: string;
  evidenceIds: string[];
  criteria: string[];
  isFocused: boolean;
}

export interface SegmentedSubmissionText {
  codePointLength: number;
  utf16Length: number;
  validSpans: VerifiedTextEvidenceSpan[];
  failures: EvidenceVerificationFailure[];
  segments: TextNodeSegment[];
}

export interface CodePointIndexTable {
  codePoints: string[];
  cpToUtf16: Uint32Array;
}

export function buildCodePointIndexTable(originalText: string): CodePointIndexTable {
  const codePoints = Array.from(originalText);
  const cpToUtf16 = new Uint32Array(codePoints.length + 1);
  let utf16Cursor = 0;
  for (let i = 0; i < codePoints.length; i++) {
    cpToUtf16[i] = utf16Cursor;
    utf16Cursor += codePoints[i].length;
  }
  cpToUtf16[codePoints.length] = utf16Cursor;
  return { codePoints, cpToUtf16 };
}

export function codePointLength(originalText: string): number {
  return Array.from(originalText).length;
}

export function sliceByCodePoints(
  originalText: string,
  startCp: number,
  endCp: number,
): string {
  const cps = Array.from(originalText);
  return cps.slice(startCp, endCp).join('');
}

function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff;
}

function isLowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff;
}

export function buildDomToRawOffsetTable(rawText: string): {
  domText: string;
  domToRaw: Uint32Array;
} {
  const domOffsets: number[] = [];
  let domText = '';
  let r = 0;
  while (r < rawText.length) {
    const ch = rawText[r];
    if (ch === '\r' && rawText[r + 1] === '\n') {
      domOffsets.push(r);
      domText += '\n';
      r += 2;
    } else if (ch === '\r') {
      domOffsets.push(r);
      domText += '\n';
      r += 1;
    } else {
      domOffsets.push(r);
      domText += ch;
      r += 1;
    }
  }
  domOffsets.push(rawText.length);
  return {
    domText,
    domToRaw: Uint32Array.from(domOffsets),
  };
}

/**
 * Reconciles a browser <textarea>.value edit (which normalizes all CRLF -> LF per HTML spec)
 * against the prior raw string so untouched CRLF sequences, Vietnamese NFD combining marks,
 * and non-BMP astral surrogate pairs remain byte-for-byte intact.
 */
export function reconcileTextareaEditPreservingCrlf(
  prevRaw: string,
  nextDomValue: string,
): string {
  if (nextDomValue.length === 0) return '';
  if (prevRaw.length === 0) return nextDomValue;

  const { domText: prevDom, domToRaw } = buildDomToRawOffsetTable(prevRaw);
  if (nextDomValue === prevDom) {
    return prevRaw;
  }

  const maxPrefix = Math.min(prevDom.length, nextDomValue.length);
  let prefixDom = 0;
  while (
    prefixDom < maxPrefix &&
    prevDom.charCodeAt(prefixDom) === nextDomValue.charCodeAt(prefixDom)
  ) {
    prefixDom += 1;
  }
  if (prefixDom > 0 && isHighSurrogate(prevDom.charCodeAt(prefixDom - 1))) {
    prefixDom -= 1;
  }

  const maxSuffix = Math.min(
    prevDom.length - prefixDom,
    nextDomValue.length - prefixDom,
  );
  let suffixDom = 0;
  while (
    suffixDom < maxSuffix &&
    prevDom.charCodeAt(prevDom.length - 1 - suffixDom) ===
      nextDomValue.charCodeAt(nextDomValue.length - 1 - suffixDom)
  ) {
    suffixDom += 1;
  }
  if (
    suffixDom > 0 &&
    isLowSurrogate(prevDom.charCodeAt(prevDom.length - suffixDom))
  ) {
    suffixDom -= 1;
  }

  const rawStart = domToRaw[prefixDom];
  const rawEnd = domToRaw[prevDom.length - suffixDom];
  let inserted = nextDomValue.slice(prefixDom, nextDomValue.length - suffixDom);

  const isPureCrlfDoc =
    prevRaw.includes('\r\n') && !prevRaw.replace(/\r\n/g, '').includes('\n');
  if (isPureCrlfDoc && inserted.includes('\n') && !inserted.includes('\r\n')) {
    inserted = inserted.replace(/\n/g, '\r\n');
  }

  return prevRaw.slice(0, rawStart) + inserted + prevRaw.slice(rawEnd);
}

/**
 * Splices raw clipboard text (preserving exact \r\n CRLF) into prevRaw at the browser
 * <textarea>'s normalized selection range [domSelectionStart, domSelectionEnd].
 */
export function spliceRawPastePreservingCrlf(
  prevRaw: string,
  domSelectionStart: number,
  domSelectionEnd: number,
  pastedRaw: string,
): string {
  if (prevRaw.length === 0) return pastedRaw;
  const { domText: prevDom, domToRaw } = buildDomToRawOffsetTable(prevRaw);
  const clampedStart = Math.max(0, Math.min(prevDom.length, domSelectionStart));
  const clampedEnd = Math.max(
    clampedStart,
    Math.min(prevDom.length, domSelectionEnd),
  );
  const rawStart = domToRaw[clampedStart];
  const rawEnd = domToRaw[clampedEnd];
  return prevRaw.slice(0, rawStart) + pastedRaw + prevRaw.slice(rawEnd);
}

export function verifySingleEvidenceSpan(
  originalText: string,
  span: RawTextEvidenceSpan,
  precomputedTable?: CodePointIndexTable,
): SingleEvidenceVerification {
  const table = precomputedTable ?? buildCodePointIndexTable(originalText);
  const cpLen = table.codePoints.length;

  if (!Number.isInteger(span.start) || !Number.isInteger(span.end)) {
    return {
      ok: false,
      failure: {
        evidenceId: span.id,
        criterion: span.criterion,
        errorCode: 'NON_INTEGER_OFFSET',
        start: span.start,
        end: span.end,
        expectedQuote: span.quote,
        actualSlice: null,
        codePointLength: cpLen,
        message: `Offsets [${String(span.start)}, ${String(span.end)}) must be integers.`,
      },
    };
  }

  if (typeof span.quote !== 'string' || span.quote.length === 0) {
    return {
      ok: false,
      failure: {
        evidenceId: span.id,
        criterion: span.criterion,
        errorCode: 'EMPTY_QUOTE',
        start: span.start,
        end: span.end,
        expectedQuote: String(span.quote ?? ''),
        actualSlice: null,
        codePointLength: cpLen,
        message: `Evidence '${span.id}' has an empty quote.`,
      },
    };
  }

  if (span.start < 0 || span.end > cpLen) {
    return {
      ok: false,
      failure: {
        evidenceId: span.id,
        criterion: span.criterion,
        errorCode: 'OUT_OF_BOUNDS',
        start: span.start,
        end: span.end,
        expectedQuote: span.quote,
        actualSlice: null,
        codePointLength: cpLen,
        message: `Span [${span.start}, ${span.end}) exceeds submission code-point length ${cpLen}.`,
      },
    };
  }

  if (span.start >= span.end) {
    return {
      ok: false,
      failure: {
        evidenceId: span.id,
        criterion: span.criterion,
        errorCode: 'INVALID_RANGE',
        start: span.start,
        end: span.end,
        expectedQuote: span.quote,
        actualSlice: null,
        codePointLength: cpLen,
        message: `Span [${span.start}, ${span.end}) has start >= end.`,
      },
    };
  }

  const startUtf16 = table.cpToUtf16[span.start];
  const endUtf16 = table.cpToUtf16[span.end];
  const actualSlice = originalText.slice(startUtf16, endUtf16);

  if (actualSlice !== span.quote) {
    return {
      ok: false,
      failure: {
        evidenceId: span.id,
        criterion: span.criterion,
        errorCode: 'QUOTE_MISMATCH',
        start: span.start,
        end: span.end,
        expectedQuote: span.quote,
        actualSlice,
        codePointLength: cpLen,
        message: `Evidence '${span.id}' quote mismatch at [${span.start}, ${span.end}): quote does not match original submission text.`,
      },
    };
  }

  return {
    ok: true,
    span: {
      ...span,
      startUtf16,
      endUtf16,
    },
  };
}

export function segmentSubmissionWithEvidence(
  originalText: string,
  spans: readonly RawTextEvidenceSpan[],
  focusedEvidenceId?: string | null,
): SegmentedSubmissionText {
  const table = buildCodePointIndexTable(originalText);
  const cpLen = table.codePoints.length;

  const validSpans: VerifiedTextEvidenceSpan[] = [];
  const failures: EvidenceVerificationFailure[] = [];

  for (const rawSpan of spans) {
    const res = verifySingleEvidenceSpan(originalText, rawSpan, table);
    if (res.ok) {
      validSpans.push(res.span);
    } else {
      failures.push(res.failure);
    }
  }

  if (cpLen === 0) {
    return {
      codePointLength: 0,
      utf16Length: 0,
      validSpans,
      failures,
      segments: [],
    };
  }

  const boundarySet = new Set<number>([0, cpLen]);
  for (const s of validSpans) {
    boundarySet.add(s.start);
    boundarySet.add(s.end);
  }
  const sortedBoundaries = Array.from(boundarySet).sort((a, b) => a - b);

  const segments: TextNodeSegment[] = [];
  for (let i = 0; i < sortedBoundaries.length - 1; i++) {
    const segStartCp = sortedBoundaries[i];
    const segEndCp = sortedBoundaries[i + 1];
    if (segStartCp >= segEndCp) continue;

    const covering = validSpans.filter(
      (s) => s.start <= segStartCp && s.end >= segEndCp,
    );
    const evidenceIds = covering.map((s) => s.id);
    const criteria = Array.from(new Set(covering.map((s) => s.criterion)));
    const isFocused =
      focusedEvidenceId != null && evidenceIds.includes(focusedEvidenceId);

    const startUtf16 = table.cpToUtf16[segStartCp];
    const endUtf16 = table.cpToUtf16[segEndCp];

    segments.push({
      startCp: segStartCp,
      endCp: segEndCp,
      startUtf16,
      endUtf16,
      text: originalText.slice(startUtf16, endUtf16),
      evidenceIds,
      criteria,
      isFocused,
    });
  }

  return {
    codePointLength: cpLen,
    utf16Length: originalText.length,
    validSpans,
    failures,
    segments,
  };
}
