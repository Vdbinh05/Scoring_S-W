/**
 * Media probing, IndexedDB audio blob persistence, F05 visual asset dimension verifier,
 * synthetic offline WAV generator, and monotonic/deadline session timer engine.
 *
 * Remediates V2-11 (no hardcoded 01:36 duration), V2-13 (no interval timer drift/leaks),
 * and F05 private visual verification guidance (150..3072px, <=4,194,304 total pixels).
 */

import type { StimulusKind } from '@/contracts/v2/sw-api-v2.types';
import {
  SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
  SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
} from '@/contracts/v2/validators';
import { detectAudioMagicBytes } from '@/lib/audio-validation';
import { formatMinutesSeconds } from '@/lib/draft-idempotency';
import { sha256BytesSync } from '@/services/security-utils';

export type SupportedAudioMimeV2 =
  | 'audio/wav'
  | 'audio/ogg'
  | 'audio/webm'
  | 'audio/flac'
  | 'audio/mpeg';

export interface ProbedAudioResult {
  readonly ok: true;
  readonly mediaType: SupportedAudioMimeV2;
  readonly byteLength: number;
  readonly sha256: string;
  readonly durationMs: number | null;
  readonly durationVerified: boolean;
  readonly displayDuration: string;
  readonly paShortAudioEligible: boolean;
}

export interface ProbedAudioFailure {
  readonly ok: false;
  readonly reasonCode:
    | 'empty_file'
    | 'oversize_file'
    | 'disallowed_mime'
    | 'invalid_magic_bytes';
  readonly messageVi: string;
}

export type AudioProbeOutcome = ProbedAudioResult | ProbedAudioFailure;

function isFlacHeader(header: Uint8Array): boolean {
  return (
    header.length >= 4 &&
    header[0] === 0x66 &&
    header[1] === 0x4c &&
    header[2] === 0x61 &&
    header[3] === 0x43
  );
}

/**
 * Parses exact PCM WAV duration from RIFF fmt/data chunks so WAV files yield deterministic
 * verified millisecond duration in both Node/Vitest and headless/real browsers.
 */
export function parseWavDurationMs(bytes: Uint8Array): number | null {
  if (bytes.length < 44) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (
    bytes[0] !== 0x52 ||
    bytes[1] !== 0x49 ||
    bytes[2] !== 0x46 ||
    bytes[3] !== 0x46 ||
    bytes[8] !== 0x57 ||
    bytes[9] !== 0x41 ||
    bytes[10] !== 0x56 ||
    bytes[11] !== 0x45
  ) {
    return null;
  }

  let byteRate = 0;
  let dataBytes = 0;
  let offset = 12;

  while (offset + 8 <= bytes.length) {
    const id = String.fromCharCode(
      bytes[offset],
      bytes[offset + 1],
      bytes[offset + 2],
      bytes[offset + 3],
    );
    const chunkSize = view.getUint32(offset + 4, true);
    const bodyStart = offset + 8;
    if (id === 'fmt ' && chunkSize >= 16 && bodyStart + 16 <= bytes.length) {
      byteRate = view.getUint32(bodyStart + 8, true);
    } else if (id === 'data') {
      dataBytes = Math.min(chunkSize, Math.max(0, bytes.length - bodyStart));
      break;
    }
    offset = bodyStart + chunkSize + (chunkSize % 2);
  }

  if (byteRate <= 0 || dataBytes <= 0) return null;
  const ms = Math.round((dataBytes / byteRate) * 1000);
  return ms > 0 ? ms : null;
}

async function probeBrowserAudioElementDurationMs(blob: Blob): Promise<number | null> {
  if (typeof window === 'undefined' || typeof Audio === 'undefined') {
    return null;
  }
  const url = URL.createObjectURL(blob);
  try {
    const ms = await new Promise<number | null>((resolve) => {
      const audio = new Audio();
      const timer = setTimeout(() => {
        cleanup();
        resolve(null);
      }, 2500);
      const cleanup = () => {
        clearTimeout(timer);
        audio.onloadedmetadata = null;
        audio.onerror = null;
        audio.src = '';
      };
      audio.preload = 'metadata';
      audio.onloadedmetadata = () => {
        const d = audio.duration;
        cleanup();
        if (typeof d === 'number' && Number.isFinite(d) && d > 0) {
          resolve(Math.round(d * 1000));
        } else {
          resolve(null);
        }
      };
      audio.onerror = () => {
        cleanup();
        resolve(null);
      };
      audio.src = url;
    });
    return ms;
  } finally {
    try {
      URL.revokeObjectURL(url);
    } catch {
      // ignore
    }
  }
}

