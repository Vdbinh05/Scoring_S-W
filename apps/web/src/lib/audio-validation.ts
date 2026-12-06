/**
 * Strict client-side audio upload validator for Speaking Parts 1-3.
 * Enforces:
 * 1. Non-zero byte length.
 * 2. Explicit non-audio MIME rejection (never bypassed by .wav/.mp3 filename extensions).
 * 3. Binary container magic-byte signature verification (WAV/RIFF, WebM/EBML, Ogg, MP3/ID3/MPEG, MP4/M4A ftyp).
 */

export const SUPPORTED_AUDIO_UPLOAD_MIMES = new Set([
  'audio/webm',
  'audio/ogg',
  'audio/wav',
  'audio/x-wav',
  'audio/wave',
  'audio/mpeg',
  'audio/mp3',
  'audio/mp4',
  'audio/x-m4a',
]);

export type AudioContainerFormat = 'wav' | 'webm' | 'ogg' | 'mp3' | 'mp4';

export type AudioValidationResult =
  | { ok: true; format: AudioContainerFormat }
  | {
      ok: false;
      reasonCode: 'empty_file' | 'disallowed_mime' | 'invalid_magic_bytes';
    };

export function detectAudioMagicBytes(
  header: Uint8Array,
): AudioContainerFormat | null {
  if (header.length < 4) return null;

  // RIFF....WAVE
  if (
    header.length >= 12 &&
    header[0] === 0x52 &&
    header[1] === 0x49 &&
    header[2] === 0x46 &&
    header[3] === 0x46 &&
    header[8] === 0x57 &&
    header[9] === 0x41 &&
    header[10] === 0x56 &&
    header[11] === 0x45
  ) {
    return 'wav';
  }

  // WebM / Matroska EBML (1A 45 DF A3)
  if (
    header[0] === 0x1a &&
    header[1] === 0x45 &&
    header[2] === 0xdf &&
    header[3] === 0xa3
  ) {
    return 'webm';
  }

  // OggS (4F 67 67 53)
  if (
    header[0] === 0x4f &&
    header[1] === 0x67 &&
    header[2] === 0x67 &&
    header[3] === 0x53
  ) {
    return 'ogg';
  }

  // MP3: ID3 tag (49 44 33) or MPEG audio frame sync (FF Ex / FF Fx with non-zero layer)
  if (header[0] === 0x49 && header[1] === 0x44 && header[2] === 0x33) {
    return 'mp3';
  }
  if (
    header[0] === 0xff &&
    (header[1] & 0xe0) === 0xe0 &&
    (header[1] & 0x06) !== 0x00
  ) {
    return 'mp3';
  }

  // MP4 / M4A ISO BMFF 'ftyp' at offset 4..7
  if (
    header.length >= 8 &&
    header[4] === 0x66 &&
    header[5] === 0x74 &&
    header[6] === 0x79 &&
    header[7] === 0x70
  ) {
    return 'mp4';
  }

  return null;
}

export function validateAudioUploadMetadataAndHeader(params: {
  fileName: string;
  mimeType: string;
  byteSize: number;
  headerBytes: Uint8Array;
}): AudioValidationResult {
  if (params.byteSize <= 0 || params.headerBytes.length === 0) {
    return { ok: false, reasonCode: 'empty_file' };
  }

  const cleanMime = (params.mimeType || '').split(';')[0].trim().toLowerCase();
  const extOk = /\.(webm|ogg|wav|mp3|m4a|mp4)$/i.test(params.fileName);

  // If browser reports a specific MIME type (not empty and not generic octet-stream),
  // it MUST be in the supported audio MIME set regardless of file extension!
  if (cleanMime.length > 0 && cleanMime !== 'application/octet-stream') {
    if (!SUPPORTED_AUDIO_UPLOAD_MIMES.has(cleanMime)) {
      return { ok: false, reasonCode: 'disallowed_mime' };
    }
  } else if (!extOk) {
    return { ok: false, reasonCode: 'disallowed_mime' };
  }

  const detectedFormat = detectAudioMagicBytes(params.headerBytes);
  if (!detectedFormat) {
    return { ok: false, reasonCode: 'invalid_magic_bytes' };
  }

  return { ok: true, format: detectedFormat };
}
