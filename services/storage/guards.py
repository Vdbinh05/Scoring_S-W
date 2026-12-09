"""Private storage path traversal, strict audio container/PCM-duration validation, and RAII temp-file guards."""
from __future__ import annotations

import os
import re
import secrets
import struct
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

_SAFE_OBJECT_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_\-]{0,120}(\.[a-z0-9]{1,8})?$")
_SAFE_SUFFIX_RE = re.compile(r"^\.[a-z0-9]{1,8}$")

GROQ_FREE_MAX_AUDIO_BYTES: int = 25 * 1024 * 1024  # 25 MiB Free-tier Whisper ASR ceiling
AZURE_SHORT_PA_MAX_DURATION_MS: int = 30_000  # 30.0s short-audio REST Pronunciation Assessment ceiling

FORBIDDEN_POLYGLOT_SIGNATURES: tuple[bytes, ...] = (
    b"MZ",
    b"\x7fELF",
    b"PK\x03\x04",
    b"#!/",
    b"<script",
    b"<!doctype html",
    b"<html",
    b"<?php",
)

_ALLOWED_WAV_INITIAL_CHUNKS: frozenset[bytes] = frozenset(
    {b"fmt ", b"JUNK", b"LIST", b"bext", b"fact", b"PAD "}
)

_AUDIO_MIME_SYNONYMS: dict[str, set[str]] = {
    "audio/wav": {"audio/wav", "audio/x-wav", "audio/wave"},
    "audio/ogg": {"audio/ogg", "application/ogg"},
    "audio/webm": {"audio/webm"},
    "audio/flac": {"audio/flac", "audio/x-flac"},
    "audio/mpeg": {"audio/mpeg", "audio/mp3"},
}


class StorageGuardError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True, frozen=True)
class ValidatedAudioMetadata:
    content_type: str
    byte_length: int
    duration_ms: int | None
    sample_rate: int | None = None
    channels: int | None = None
    bits_per_sample: int | None = None
    codec_hint: str | None = None


def resolve_safe_private_path(storage_root: Path, object_key: str) -> Path:
    """Resolve `object_key` strictly inside `storage_root`, rejecting traversal or unsafe names."""
    if not _SAFE_OBJECT_KEY_RE.match(object_key) or ".." in object_key or "/" in object_key or "\\" in object_key:
        raise StorageGuardError("invalid_storage_path", "Unsafe storage object key rejected.")
    root_resolved = storage_root.resolve()
    candidate = (root_resolved / object_key).resolve()
    if candidate.parent != root_resolved:
        raise StorageGuardError("invalid_storage_path", "Storage path escaped private root.")
    return candidate


def _is_valid_id3_header(data: bytes) -> bool:
    if len(data) < 10 or data[:3] != b"ID3":
        return False
    if data[3] == 0xFF or data[4] == 0xFF:
        return False
    return all((b & 0x80) == 0 for b in data[6:10])


def _is_valid_mpeg_frame_sync(data: bytes, offset: int = 0) -> bool:
    if len(data) < offset + 4:
        return False
    b0, b1, b2 = data[offset], data[offset + 1], data[offset + 2]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return False
    version_bits = (b1 >> 3) & 0x03
    layer_bits = (b1 >> 1) & 0x03
    bitrate_idx = (b2 >> 4) & 0x0F
    srate_idx = (b2 >> 2) & 0x03
    if version_bits == 0x01 or layer_bits == 0x00:
        return False
    if bitrate_idx in {0x00, 0x0F} or srate_idx == 0x03:
        return False
    return True