export function formatDurationMsOrUnknown(durationMs: number | null): string {
  if (durationMs === null || !Number.isFinite(durationMs) || durationMs <= 0) {
    return 'Chờ máy chủ xác minh thời lượng';
  }
  const secs = Math.max(1, Math.round(durationMs / 1000));
  return formatMinutesSeconds(secs);
}

export async function probeAndValidateAudioBlob(params: {
  blob: Blob;
  fileName?: string;
  recordedDurationFallbackMs?: number | null;
}): Promise<AudioProbeOutcome> {
  const byteLength = params.blob.size;
  if (byteLength <= 0) {
    return {
      ok: false,
      reasonCode: 'empty_file',
      messageVi: 'Tệp âm thanh rỗng (0 byte). Vui lòng thu âm lại hoặc chọn tệp hợp lệ.',
    };
  }
  if (byteLength > SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES) {
    return {
      ok: false,
      reasonCode: 'oversize_file',
      messageVi: 'Tệp âm thanh vượt giới hạn 25 MiB (26.214.400 bytes) của máy chủ.',
    };
  }

  const cleanMime = (params.blob.type || '').split(';')[0].trim().toLowerCase();
  const allowedMimes = new Set([
    '',
    'application/octet-stream',
    'audio/wav',
    'audio/x-wav',
    'audio/wave',
    'audio/ogg',
    'audio/webm',
    'audio/flac',
    'audio/x-flac',
    'audio/mpeg',
    'audio/mp3',
    'audio/mp4',
    'audio/x-m4a',
  ]);
  if (!allowedMimes.has(cleanMime)) {
    return {
      ok: false,
      reasonCode: 'disallowed_mime',
      messageVi: `Định dạng tệp không phải âm thanh được hỗ trợ (${cleanMime}). Chỉ chấp nhận WAV, WebM, OGG, FLAC hoặc MP3.`,
    };
  }

  const buf = new Uint8Array(await params.blob.arrayBuffer());
  const header = buf.subarray(0, 32);
  const magic = detectAudioMagicBytes(header);
  const flac = !magic && isFlacHeader(header);

  if (!magic && !flac) {
    return {
      ok: false,
      reasonCode: 'invalid_magic_bytes',
      messageVi:
        'Chữ ký nhị phân của tệp không khớp định dạng âm thanh thật (WAV/WebM/OGG/FLAC/MP3).',
    };
  }

  let mediaType: SupportedAudioMimeV2 = 'audio/webm';
  if (flac) mediaType = 'audio/flac';
  else if (magic === 'wav') mediaType = 'audio/wav';
  else if (magic === 'ogg') mediaType = 'audio/ogg';
  else if (magic === 'mp3' || magic === 'mp4') mediaType = 'audio/mpeg';
  else mediaType = 'audio/webm';

  let durationMs: number | null = null;
  let durationVerified = false;

  if (magic === 'wav') {
    durationMs = parseWavDurationMs(buf);
    if (durationMs !== null) {
      durationVerified = true;
    }
  }
  if (durationMs === null) {
    const browserMs = await probeBrowserAudioElementDurationMs(params.blob);
    if (browserMs !== null) {
      durationMs = browserMs;
      durationVerified = true;
    } else if (
      typeof params.recordedDurationFallbackMs === 'number' &&
      params.recordedDurationFallbackMs > 0
    ) {
      durationMs = Math.round(params.recordedDurationFallbackMs);
      durationVerified = false;
    }
  }

  const sha256 = sha256BytesSync(buf);
  const paShortAudioEligible =
    durationMs !== null ? durationMs > 0 && durationMs <= 30_000 : true;

  return {
    ok: true,
    mediaType,
    byteLength,
    sha256,
    durationMs,
    durationVerified,
    displayDuration: formatDurationMsOrUnknown(durationMs),
    paShortAudioEligible,
  };
}

