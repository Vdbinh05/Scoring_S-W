"""Pure-Python deterministic image binary header/dimension validation and private visual asset storage guards.

Enforces (`sw-api-v2` Campaign 16):
- Hard 5 MiB (`5,242,880` B) byte cap and `1..8192` px dimension bounds.
- Polyglot executable/archive/markup signature rejection (`FORBIDDEN_POLYGLOT_SIGNATURES` + embedded script/PHP check).
- Strict binary magic-byte & dimension parsing for PNG (`IHDR`), JPEG (`SOF0..SOF15` excluding `DHT/JPG/DAC` + `EOI`),
  and WebP (`VP8 `, `VP8L`, `VP8X`) with claimed MIME parity (`mime_magic_mismatch` on mismatch).
- Private storage confinement under `<storage_root>/visual/vis_<hexid>.<ext>` via `resolve_safe_private_path`,
  SHA-256 read integrity verification, and honest outside-DB compensated deletion (`PrivacyReceipt`).
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import struct
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.db.models import PrivacyReceipt
from app.ids import utc_now
from sqlalchemy.ext.asyncio import AsyncSession

from services.storage.guards import (
    FORBIDDEN_POLYGLOT_SIGNATURES,
    StorageGuardError,
    resolve_safe_private_path,
)

VISUAL_ASSET_MAX_BYTES: int = 5_242_880  # 5 MiB
MAX_IMAGE_DIMENSION_PX: int = 8192
MIN_IMAGE_HEADER_BYTES: int = 24

_PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"
_PNG_IEND_TAIL: bytes = b"IEND\xaeB`\x82"

_IMAGE_MIME_SYNONYMS: dict[str, frozenset[str]] = {
    "image/png": frozenset({"image/png"}),
    "image/jpeg": frozenset({"image/jpeg", "image/jpg"}),
    "image/webp": frozenset({"image/webp"}),
}

_IMAGE_PIPE_FORMATS = {"image/png": "png_pipe", "image/jpeg": "jpeg_pipe", "image/webp": "webp_pipe"}
# Limits the optional diagnostic to a single (at most 32 MiB) RGBA output frame.
_MAX_VISUAL_DIAGNOSTIC_PIXELS = 8_388_608

_MEDIA_TYPE_TO_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

_EMBEDDED_MARKUP_SIGNATURES: tuple[bytes, ...] = (
    b"<script",
    b"<!doctype html",
    b"<html",
    b"<?php",
)

_JPEG_SOF_MARKERS: frozenset[int] = frozenset(
    m for m in range(0xC0, 0xD0) if m not in {0xC4, 0xC8, 0xCC}
)


@dataclass(slots=True, frozen=True)
class ValidatedImageMetadata:
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    byte_length: int
    sha256: str
    width_px: int
    height_px: int


def _reject_polyglot_signatures(data: bytes) -> None:
    head_lower = data[:64].lstrip().lower()
    for sig in FORBIDDEN_POLYGLOT_SIGNATURES:
        if data.startswith(sig) or head_lower.startswith(sig.lower()):
            raise StorageGuardError("malicious_media_signature", "Executable or markup polyglot signature rejected.")

    lower_blob = data.lower()
    for markup_sig in _EMBEDDED_MARKUP_SIGNATURES:
        if markup_sig in lower_blob:
            raise StorageGuardError(
                "malicious_media_signature",
                "Embedded HTML/script/PHP polyglot payload rejected.",
            )


def _reject_trailing_archive_or_exec_polyglot(tail: bytes) -> None:
    if not tail:
        return
    stripped_tail = tail.lstrip(b"\x00 \t\r\n")
    if not stripped_tail:
        return
    tail_lower = stripped_tail[:64].lower()
    for sig in FORBIDDEN_POLYGLOT_SIGNATURES:
        if stripped_tail.startswith(sig) or tail_lower.startswith(sig.lower()):
            raise StorageGuardError(
                "malicious_media_signature",
                "Appended polyglot archive/executable payload after image terminator rejected.",
            )


def _parse_png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != _PNG_SIGNATURE:
        raise StorageGuardError("invalid_media_bytes", "Truncated or invalid PNG signature.")
    ihdr_len = struct.unpack_from(">I", data, 8)[0]
    chunk_type = data[12:16]
    if chunk_type != b"IHDR" or ihdr_len != 13:
        raise StorageGuardError("invalid_media_bytes", "PNG stream missing valid 13-byte initial IHDR chunk.")
    width_px, height_px = struct.unpack_from(">II", data, 16)
    iend_pos = data.find(_PNG_IEND_TAIL)
    if iend_pos != -1:
        _reject_trailing_archive_or_exec_polyglot(data[iend_pos + len(_PNG_IEND_TAIL) :])
    return int(width_px), int(height_px)


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:3] != b"\xff\xd8\xff":
        raise StorageGuardError("invalid_media_bytes", "Truncated or invalid JPEG SOI header.")

    offset = 2
    n = len(data)
    while offset < n:
        if data[offset] != 0xFF:
            raise StorageGuardError("invalid_media_bytes", "Malformed JPEG marker alignment before frame header.")
        while offset < n and data[offset] == 0xFF:
            offset += 1
        if offset >= n:
            break

        marker = data[offset]
        offset += 1

        if marker == 0x00:
            raise StorageGuardError("invalid_media_bytes", "Unexpected stuffed 0xFF00 outside JPEG entropy scan.")
        if marker == 0xD9:
            raise StorageGuardError("invalid_media_bytes", "JPEG EOI encountered before SOF frame header.")
        if marker == 0xDA:
            raise StorageGuardError("invalid_media_bytes", "JPEG SOS scan encountered before SOF frame header.")
        if marker == 0x01 or (0xD0 <= marker <= 0xD8):
            continue

        if offset + 2 > n:
            raise StorageGuardError("invalid_media_bytes", "Truncated JPEG segment length field.")
        seg_len = struct.unpack_from(">H", data, offset)[0]
        if seg_len < 2 or offset + seg_len > n:
            raise StorageGuardError("invalid_media_bytes", "JPEG segment length exceeds remaining byte stream.")

        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 8:
                raise StorageGuardError("invalid_media_bytes", "Truncated JPEG SOF frame header segment.")
            height_px, width_px = struct.unpack_from(">HH", data, offset + 3)
            after_sof = data[offset + seg_len :]
            eoi_pos = after_sof.rfind(b"\xff\xd9")
            if eoi_pos == -1:
                raise StorageGuardError("invalid_media_bytes", "JPEG stream is truncated (missing EOI 0xFFD9 marker).")
            _reject_trailing_archive_or_exec_polyglot(after_sof[eoi_pos + 2 :])
            return int(width_px), int(height_px)

        offset += seg_len

    raise StorageGuardError("invalid_media_bytes", "JPEG stream contains no valid SOF frame header.")


def _parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise StorageGuardError("invalid_media_bytes", "Truncated or invalid RIFF/WEBP container header.")

    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size < 12 or len(data) < 20:
        raise StorageGuardError("invalid_media_bytes", "WebP RIFF container size is invalid or truncated.")
    if riff_size + 8 <= len(data):
        _reject_trailing_archive_or_exec_polyglot(data[riff_size + 8 :])

    chunk_fourcc = data[12:16]
    chunk_size = struct.unpack_from("<I", data, 16)[0]
    chunk_start = 20
    if chunk_start + chunk_size > len(data):
        raise StorageGuardError("invalid_media_bytes", "WebP primary bitstream chunk is truncated.")

    if chunk_fourcc == b"VP8 ":
        if chunk_size < 10 or len(data) < 30:
            raise StorageGuardError("invalid_media_bytes", "WebP lossy VP8 frame header is truncated.")
        if (data[20] & 0x01) != 0:
            raise StorageGuardError("invalid_media_bytes", "WebP lossy VP8 frame is not an intra keyframe.")
        if data[23:26] != b"\x9d\x01\x2a":
            raise StorageGuardError("invalid_media_bytes", "WebP lossy VP8 keyframe missing 0x9D012A start code.")
        raw_w, raw_h = struct.unpack_from("<HH", data, 26)
        return int(raw_w & 0x3FFF), int(raw_h & 0x3FFF)

    if chunk_fourcc == b"VP8L":
        if chunk_size < 5 or len(data) < 25:
            raise StorageGuardError("invalid_media_bytes", "WebP lossless VP8L header is truncated.")
        if data[20] != 0x2F:
            raise StorageGuardError("invalid_media_bytes", "WebP lossless VP8L stream missing 0x2F signature byte.")
        packed = struct.unpack_from("<I", data, 21)[0]
        width_px = int(packed & 0x3FFF) + 1
        height_px = int((packed >> 14) & 0x3FFF) + 1
        return width_px, height_px

    if chunk_fourcc == b"VP8X":
        if chunk_size < 10 or len(data) < 30:
            raise StorageGuardError("invalid_media_bytes", "WebP extended VP8X header is truncated.")
        width_minus_1 = int.from_bytes(data[24:27], "little")
        height_minus_1 = int.from_bytes(data[27:30], "little")
        return width_minus_1 + 1, height_minus_1 + 1

    raise StorageGuardError("invalid_media_bytes", "WebP container lacks recognized VP8/VP8L/VP8X primary chunk.")


def inspect_and_validate_image_bytes(
    data: bytes,
    claimed_content_type: str,
    *,
    max_bytes: int = VISUAL_ASSET_MAX_BYTES,
    max_dimension_px: int = MAX_IMAGE_DIMENSION_PX,
) -> ValidatedImageMetadata:
    """Validate raw image magic bytes, polyglot safety, MIME claim parity, byte cap, and pixel dimensions."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < MIN_IMAGE_HEADER_BYTES:
        raise StorageGuardError(
            "invalid_media_bytes",
            f"Uploaded image payload is truncated or empty (< {MIN_IMAGE_HEADER_BYTES} bytes).",
        )
    raw = bytes(data)
    if max_bytes > 0 and len(raw) > max_bytes:
        raise StorageGuardError(
            "payload_too_large",
            f"Uploaded image size ({len(raw)} bytes) exceeds {max_bytes}-byte limit.",
        )

    _reject_polyglot_signatures(raw)

    detected: Literal["image/png", "image/jpeg", "image/webp"] | None = None
    width_px = 0
    height_px = 0

    if raw[:8] == _PNG_SIGNATURE:
        width_px, height_px = _parse_png_dimensions(raw)
        detected = "image/png"
    elif raw[:3] == b"\xff\xd8\xff":
        width_px, height_px = _parse_jpeg_dimensions(raw)
        detected = "image/jpeg"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        width_px, height_px = _parse_webp_dimensions(raw)
        detected = "image/webp"

    if detected is None:
        raise StorageGuardError(
            "unsupported_media_type",
            "Unrecognized image format; only PNG, JPEG, and WebP are permitted.",
        )

    normalized_claim = (claimed_content_type or "").split(";")[0].strip().lower()
    if normalized_claim not in _IMAGE_MIME_SYNONYMS[detected]:
        raise StorageGuardError(
            "mime_magic_mismatch",
            f"Claimed Content-Type '{normalized_claim}' does not match detected magic bytes '{detected}'.",
        )

    if not (1 <= width_px <= max_dimension_px and 1 <= height_px <= max_dimension_px):
        raise StorageGuardError(
            "invalid_image_dimensions",
            f"Image dimensions ({width_px}x{height_px} px) must be within 1..{max_dimension_px} px.",
        )

    return ValidatedImageMetadata(
        media_type=detected,
        byte_length=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        width_px=width_px,
        height_px=height_px,
    )