def _parse_wav_pcm_chunks(data: bytes) -> tuple[int, int, int, int, int]:
    """Parse WAV `fmt ` and `data` subchunks -> `(audio_format, channels, sample_rate, bits_per_sample, duration_ms)`."""
    if len(data) <= 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise StorageGuardError("invalid_media_bytes", "WAV container is truncated or contains zero audio frames.")

    offset = 12
    fmt_info: tuple[int, int, int, int, int] | None = None
    data_payload_bytes = 0

    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", data, offset + 4)[0]
        chunk_start = offset + 8
        chunk_end = chunk_start + chunk_size

        if chunk_id == b"fmt ":
            if chunk_size < 16 or chunk_end > len(data):
                raise StorageGuardError("invalid_media_bytes", "WAV fmt subchunk is truncated or malformed.")
            audio_fmt, channels, sample_rate, _byte_rate, block_align, bits_per_sample = struct.unpack_from(
                "<HHIIHH", data, chunk_start
            )
            if channels < 1 or sample_rate < 1 or block_align < 1 or bits_per_sample < 1:
                raise StorageGuardError("invalid_media_bytes", "WAV fmt subchunk contains non-positive PCM parameters.")
            fmt_info = (audio_fmt, channels, sample_rate, block_align, bits_per_sample)
        elif chunk_id == b"data":
            if chunk_end > len(data) or chunk_size <= 0:
                raise StorageGuardError("invalid_media_bytes", "WAV data subchunk is truncated or empty (0 frames).")
            data_payload_bytes = chunk_size
            break

        padded_size = chunk_size + (chunk_size % 2)
        if padded_size < 0 or chunk_start + padded_size > len(data):
            break
        offset = chunk_start + padded_size

    if fmt_info is None or data_payload_bytes <= 0:
        raise StorageGuardError("invalid_media_bytes", "WAV container lacks valid fmt or non-empty data subchunk.")

    audio_fmt, channels, sample_rate, block_align, bits_per_sample = fmt_info
    frame_count = data_payload_bytes // block_align
    if frame_count <= 0:
        raise StorageGuardError("invalid_media_bytes", "WAV data subchunk has zero complete audio frames.")
    duration_ms = max(1, round((frame_count / float(sample_rate)) * 1000.0))
    return audio_fmt, channels, sample_rate, bits_per_sample, duration_ms


def verify_audio_magic_bytes(
    data: bytes,
    claimed_content_type: str,
    *,
    max_bytes: int = GROQ_FREE_MAX_AUDIO_BYTES,
) -> str:
    """Verify raw audio header magic bytes against claimed MIME type and block executable/HTML/video polyglots."""
    if len(data) < 12:
        raise StorageGuardError("invalid_media_bytes", "Uploaded audio payload is truncated or empty.")
    if max_bytes > 0 and len(data) > max_bytes:
        raise StorageGuardError(
            "audio_payload_too_large",
            f"Uploaded audio size ({len(data)} bytes) exceeds {max_bytes}-byte limit.",
        )

    head_lower = data[:64].lstrip().lower()
    for sig in FORBIDDEN_POLYGLOT_SIGNATURES:
        if data.startswith(sig) or head_lower.startswith(sig):
            raise StorageGuardError("malicious_media_signature", "Executable or markup signature rejected.")

    detected: str | None = None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        riff_size = int.from_bytes(data[4:8], "little")
        if len(data) < 16 or riff_size <= 4 or data[12:16] not in _ALLOWED_WAV_INITIAL_CHUNKS:
            raise StorageGuardError("invalid_media_bytes", "WAV RIFF header is truncated or empty.")
        if len(data) >= 44:
            _parse_wav_pcm_chunks(data)
        detected = "audio/wav"
    elif data[:4] == b"OggS":
        if len(data) < 14 or data[4] != 0x00:
            raise StorageGuardError("invalid_media_bytes", "Ogg container header is truncated or invalid.")
        detected = "audio/ogg"
    elif data[:4] == b"\x1a\x45\xdf\xa3":
        ebml_probe = data[:128].lower()
        if b"matroska" in ebml_probe:
            raise StorageGuardError(
                "unsupported_media_type",
                "Matroska video container rejected; only WebM audio containers are permitted.",
            )
        # EBML TrackType: 0x83 0x81 0x01 = video track, 0x83 0x81 0x02 = audio track
        if b"\x83\x81\x01" in data[:4096]:
            raise StorageGuardError(
                "unsupported_media_type",
                "Video tracks are forbidden in Speaking audio uploads.",
            )
        detected = "audio/webm"
    elif data[:4] == b"fLaC":
        detected = "audio/flac"
    elif _is_valid_id3_header(data) or _is_valid_mpeg_frame_sync(data, 0):
        detected = "audio/mpeg"

    if detected is None:
        raise StorageGuardError("unsupported_media_type", "Unrecognized or malformed audio container magic bytes.")

    normalized_claim = claimed_content_type.split(";")[0].strip().lower()
    if normalized_claim not in _AUDIO_MIME_SYNONYMS[detected]:
        raise StorageGuardError(
            "mime_magic_mismatch",
            f"Claimed Content-Type '{normalized_claim}' does not match detected magic bytes '{detected}'.",
        )
    return detected