/**
 * Generates a real valid 16-bit PCM mono WAV blob for explicitly labeled offline fixture
 * demonstration (never represented as real microphone capture).
 */
export function createSyntheticWavBlob(durationSeconds = 4, freqHz = 330): Blob {
  const sampleRate = 8000;
  const totalSamples = Math.max(800, Math.floor(sampleRate * durationSeconds));
  const dataBytes = totalSamples * 2;
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);

  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i += 1) {
      view.setUint8(off + i, s.charCodeAt(i));
    }
  };

  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, dataBytes, true);

  for (let i = 0; i < totalSamples; i += 1) {
    const t = i / sampleRate;
    const envelope = Math.min(1, i / 400) * Math.min(1, (totalSamples - i) / 400);
    const sample = Math.round(Math.sin(2 * Math.PI * freqHz * t) * 5200 * envelope);
    view.setInt16(44 + i * 2, sample, true);
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

/* ==========================================================================
   F05 Academic Task 1 Visual Image Preflight (Zero Byte Mutation!)
   ========================================================================== */

export interface ProbedVisualImageResult {
  readonly ok: true;
  readonly mediaType: 'image/png' | 'image/jpeg' | 'image/webp';
  readonly byteLength: number;
  readonly sha256: string;
  readonly widthPx: number;
  readonly heightPx: number;
  readonly meetsF05DimensionBounds: boolean;
  readonly isF05VerifierSupportedKind: boolean;
  readonly f05GuidanceNoteVi: string;
}

export interface ProbedVisualImageFailure {
  readonly ok: false;
  readonly reasonCode: 'empty_image' | 'oversize_image' | 'unsupported_image_format';
  readonly messageVi: string;
}

export type VisualImageProbeOutcome =
  | ProbedVisualImageResult
  | ProbedVisualImageFailure;

function parseImageDimensionsFromBytes(bytes: Uint8Array): {
  mediaType: 'image/png' | 'image/jpeg' | 'image/webp';
  width: number;
  height: number;
} | null {
  // PNG: 89 50 4E 47 0D 0A 1A 0A + IHDR width/height at 16..23
  if (
    bytes.length >= 24 &&
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47
  ) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    return {
      mediaType: 'image/png',
      width: view.getUint32(16, false),
      height: view.getUint32(20, false),
    };
  }

  // JPEG: FF D8 ... SOF0/SOF1/SOF2 markers
  if (bytes.length >= 4 && bytes[0] === 0xff && bytes[1] === 0xd8) {
    let offset = 2;
    while (offset + 9 < bytes.length) {
      if (bytes[offset] !== 0xff) {
        offset += 1;
        continue;
      }
      const marker = bytes[offset + 1];
      if (marker === 0xff) {
        offset += 1;
        continue;
      }
      if (marker === 0xd8 || marker === 0xd9) {
        offset += 2;
        continue;
      }
      const len = (bytes[offset + 2] << 8) | bytes[offset + 3];
      if (len < 2) break;
      if (
        (marker >= 0xc0 && marker <= 0xc3) ||
        (marker >= 0xc5 && marker <= 0xc7) ||
        (marker >= 0xc9 && marker <= 0xcb) ||
        (marker >= 0xcd && marker <= 0xcf)
      ) {
        const height = (bytes[offset + 5] << 8) | bytes[offset + 6];
        const width = (bytes[offset + 7] << 8) | bytes[offset + 8];
        return { mediaType: 'image/jpeg', width, height };
      }
      offset += 2 + len;
    }
  }

  // WebP: RIFF....WEBP
  if (
    bytes.length >= 30 &&
    bytes[0] === 0x52 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x46 &&
    bytes[8] === 0x57 &&
    bytes[9] === 0x45 &&
    bytes[10] === 0x42 &&
    bytes[11] === 0x50
  ) {
    const chunk = String.fromCharCode(bytes[12], bytes[13], bytes[14], bytes[15]);
    if (chunk === 'VP8X') {
      const width = 1 + (bytes[24] | (bytes[25] << 8) | (bytes[26] << 16));
      const height = 1 + (bytes[27] | (bytes[28] << 8) | (bytes[29] << 16));
      return { mediaType: 'image/webp', width, height };
    }
    if (chunk === 'VP8 ' && bytes.length >= 30) {
      const width = (bytes[26] | (bytes[27] << 8)) & 0x3fff;
      const height = (bytes[28] | (bytes[29] << 8)) & 0x3fff;
      return { mediaType: 'image/webp', width, height };
    }
    if (chunk === 'VP8L' && bytes.length >= 25) {
      const b0 = bytes[21];
      const b1 = bytes[22];
      const b2 = bytes[23];
      const b3 = bytes[24];
      const width = 1 + (((b1 & 0x3f) << 8) | b0);
      const height = 1 + (((b3 & 0x0f) << 10) | (b2 << 2) | ((b1 & 0xc0) >> 6));
      return { mediaType: 'image/webp', width, height };
    }
  }

  return null;
}

