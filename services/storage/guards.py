"""Private storage path traversal and magic-byte MIME guards."""
from __future__ import annotations

import re
from pathlib import Path

_SAFE_OBJECT_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_\-]{0,120}(\.[a-z0-9]{1,8})?$")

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


class StorageGuardError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_safe_private_path(storage_root: Path, object_key: str) -> Path:
    """Resolve `object_key` strictly inside `storage_root`, rejecting traversal or unsafe names."""
    if not _SAFE_OBJECT_KEY_RE.match(object_key) or ".." in object_key or "/" in object_key or "\\" in object_key:
        raise StorageGuardError("invalid_storage_path", "Unsafe storage object key rejected.")
    root_resolved = storage_root.resolve()
    candidate = (root_resolved / object_key).resolve()
    if candidate.parent != root_resolved:
        raise StorageGuardError("invalid_storage_path", "Storage path escaped private root.")
    return candidate


def verify_audio_magic_bytes(data: bytes, claimed_content_type: str) -> str:
    """Verify raw audio header magic bytes against claimed MIME type and block executable/HTML polyglots."""
    if len(data) < 12:
        raise StorageGuardError("invalid_media_bytes", "Uploaded audio payload is truncated or empty.")

    head_lower = data[:64].lstrip().lower()
    for sig in FORBIDDEN_POLYGLOT_SIGNATURES:
        if data.startswith(sig) or head_lower.startswith(sig):
            raise StorageGuardError("malicious_media_signature", "Executable or markup signature rejected.")

    detected: str | None = None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        detected = "audio/wav"
    elif data[:4] == b"OggS":
        detected = "audio/ogg"
    elif data[:4] == b"\x1a\x45\xdf\xa3":
        detected = "audio/webm"
    elif data[:4] == b"fLaC":
        detected = "audio/flac"
    elif data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        detected = "audio/mpeg"

    if detected is None:
        raise StorageGuardError("unsupported_media_type", "Unrecognized audio container magic bytes.")

    normalized_claim = claimed_content_type.split(";")[0].strip().lower()
    synonyms = {
        "audio/wav": {"audio/wav", "audio/x-wav", "audio/wave"},
        "audio/ogg": {"audio/ogg", "application/ogg"},
        "audio/webm": {"audio/webm"},
        "audio/flac": {"audio/flac", "audio/x-flac"},
        "audio/mpeg": {"audio/mpeg", "audio/mp3"},
    }
    if normalized_claim not in synonyms[detected]:
        raise StorageGuardError(
            "mime_magic_mismatch",
            f"Claimed Content-Type '{normalized_claim}' does not match detected magic bytes '{detected}'.",
        )
    return detected