def inspect_and_validate_audio_bytes(
    data: bytes,
    claimed_content_type: str,
    *,
    max_bytes: int = GROQ_FREE_MAX_AUDIO_BYTES,
    min_duration_ms: int = 100,
    max_duration_ms: int | None = None,
    declared_duration_ms: int | None = None,
    require_pcm_16khz_mono: bool = False,
    require_azure_pa_format: bool = False,
    allow_ffprobe: bool = True,
) -> ValidatedAudioMetadata:
    """Full-file audio container, codec, byte-size, and server-verified duration validator for ASR & Azure PA intake."""
    detected = verify_audio_magic_bytes(data, claimed_content_type, max_bytes=max_bytes)

    # C13-BE-07: Never blindly trust caller-supplied `declared_duration_ms` before container parsing!
    duration_ms: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bits_per_sample: int | None = None
    codec_hint: str | None = None

    if detected == "audio/wav":
        audio_fmt, channels, sample_rate, bits_per_sample, parsed_dur_ms = _parse_wav_pcm_chunks(data)
        duration_ms = parsed_dur_ms
        codec_hint = "pcm" if audio_fmt == 1 else f"wav_fmt_{audio_fmt}"
        if require_pcm_16khz_mono or require_azure_pa_format:
            if audio_fmt != 1 or sample_rate != 16000 or channels != 1 or bits_per_sample != 16:
                raise StorageGuardError(
                    "invalid_pcm_format",
                    "Azure Pronunciation Assessment WAV requires 16 kHz, 16-bit, mono PCM (fmt=1).",
                )
    elif detected == "audio/ogg":
        if len(data) < 36:
            raise StorageGuardError("invalid_media_bytes", "Ogg audio payload is truncated (< 36 bytes).")
        from services.storage.audio_probe import parse_ogg_duration_ms

        ogg_dur_ms, ogg_rate, ogg_channels, ogg_codec = parse_ogg_duration_ms(data)
        if ogg_codec == "opus" or b"OpusHead" in data[:128]:
            codec_hint = "opus"
        elif ogg_codec == "vorbis" or b"\x01vorbis" in data[:128]:
            codec_hint = "vorbis"
        else:
            raise StorageGuardError("unsupported_media_type", "Ogg container lacks OpusHead or Vorbis audio BOS header.")
        duration_ms = ogg_dur_ms
        sample_rate = ogg_rate
        channels = ogg_channels
        if require_pcm_16khz_mono:
            raise StorageGuardError("invalid_pcm_format", "16 kHz mono PCM WAV was explicitly required.")
        if require_azure_pa_format and codec_hint != "opus":
            raise StorageGuardError(
                "unsupported_media_type",
                "Azure short-audio Pronunciation Assessment accepts only PCM WAV or Ogg/Opus.",
            )
    elif detected in {"audio/webm", "audio/mpeg", "audio/flac"}:
        if require_pcm_16khz_mono or require_azure_pa_format:
            raise StorageGuardError(
                "unsupported_media_type",
                f"Container '{detected}' is not accepted by Azure short-audio Pronunciation Assessment (use WAV PCM or Ogg/Opus).",
            )
        suffix_for_probe = ".webm"
        if detected == "audio/webm":
            if len(data) < 32 or b"webm" not in data[:128].lower():
                raise StorageGuardError("invalid_media_bytes", "WebM container lacks valid EBML 'webm' DocType.")
            codec_hint = "webm_audio"
            suffix_for_probe = ".webm"
        elif detected == "audio/flac":
            if len(data) < 42:
                raise StorageGuardError("invalid_media_bytes", "FLAC container lacks complete 38-byte STREAMINFO header.")
            codec_hint = "flac"
            suffix_for_probe = ".flac"
        elif detected == "audio/mpeg":
            if data[:3] == b"ID3":
                tag_size = (
                    ((data[6] & 0x7F) << 21)
                    | ((data[7] & 0x7F) << 14)
                    | ((data[8] & 0x7F) << 7)
                    | (data[9] & 0x7F)
                )
                frame_off = 10 + tag_size
                if not _is_valid_mpeg_frame_sync(data, frame_off):
                    raise StorageGuardError(
                        "invalid_media_bytes",
                        "MP3 ID3 tag is not followed by a valid MPEG audio frame.",
                    )
            codec_hint = "mp3"
            suffix_for_probe = ".mp3"

        if allow_ffprobe and declared_duration_ms is None:
            from services.storage.audio_probe import probe_audio_ffprobe

            ff_dur, ff_sr, ff_ch, ff_codec = probe_audio_ffprobe(data, suffix=suffix_for_probe)
            if ff_dur is not None:
                duration_ms = ff_dur
            if ff_sr is not None:
                sample_rate = ff_sr
            if ff_ch is not None:
                channels = ff_ch
            if ff_codec is not None:
                codec_hint = ff_codec

    # CRITICAL FAIL-CLOSED GUARD (C13-BE-07): never allow unverified container duration to bypass ceilings or Azure PA
    if (max_duration_ms is not None or require_azure_pa_format) and duration_ms is None:
        raise StorageGuardError(
            "audio_duration_unverifiable",
            "Audio duration could not be server-verified; refusing to bypass duration ceiling.",
        )

    if duration_ms is not None:
        if duration_ms < min_duration_ms:
            raise StorageGuardError(
                "audio_too_short",
                f"Audio duration ({duration_ms} ms) is shorter than minimum {min_duration_ms} ms.",
            )
        if max_duration_ms is not None and duration_ms > max_duration_ms:
            raise StorageGuardError(
                "audio_duration_exceeded",
                f"Audio duration ({duration_ms} ms) exceeds maximum {max_duration_ms} ms.",
            )

    return ValidatedAudioMetadata(
        content_type=detected,
        byte_length=len(data),
        duration_ms=duration_ms,
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=bits_per_sample,
        codec_hint=codec_hint,
    )