export async function probeAndValidateVisualImage(params: {
  blob: Blob;
  stimulusKind: StimulusKind;
}): Promise<VisualImageProbeOutcome> {
  if (params.blob.size <= 0) {
    return {
      ok: false,
      reasonCode: 'empty_image',
      messageVi: 'Tệp ảnh biểu đồ đang rỗng (0 byte).',
    };
  }
  if (params.blob.size > SW_API_V2_VISUAL_ASSET_LIMIT_BYTES) {
    return {
      ok: false,
      reasonCode: 'oversize_image',
      messageVi: 'Tệp ảnh vượt giới hạn 5 MiB (5.242.880 bytes) của máy chủ.',
    };
  }

  const bytes = new Uint8Array(await params.blob.arrayBuffer());
  const parsed = parseImageDimensionsFromBytes(bytes);
  if (!parsed || parsed.width <= 0 || parsed.height <= 0) {
    return {
      ok: false,
      reasonCode: 'unsupported_image_format',
      messageVi:
        'Chỉ nhận ảnh tĩnh PNG, JPEG hoặc WebP hợp lệ (không nhận SVG, PDF hay tệp đổi đuôi).',
    };
  }

  const totalPixels = parsed.width * parsed.height;
  const meetsF05DimensionBounds =
    parsed.width >= 150 &&
    parsed.height >= 150 &&
    parsed.width <= 3072 &&
    parsed.height <= 3072 &&
    totalPixels <= 4_194_304;

  const isF05VerifierSupportedKind =
    params.stimulusKind === 'bar_chart' ||
    params.stimulusKind === 'line_graph' ||
    params.stimulusKind === 'table';

  let f05GuidanceNoteVi =
    'Ảnh đủ kích thước chuẩn cho bộ xác minh cục bộ (biểu đồ cột đơn, đường đơn hoặc bảng số rõ trục và đơn vị; vui lòng nhập lại đề bài bằng chữ).';
  if (!meetsF05DimensionBounds) {
    f05GuidanceNoteVi =
      'Ảnh vẫn có thể tải lên, nhưng kích thước nằm ngoài khung xác minh pixel (150-3072px mỗi cạnh, tối đa 4,19 triệu điểm ảnh) nên tiêu chí TA và điểm tổng có thể giữ Chưa chấm.';
  } else if (!isF05VerifierSupportedKind) {
    f05GuidanceNoteVi =
      'Dạng biểu đồ tròn / bản đồ / quy trình / đa chuỗi hiện chưa có bộ đọc pixel tự động: máy chủ vẫn chấm đầy đủ CC, LR, GRA và giữ trung thực TA cùng điểm tổng ở mức Chưa chấm.';
  }

  return {
    ok: true,
    mediaType: parsed.mediaType,
    byteLength: params.blob.size,
    sha256: sha256BytesSync(bytes),
    widthPx: parsed.width,
    heightPx: parsed.height,
    meetsF05DimensionBounds,
    isF05VerifierSupportedKind,
    f05GuidanceNoteVi,
  };
}