def _visual_storage_dir(storage_root: Path) -> Path:
    return storage_root / "visual"


def inspect_visual_content(
    data: bytes, metadata: ValidatedImageMetadata,
) -> Literal["nonflat", "blank", "corrupt", "uninspected"]:
    """Diagnose a still image locally without claiming support for its visual facts."""
    pixel_count = metadata.width_px * metadata.height_px
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or pixel_count > _MAX_VISUAL_DIAGNOSTIC_PIXELS:
        return "uninspected"

    try:
        decoded = subprocess.run(
            [
                ffmpeg, "-v", "error", "-xerror", "-nostdin", "-filter_threads", "1",
                "-protocol_whitelist", "pipe", "-threads", "1", "-err_detect", "crccheck+explode",
                "-max_pixels", str(_MAX_VISUAL_DIAGNOSTIC_PIXELS),
                "-f", _IMAGE_PIPE_FORMATS[metadata.media_type], "-i", "pipe:0",
                "-map", "0:v:0", "-frames:v", "1", "-threads", "1", "-pix_fmt", "rgba",
                "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1",
            ],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "uninspected"

    pixels = decoded.stdout
    if decoded.returncode or len(pixels) != 4 * pixel_count:
        return "corrupt"
    # Fully transparent pixels can carry arbitrary hidden RGB. A single repeated
    # RGBA value is also flat, regardless of color or opacity.
    if pixels[3::4].count(0) == pixel_count or pixels.count(pixels[:4]) == pixel_count:
        return "blank"
    return "nonflat"


def store_private_visual_bytes(
    storage_root: Path,
    asset_id: str,
    media_type: str,
    data: bytes,
) -> tuple[str, Path]:
    """Persist validated visual bytes strictly inside `<storage_root>/visual/vis_<hexid>.<ext>` (`0600`)."""
    ext = _MEDIA_TYPE_TO_EXT.get(media_type)
    if ext is None:
        raise StorageGuardError("unsupported_media_type", f"Unsupported visual media_type '{media_type}'.")
    if not data:
        raise StorageGuardError("invalid_media_bytes", "Refusing to write empty visual asset payload.")

    hex_id = re.sub(r"[^a-fA-F0-9]", "", asset_id).lower()
    if not (8 <= len(hex_id) <= 64):
        raise StorageGuardError("invalid_storage_path", "Asset identifier cannot form a safe hex object key.")

    object_key = f"vis_{hex_id}.{ext}"
    visual_dir = _visual_storage_dir(storage_root)
    visual_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(visual_dir, 0o700)
    except OSError:
        pass

    target_path = resolve_safe_private_path(visual_dir, object_key)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(target_path, flags, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    try:
        os.chmod(target_path, 0o600)
    except OSError:
        pass
    return object_key, target_path


def read_private_visual_bytes(
    storage_root: Path,
    object_key: str,
    expected_sha256: str | None = None,
) -> bytes:
    """Read private visual bytes and verify SHA-256 integrity against `expected_sha256`."""
    visual_dir = _visual_storage_dir(storage_root)
    target_path = resolve_safe_private_path(visual_dir, object_key)
    try:
        with target_path.open("rb") as handle:
            raw = handle.read(VISUAL_ASSET_MAX_BYTES + 1)
    except OSError as exc:
        raise StorageGuardError(
            "visual_asset_corrupt_or_missing",
            f"Private visual asset '{object_key}' is missing or unreadable on disk.",
        ) from exc

    if not raw or len(raw) > VISUAL_ASSET_MAX_BYTES:
        raise StorageGuardError(
            "visual_asset_corrupt_or_missing",
            f"Private visual asset '{object_key}' is empty or exceeds the private visual byte limit.",
        )

    if expected_sha256 is not None:
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != expected_sha256.strip().lower():
            raise StorageGuardError(
                "visual_asset_corrupt_or_missing",
                f"Private visual asset '{object_key}' failed SHA-256 integrity verification.",
            )
    return raw


def stage_private_visual_cleanup(
    db: AsyncSession,
    *,
    object_key: str,
    user_id_sha256: str,
    asset_id: str,
) -> PrivacyReceipt:
    """Queue cleanup in the same transaction that removes the visual's live metadata."""
    receipt = PrivacyReceipt(
        user_id_sha256=user_id_sha256,
        receipt_kind="media_delete_compensation",
        status="pending_compensation_retry",
        details_json=json.dumps(
            {
                "asset_id": asset_id,
                "asset_kind": "visual_asset",
                "storage_subdir": "visual",
                "object_key": object_key,
                "path": f"visual/{object_key}",
                "owner_id_sha256": user_id_sha256,
                "attempts": 0,
                "last_error": None,
            },
            sort_keys=True,
        ),
    )
    db.add(receipt)
    return receipt


async def unlink_private_visual_compensated(
    db: AsyncSession,
    *,
    storage_root: Path,
    object_key: str,
    user_id_sha256: str,
    asset_id: str,
    receipt: PrivacyReceipt | None = None,
) -> Literal["deleted", "pending_compensation_retry"]:
    """Attempt the unlink and update any staged receipt or record a failure for retry."""
    try:
        visual_dir = _visual_storage_dir(storage_root)
        target_path = resolve_safe_private_path(visual_dir, object_key)
        os.unlink(target_path)
    except FileNotFoundError:
        pass  # Already cleaned up.
    except (OSError, StorageGuardError) as exc:
        if receipt is None:
            receipt = stage_private_visual_cleanup(
                db, object_key=object_key, user_id_sha256=user_id_sha256, asset_id=asset_id,
            )
        details = json.loads(receipt.details_json)
        details["attempts"] += 1
        details["last_error"] = f"{type(exc).__name__}: {exc}"
        details["error_type"] = type(exc).__name__
        receipt.details_json = json.dumps(details, sort_keys=True)
        flush_fn = getattr(db, "flush", None)
        if callable(flush_fn):
            maybe_coro = flush_fn()
            if inspect.isawaitable(maybe_coro):
                await maybe_coro
        return "pending_compensation_retry"

    if receipt is not None:
        details = json.loads(receipt.details_json)
        details["attempts"] += 1
        details["last_error"] = None
        details["resolved_at"] = utc_now().isoformat()
        receipt.details_json = json.dumps(details, sort_keys=True)
        receipt.status = "completed"
    return "deleted"


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def synthesize_minimal_png(width: int = 64, height: int = 48) -> bytes:
    """Synthesize a 100% standards-compliant clean-room 8-bit grayscale PNG in memory with zero external binaries."""
    if not (1 <= width <= MAX_IMAGE_DIMENSION_PX and 1 <= height <= MAX_IMAGE_DIMENSION_PX):
        raise ValueError(f"PNG dimensions must be within 1..{MAX_IMAGE_DIMENSION_PX} px.")
    # Color type 0 (grayscale), 8-bit depth, compression 0, filter 0, interlace 0
    ihdr_payload = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    # Each scanline has 1 filter byte (0x00) followed by `width` grayscale pixels
    row = b"\x00" + bytes(((x * 17) & 0xFF) for x in range(width))
    raw_scanlines = row * height
    compressed = zlib.compress(raw_scanlines, level=6)
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr_payload)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