class ManagedTempAudioFile:
    """RAII context manager confining temporary audio files inside `PRIVATE_STORAGE_DIR` with guaranteed unlink."""

    __slots__ = ("_data", "_path", "_storage_root")

    def __init__(
        self,
        storage_root: Path,
        data: bytes,
        *,
        suffix: str = ".wav",
        object_key: str | None = None,
    ) -> None:
        clean_suffix = suffix.strip().lower()
        if not _SAFE_SUFFIX_RE.match(clean_suffix):
            raise StorageGuardError("invalid_storage_path", f"Unsafe temp audio suffix '{suffix}'.")
        if not data:
            raise StorageGuardError("invalid_media_bytes", "Refusing to materialize empty temporary audio file.")
        self._storage_root = storage_root
        self._storage_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._storage_root, 0o700)
        except OSError:
            pass
        key = object_key if object_key is not None else f"tmp_audio_{secrets.token_hex(16)}{clean_suffix}"
        self._path = resolve_safe_private_path(self._storage_root, key)
        self._data = data

    @property
    def path(self) -> Path:
        return self._path

    def _materialize(self) -> Path:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(self._path, flags, 0o600)
        try:
            os.write(fd, self._data)
        finally:
            os.close(fd)
        try:
            os.chmod(self._path, 0o600)
        except OSError:
            pass
        return self._path

    def cleanup(self) -> None:
        try:
            self._path.unlink(missing_ok=True)
        except OSError:
            pass

    def __enter__(self) -> ManagedTempAudioFile:
        try:
            self._materialize()
        except BaseException:
            self.cleanup()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.cleanup()

    async def __aenter__(self) -> ManagedTempAudioFile:
        return self.__enter__()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.cleanup()