/* ==========================================================================
   Owner-Scoped IndexedDB Audio Blob Store (No localStorage Base64 Bloat)
   ========================================================================== */

interface StoredAudioBlobRecord {
  readonly key: string;
  readonly ownerNamespace: string;
  readonly blob: Blob;
  readonly mediaType: string;
  readonly sha256: string;
  readonly durationMs: number | null;
  readonly updatedAtMs: number;
}

const IDB_NAME = 'lumiband_v3_media_store';
const IDB_STORE = 'audio_blobs';

export class ScopedAudioBlobRepository {
  private buildKey(ownerNamespace: string, blobId: string): string {
    return `${ownerNamespace}::${blobId}`;
  }

  private openDb(): Promise<IDBDatabase | null> {
    if (typeof indexedDB === 'undefined') {
      return Promise.resolve(null);
    }
    return new Promise((resolve) => {
      try {
        const req = indexedDB.open(IDB_NAME, 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            const store = db.createObjectStore(IDB_STORE, { keyPath: 'key' });
            store.createIndex('ownerNamespace', 'ownerNamespace', { unique: false });
          }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
        req.onblocked = () => resolve(null);
      } catch {
        resolve(null);
      }
    });
  }

  async putBlob(params: {
    ownerNamespace: string;
    blobId: string;
    blob: Blob;
    mediaType: string;
    sha256: string;
    durationMs: number | null;
  }): Promise<{ durable: boolean }> {
    const key = this.buildKey(params.ownerNamespace, params.blobId);
    const record: StoredAudioBlobRecord = {
      key,
      ownerNamespace: params.ownerNamespace,
      blob: params.blob,
      mediaType: params.mediaType,
      sha256: params.sha256,
      durationMs: params.durationMs,
      updatedAtMs: Date.now(),
    };
    const db = await this.openDb();
    if (!db) {
      return { durable: false };
    }
    try {
      await new Promise<void>((resolve, reject) => {
        const tx = db.transaction(IDB_STORE, 'readwrite');
        tx.objectStore(IDB_STORE).put(record);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error ?? new Error('IDB put failed'));
        tx.onabort = () => reject(tx.error ?? new Error('IDB put aborted'));
      });
      const persisted = await this.getBlob(params.ownerNamespace, params.blobId);
      return { durable: persisted?.sha256 === record.sha256 && persisted.blob.size === record.blob.size };
    } catch {
      return { durable: false };
    } finally {
      db.close();
    }
  }

  async getBlob(
    ownerNamespace: string,
    blobId: string,
  ): Promise<StoredAudioBlobRecord | null> {
    const key = this.buildKey(ownerNamespace, blobId);
    const db = await this.openDb();
    if (!db) return null;
    try {
      const found = await new Promise<StoredAudioBlobRecord | undefined>((resolve, reject) => {
        const tx = db.transaction(IDB_STORE, 'readonly');
        const req = tx.objectStore(IDB_STORE).get(key);
        tx.oncomplete = () => resolve(req.result as StoredAudioBlobRecord | undefined);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
      if (!found || found.key !== key || found.ownerNamespace !== ownerNamespace
        || !(found.blob instanceof Blob) || !found.blob.size || typeof found.sha256 !== 'string'
        || typeof found.mediaType !== 'string'
        || (found.durationMs !== null && (!Number.isFinite(found.durationMs) || found.durationMs <= 0))) return null;
      const hash = sha256BytesSync(new Uint8Array(await found.blob.arrayBuffer()));
      return hash === found.sha256 ? found : null;
    } catch {
      return null;
    } finally {
      db.close();
    }
  }

  async deleteBlob(ownerNamespace: string, blobId: string): Promise<void> {
    const db = await this.openDb();
    if (!db) return;
    try {
      await new Promise<void>((resolve) => {
        const tx = db.transaction(IDB_STORE, 'readwrite');
        tx.objectStore(IDB_STORE).delete(this.buildKey(ownerNamespace, blobId));
        tx.oncomplete = tx.onabort = tx.onerror = () => resolve();
      });
    } finally {
      db.close();
    }
  }

  async deleteOwnerNamespace(ownerNamespace: string): Promise<void> {
    const db = await this.openDb();
    if (!db) return;
    try {
      await new Promise<void>((resolve) => {
        const tx = db.transaction(IDB_STORE, 'readwrite');
        const store = tx.objectStore(IDB_STORE);
        const idx = store.index('ownerNamespace');
        const req = idx.openKeyCursor(IDBKeyRange.only(ownerNamespace));
        req.onsuccess = () => {
          const cursor = req.result;
          if (cursor) {
            store.delete(cursor.primaryKey);
            cursor.continue();
          }
        };
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
        tx.onabort = () => resolve();
      });
      db.close();
    } catch {
      db.close();
    }
  }
}

/* ==========================================================================
   Session-Owned Deadline & Elapsed Timer Engine (Remediates V2-13)
   ========================================================================== */

export interface TimerSnapshot {
  readonly timerId: string;
  readonly mode: 'countdown_practice' | 'countdown_strict_exam' | 'stopwatch';
  readonly running: boolean;
  readonly expired: boolean;
  readonly remainingSeconds: number;
  readonly elapsedSeconds: number;
  readonly label: string;
  readonly deadlineAtMs: number | null;
}

interface InternalTimerEntry {
  timerId: string;
  ownerNamespace: string;
  mode: 'countdown_practice' | 'countdown_strict_exam' | 'stopwatch';
  durationMs: number;
  accumulatedElapsedMs: number;
  startedAtWallMs: number | null;
  deadlineAtWallMs: number | null;
  running: boolean;
  expired: boolean;
}

export class SessionTimerEngine {
  private entries = new Map<string, InternalTimerEntry>();
  private nowFn: () => number;

  constructor(nowFn?: () => number) {
    this.nowFn = nowFn ?? (() => Date.now());
  }

  ensureTimer(params: {
    ownerNamespace: string;
    timerId: string;
    mode: 'countdown_practice' | 'countdown_strict_exam' | 'stopwatch';
    durationSeconds: number;
    restoredDeadlineAtMs?: number | null;
    restoredElapsedMs?: number;
  }): TimerSnapshot {
    const key = `${params.ownerNamespace}::${params.timerId}`;
    let entry = this.entries.get(key);
    if (!entry) {
      const durationMs = Math.max(1000, params.durationSeconds * 1000);
      const hasDeadline =
        params.mode === 'countdown_strict_exam' &&
        typeof params.restoredDeadlineAtMs === 'number' &&
        params.restoredDeadlineAtMs > 0;
      const now = this.nowFn();
      entry = {
        timerId: params.timerId,
        ownerNamespace: params.ownerNamespace,
        mode: params.mode,
        durationMs,
        accumulatedElapsedMs: Math.max(0, params.restoredElapsedMs ?? 0),
        startedAtWallMs: hasDeadline ? now : null,
        deadlineAtWallMs: hasDeadline ? params.restoredDeadlineAtMs! : null,
        running: hasDeadline ? params.restoredDeadlineAtMs! > now : false,
        expired: hasDeadline ? params.restoredDeadlineAtMs! <= now : false,
      };
      this.entries.set(key, entry);
    }
    return this.getSnapshot(params.ownerNamespace, params.timerId);
  }

  start(ownerNamespace: string, timerId: string): TimerSnapshot {
    const key = `${ownerNamespace}::${timerId}`;
    const entry = this.entries.get(key);
    if (!entry || entry.running || entry.expired) {
      return this.getSnapshot(ownerNamespace, timerId);
    }
    const now = this.nowFn();
    entry.running = true;
    entry.startedAtWallMs = now;
    if (entry.mode === 'countdown_strict_exam' && entry.deadlineAtWallMs === null) {
      const remaining = Math.max(0, entry.durationMs - entry.accumulatedElapsedMs);
      entry.deadlineAtWallMs = now + remaining;
    }
    return this.getSnapshot(ownerNamespace, timerId);
  }

  pause(ownerNamespace: string, timerId: string): TimerSnapshot {
    const key = `${ownerNamespace}::${timerId}`;
    const entry = this.entries.get(key);
    if (!entry || !entry.running || entry.mode === 'countdown_strict_exam') {
      return this.getSnapshot(ownerNamespace, timerId);
    }
    const now = this.nowFn();
    if (entry.startedAtWallMs !== null) {
      entry.accumulatedElapsedMs += Math.max(0, now - entry.startedAtWallMs);
    }
    entry.startedAtWallMs = null;
    entry.running = false;
    return this.getSnapshot(ownerNamespace, timerId);
  }

  reset(ownerNamespace: string, timerId: string, durationSeconds?: number): TimerSnapshot {
    const key = `${ownerNamespace}::${timerId}`;
    const entry = this.entries.get(key);
    if (!entry) return this.getSnapshot(ownerNamespace, timerId);
    if (typeof durationSeconds === 'number' && durationSeconds > 0) {
      entry.durationMs = durationSeconds * 1000;
    }
    entry.accumulatedElapsedMs = 0;
    entry.startedAtWallMs = null;
    entry.deadlineAtWallMs = null;
    entry.running = false;
    entry.expired = false;
    return this.getSnapshot(ownerNamespace, timerId);
  }

  clearOwner(ownerNamespace: string): void {
    for (const [k, entry] of this.entries.entries()) {
      if (entry.ownerNamespace === ownerNamespace) {
        this.entries.delete(k);
      }
    }
  }

  getSnapshot(ownerNamespace: string, timerId: string): TimerSnapshot {
    const key = `${ownerNamespace}::${timerId}`;
    const entry = this.entries.get(key);
    if (!entry) {
      return {
        timerId,
        mode: 'countdown_practice',
        running: false,
        expired: false,
        remainingSeconds: 0,
        elapsedSeconds: 0,
        label: '00:00',
        deadlineAtMs: null,
      };
    }

    const now = this.nowFn();
    if (entry.mode === 'countdown_strict_exam' && entry.deadlineAtWallMs !== null) {
      const remMs = Math.max(0, entry.deadlineAtWallMs - now);
      if (remMs === 0) {
        entry.running = false;
        entry.expired = true;
      }
      const remSec = Math.ceil(remMs / 1000);
      const elapsedSec = Math.max(
        0,
        Math.floor((entry.durationMs - remMs) / 1000),
      );
      return {
        timerId: entry.timerId,
        mode: entry.mode,
        running: entry.running,
        expired: entry.expired,
        remainingSeconds: remSec,
        elapsedSeconds: elapsedSec,
        label: formatMinutesSeconds(remSec),
        deadlineAtMs: entry.deadlineAtWallMs,
      };
    }

    const liveDelta =
      entry.running && entry.startedAtWallMs !== null
        ? Math.max(0, now - entry.startedAtWallMs)
        : 0;
    const totalElapsedMs = entry.accumulatedElapsedMs + liveDelta;

    if (entry.mode === 'stopwatch') {
      const elapsedSec = Math.floor(totalElapsedMs / 1000);
      return {
        timerId: entry.timerId,
        mode: entry.mode,
        running: entry.running,
        expired: false,
        remainingSeconds: 0,
        elapsedSeconds: elapsedSec,
        label: formatMinutesSeconds(elapsedSec),
        deadlineAtMs: null,
      };
    }

    const remMs = Math.max(0, entry.durationMs - totalElapsedMs);
    if (remMs === 0 && entry.running) {
      entry.accumulatedElapsedMs = entry.durationMs;
      entry.startedAtWallMs = null;
      entry.running = false;
      entry.expired = true;
    }
    const remSec = Math.ceil(remMs / 1000);
    return {
      timerId: entry.timerId,
      mode: entry.mode,
      running: entry.running,
      expired: entry.expired,
      remainingSeconds: remSec,
      elapsedSeconds: Math.floor(totalElapsedMs / 1000),
      label: formatMinutesSeconds(remSec),
      deadlineAtMs: null,
    };
  }
}
