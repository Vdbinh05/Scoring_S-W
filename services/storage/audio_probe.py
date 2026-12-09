"""Pure-Python Ogg/Opus & Vorbis granule duration parser, bounded optional `ffprobe` verifier,
Azure PA short-audio eligibility classifier, and private audio storage helpers (`C13-BE-07`).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NamedTuple

from app.db.models import PrivacyReceipt
from app.ids import utc_now, uuid7_str
from sqlalchemy.ext.asyncio import AsyncSession

from services.storage.guards import (
    AZURE_SHORT_PA_MAX_DURATION_MS,
    GROQ_FREE_MAX_AUDIO_BYTES,
    ManagedTempAudioFile,
    StorageGuardError,
    inspect_and_validate_audio_bytes,
    resolve_safe_private_path,
)

AudioMediaTypeLiteral = Literal["audio/wav", "audio/ogg", "audio/webm", "audio/flac", "audio/mpeg"]
PaModeSupportedLiteral = Literal["short_rest", "chunked_unscripted_rest_gated", "ineligible"]

_MEDIA_TYPE_TO_SUFFIX: dict[str, str] = {
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
    "audio/mpeg": ".mp3",
}


def _build_ogg_crc_table() -> tuple[int, ...]:
    table: list[int] = []
    for idx in range(256):
        reg = idx << 24
        for _ in range(8):
            if reg & 0x80000000:
                reg = ((reg << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                reg = (reg << 1) & 0xFFFFFFFF
        table.append(reg)
    return tuple(table)


_OGG_CRC_TABLE: tuple[int, ...] = _build_ogg_crc_table()


def compute_ogg_crc32(page_with_zero_crc: bytes) -> int:
    """Compute direct RFC 3533 Ogg CRC-32 (`poly=0x04C11DB7`, `init=0`, `xorout=0`)."""
    crc = 0
    for byte_val in page_with_zero_crc:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _OGG_CRC_TABLE[((crc >> 24) ^ byte_val) & 0xFF]
    return crc


def _build_ogg_page(
    *,
    header_type: int,
    granule_pos: int,
    serial: int,
    page_seq: int,
    payload: bytes,
) -> bytes:
    lacing_vals: list[int] = []
    rem = len(payload)
    while rem >= 255:
        lacing_vals.append(255)
        rem -= 255
    lacing_vals.append(rem)
    if len(lacing_vals) > 255:
        raise ValueError("Synthetic Ogg page exceeds 255 lacing segments.")
    lacing = bytes(lacing_vals)
    header_zero_crc = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        0,
        header_type & 0xFF,
        int(granule_pos),
        serial & 0xFFFFFFFF,
        page_seq & 0xFFFFFFFF,
        0,
        len(lacing),
    )
    zero_page = header_zero_crc + lacing + payload
    crc = compute_ogg_crc32(zero_page)
    header_with_crc = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        0,
        header_type & 0xFF,
        int(granule_pos),
        serial & 0xFFFFFFFF,
        page_seq & 0xFFFFFFFF,
        crc,
        len(lacing),
    )
    return header_with_crc + lacing + payload


def synthesize_ogg_opus_bytes(
    *,
    duration_ms: int,
    channels: int = 1,
    input_sample_rate: int = 48000,
    pre_skip: int = 312,
    valid_granule: bool = True,
    serial: int = 0x53573137,
) -> bytes:
    """Deterministically synthesize RFC 7845 Ogg/Opus bytes in memory with valid Ogg CRC-32."""
    if channels < 1 or channels > 2:
        raise ValueError("Synthetic Ogg/Opus channels must be 1 or 2.")
    if duration_ms < 0:
        raise ValueError("duration_ms must be >= 0.")

    # 1. BOS page: 19-byte OpusHead (version=1, channels, pre_skip, input_sample_rate, gain=0, mapping_family=0)
    opus_head = struct.pack(
        "<8sBBHIhB",
        b"OpusHead",
        1,
        channels,
        pre_skip,
        input_sample_rate,
        0,
        0,
    )
    bos_page = _build_ogg_page(
        header_type=0x02,
        granule_pos=0,
        serial=serial,
        page_seq=0,
        payload=opus_head,
    )

    # 2. Comment header page: OpusTags
    vendor = b"sw-synthetic-opus"
    opus_tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
    tags_page = _build_ogg_page(
        header_type=0x00,
        granule_pos=0,
        serial=serial,
        page_seq=1,
        payload=opus_tags,
    )

    # 3. Audio EOS page: Opus always clocks granule position at 48,000 Hz
    if valid_granule:
        samples_48k = max(0, round((duration_ms / 1000.0) * 48000.0))
        eos_granule = (pre_skip + samples_48k) if samples_48k > 0 else 0
    else:
        eos_granule = -1

    # Minimal 3-byte silent Opus CELT frame packet
    silent_opus_packet = b"\xf8\xff\xfe"
    eos_page = _build_ogg_page(
        header_type=0x04,
        granule_pos=eos_granule,
        serial=serial,
        page_seq=2,
        payload=silent_opus_packet,
    )
    return bos_page + tags_page + eos_page


def parse_ogg_duration_ms(data: bytes) -> tuple[int | None, int | None, int | None, str | None]:
    """Parse Ogg/Opus or Ogg/Vorbis container pages -> `(duration_ms, sample_rate_hz, channels, codec_hint)`.

    Strictly walks `OggS` page segment tables, validates CRC-32 when present, extracts Opus (`48000` Hz
    granule clock + `pre_skip`) or Vorbis BOS metadata, and derives `duration_ms` from the final page
    with `granule_pos > 0`. Returns `duration_ms = None` on truncated, corrupted, zero-sample, or `-1`
    unknown-granule streams.
    """
    n = len(data)
    if n < 27 or data[:4] != b"OggS":
        return None, None, None, None

    pos = 0
    saw_bos = False
    codec_hint: str | None = None
    channels: int | None = None
    sample_rate_hz: int | None = None
    clock_hz: int = 0
    pre_skip: int = 0
    last_granule: int | None = None

    while pos < n:
        if pos + 27 > n:
            return None, sample_rate_hz, channels, codec_hint
        if data[pos : pos + 4] != b"OggS" or data[pos + 4] != 0x00:
            return None, sample_rate_hz, channels, codec_hint

        header_type = data[pos + 5]
        granule_pos = struct.unpack_from("<q", data, pos + 6)[0]
        stored_crc = struct.unpack_from("<I", data, pos + 22)[0]
        page_segments = data[pos + 26]
        seg_table_end = pos + 27 + page_segments
        if seg_table_end > n:
            return None, sample_rate_hz, channels, codec_hint

        body_len = sum(data[pos + 27 : seg_table_end])
        page_end = seg_table_end + body_len
        if page_end > n:
            return None, sample_rate_hz, channels, codec_hint

        if stored_crc != 0:
            zero_crc_page = data[pos : pos + 22] + b"\x00\x00\x00\x00" + data[pos + 26 : page_end]
            if compute_ogg_crc32(zero_crc_page) != stored_crc:
                return None, sample_rate_hz, channels, codec_hint

        payload = data[seg_table_end:page_end]
        if (header_type & 0x02) != 0 and not saw_bos:
            if payload.startswith(b"OpusHead") and len(payload) >= 19:
                saw_bos = True
                codec_hint = "opus"
                ch = payload[9]
                if ch < 1:
                    return None, None, None, codec_hint
                channels = ch
                pre_skip = int.from_bytes(payload[10:12], "little")
                input_rate = int.from_bytes(payload[12:16], "little") or 48000
                sample_rate_hz = input_rate
                clock_hz = 48000
            elif payload.startswith(b"\x01vorbis") and len(payload) >= 16:
                saw_bos = True
                codec_hint = "vorbis"
                ch = payload[11]
                vorbis_rate = int.from_bytes(payload[12:16], "little")
                if ch < 1 or vorbis_rate <= 0:
                    return None, None, None, codec_hint
                channels = ch
                sample_rate_hz = vorbis_rate
                clock_hz = vorbis_rate
                pre_skip = 0

        if granule_pos > 0:
            last_granule = granule_pos

        pos = page_end

    if not saw_bos or last_granule is None or clock_hz <= 0:
        return None, sample_rate_hz, channels, codec_hint

    samples = max(0, last_granule - pre_skip)
    if samples <= 0:
        return None, sample_rate_hz, channels, codec_hint

    duration_ms = max(1, round((samples / float(clock_hz)) * 1000.0))
    return duration_ms, sample_rate_hz, channels, codec_hint


class FfprobeAudioResult(NamedTuple):
    duration_ms: int | None
    sample_rate_hz: int | None
    channels: int | None
    codec_hint: str | None


def probe_audio_ffprobe(
    data: bytes,
    *,
    suffix: str,
    timeout_seconds: float = 3.0,
    storage_root: Path | None = None,
) -> FfprobeAudioResult:
    """Bounded optional `ffprobe` verifier for non-WAV/Ogg containers (0 binary downloads).

    Rejects any container carrying a video stream (`codec_type == "video"`).
    """
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return FfprobeAudioResult(None, None, None, None)

    def _run_on_root(root_dir: Path) -> FfprobeAudioResult:
        with ManagedTempAudioFile(root_dir, data, suffix=suffix) as tmp_audio:
            try:
                proc = subprocess.run(
                    [
                        ffprobe_bin,
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration:stream=codec_type,codec_name,sample_rate,channels",
                        "-of",
                        "json",
                        str(tmp_audio.path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                return FfprobeAudioResult(None, None, None, None)

        if proc.returncode != 0 or not proc.stdout:
            return FfprobeAudioResult(None, None, None, None)
        try:
            doc = json.loads(proc.stdout)
        except ValueError:
            return FfprobeAudioResult(None, None, None, None)
        if not isinstance(doc, dict):
            return FfprobeAudioResult(None, None, None, None)

        streams = doc.get("streams")
        audio_codec: str | None = None
        sample_rate_hz: int | None = None
        channels: int | None = None
        saw_audio_stream = False

        if isinstance(streams, list):
            for st in streams:
                if not isinstance(st, dict):
                    continue
                ctype = str(st.get("codec_type") or "").strip().lower()
                if ctype == "video":
                    raise StorageGuardError(
                        "unsupported_media_type",
                        "Video tracks are forbidden in Speaking audio uploads.",
                    )
                if ctype == "audio" and not saw_audio_stream:
                    saw_audio_stream = True
                    raw_cname = st.get("codec_name")
                    if isinstance(raw_cname, str) and raw_cname.strip():
                        audio_codec = raw_cname.strip().lower()[:64]
                    raw_sr = st.get("sample_rate")
                    if raw_sr is not None:
                        try:
                            sr_val = int(str(raw_sr).strip())
                            if sr_val > 0:
                                sample_rate_hz = sr_val
                        except ValueError:
                            pass
                    raw_ch = st.get("channels")
                    if not isinstance(raw_ch, bool) and isinstance(raw_ch, (int, str)):
                        try:
                            ch_val = int(str(raw_ch).strip())
                            if ch_val > 0:
                                channels = ch_val
                        except ValueError:
                            pass

        if isinstance(streams, list) and streams and not saw_audio_stream:
            return FfprobeAudioResult(None, None, None, None)

        fmt_obj = doc.get("format")
        dur_raw = fmt_obj.get("duration") if isinstance(fmt_obj, dict) else None
        duration_ms: int | None = None
        if dur_raw is not None and not isinstance(dur_raw, bool):
            try:
                dur_sec = float(str(dur_raw).strip())
                if math.isfinite(dur_sec) and dur_sec > 0.0:
                    duration_ms = max(1, round(dur_sec * 1000.0))
            except ValueError:
                duration_ms = None

        return FfprobeAudioResult(duration_ms, sample_rate_hz, channels, audio_codec)

    if storage_root is not None:
        return _run_on_root(storage_root)

    with tempfile.TemporaryDirectory(prefix="sw_ffprobe_") as tmp_dir:
        return _run_on_root(Path(tmp_dir))


@dataclass(slots=True, frozen=True)
class AudioArtifactInspection:
    media_type: AudioMediaTypeLiteral
    codec_hint: str | None
    byte_length: int
    sha256: str
    duration_ms: int | None
    duration_verified: bool
    sample_rate_hz: int | None
    channels: int | None
    bits_per_sample: int | None
    pa_short_audio_eligible: bool
    pa_mode_supported: PaModeSupportedLiteral
    pa_ineligible_reason: str | None

    @property
    def content_type(self) -> str:
        return self.media_type


def classify_audio_for_artifact(
    data: bytes,
    claimed_content_type: str,
    *,
    max_bytes: int = GROQ_FREE_MAX_AUDIO_BYTES,
    allow_ffprobe: bool = True,
) -> AudioArtifactInspection:
    """Validate uploaded Speaking audio bytes and classify Azure F0 Short-Audio REST PA eligibility."""
    meta = inspect_and_validate_audio_bytes(
        data,
        claimed_content_type,
        max_bytes=max_bytes,
        min_duration_ms=100,
        allow_ffprobe=allow_ffprobe,
    )
    duration_ms = meta.duration_ms
    duration_verified = duration_ms is not None and duration_ms >= 100

    is_pa_compatible_format = (
        meta.content_type == "audio/wav"
        and meta.codec_hint == "pcm"
        and meta.sample_rate == 16000
        and meta.channels == 1
        and meta.bits_per_sample == 16
    ) or (meta.content_type == "audio/ogg" and meta.codec_hint == "opus")

    pa_short_audio_eligible = bool(
        duration_verified
        and duration_ms is not None
        and duration_ms <= AZURE_SHORT_PA_MAX_DURATION_MS
        and is_pa_compatible_format
    )

    if pa_short_audio_eligible:
        pa_mode: PaModeSupportedLiteral = "short_rest"
        pa_reason: str | None = None
    elif is_pa_compatible_format and duration_verified and duration_ms is not None and duration_ms > AZURE_SHORT_PA_MAX_DURATION_MS:
        pa_mode = "chunked_unscripted_rest_gated"
        pa_reason = "duration_exceeds_30s_short_rest_limit"
    else:
        pa_mode = "ineligible"
        pa_reason = (
            "audio_duration_unverifiable"
            if not duration_verified
            else "pa_requires_16khz_mono_pcm_wav_or_ogg_opus"
        )

    media_literal: AudioMediaTypeLiteral = meta.content_type  # type: ignore[assignment]
    return AudioArtifactInspection(
        media_type=media_literal,
        codec_hint=meta.codec_hint,
        byte_length=meta.byte_length,
        sha256=hashlib.sha256(data).hexdigest(),
        duration_ms=duration_ms if duration_verified else None,
        duration_verified=duration_verified,
        sample_rate_hz=meta.sample_rate,
        channels=meta.channels,
        bits_per_sample=meta.bits_per_sample,
        pa_short_audio_eligible=pa_short_audio_eligible,
        pa_mode_supported=pa_mode,
        pa_ineligible_reason=pa_reason,
    )


def store_private_audio_bytes(
    storage_root: Path,
    *,
    artifact_id: str,
    media_type: str,
    data: bytes,
) -> tuple[str, Path]:
    """Persist validated private audio bytes strictly inside `storage_root` with `0o600` permissions."""
    if not data:
        raise StorageGuardError("invalid_media_bytes", "Refusing to store empty private audio payload.")
    suffix = _MEDIA_TYPE_TO_SUFFIX.get(media_type)
    if suffix is None:
        raise StorageGuardError("unsupported_media_type", f"Unsupported audio media_type '{media_type}'.")
    clean_id = "".join(ch for ch in artifact_id if ch.isalnum())
    if not clean_id or len(clean_id) > 96:
        raise StorageGuardError("invalid_storage_path", "Invalid artifact_id for private audio storage.")

    storage_root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(storage_root, 0o700)
    except OSError:
        pass

    object_key = f"aud_{clean_id}{suffix}"
    target = resolve_safe_private_path(storage_root, object_key)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags, 0o600)
    try:
        view = memoryview(data)
        total = len(view)
        written = 0
        while written < total:
            written += os.write(fd, view[written:])
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    else:
        os.close(fd)

    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return object_key, target


def read_private_audio_bytes(
    storage_root: Path,
    *,
    object_key: str,
    expected_sha256: str | None = None,
) -> bytes:
    """Read private audio bytes from `storage_root` and verify SHA-256 integrity."""
    target = resolve_safe_private_path(storage_root, object_key)
    if not target.is_file():
        raise StorageGuardError("missing_private_audio", "Private audio artifact file does not exist on disk.")
    raw = target.read_bytes()
    if expected_sha256 is not None:
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected_sha256.strip().lower():
            raise StorageGuardError(
                "corrupted_private_audio",
                "Private audio artifact SHA-256 integrity check failed.",
            )
    return raw


async def unlink_private_audio_compensated(
    session: AsyncSession,
    *,
    storage_root: Path,
    object_key: str,
    user_id: str,
    artifact_id: str,
) -> Literal["deleted", "pending_compensation_retry"]:
    """Unlink private audio file, recording a `media_delete_compensation` `PrivacyReceipt` if OS unlink fails."""
    target = resolve_safe_private_path(storage_root, object_key)
    try:
        target.unlink(missing_ok=True)
        return "deleted"
    except OSError as exc:
        user_hash = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
        session.add(
            PrivacyReceipt(
                id=uuid7_str(),
                user_id_sha256=user_hash,
                receipt_kind="media_delete_compensation",
                status="pending_compensation_retry",
                details_json=json.dumps(
                    {
                        "asset_kind": "audio_artifact",
                        "storage_subdir": "audio",
                        "asset_id": artifact_id,
                        "object_key": object_key,
                        "path": f"audio/{object_key}",
                        "owner_id_sha256": user_hash,
                        "attempts": 1,
                        "last_error": f"{type(exc).__name__}: {exc}",
                        "error_type": type(exc).__name__,
                    },
                    separators=(",", ":"),
                ),
                created_at=utc_now(),
            )
        )
        await session.flush()
        return "pending_compensation_retry"
