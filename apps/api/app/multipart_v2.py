"""Zero-dependency RFC 7578 binary `multipart/form-data` parser for `sw-api-v2` private media uploads.

Keeps `uv.lock` 100% locked without requiring external `python-multipart`, operates directly on raw bytes
with zero disk spooling during parsing, enforces strict header/part/size limits, and never corrupts binary payloads.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.errors import AppError

_BOUNDARY_PARAM_RE = re.compile(r'(?:^|;)\s*boundary=(?:"([^"\\]+)"|([^\s;]+))', re.IGNORECASE)
_DISPOSITION_PARAM_RE = re.compile(r';\s*([a-zA-Z0-9_\-]+)=(?:"([^"\\]*)"|([^\s;]+))')
MAX_MULTIPART_PARTS: int = 12
MAX_PART_HEADER_BYTES: int = 8192
_RAW_PRESERVE_FORM_FIELDS: frozenset[str] = frozenset({"question_text"})


@dataclass(slots=True, frozen=True)
class ParsedMultipartUpload:
    file_bytes: bytes
    filename: str
    content_type: str
    metadata: dict[str, Any]


def _extract_boundary(content_type_header: str) -> bytes:
    media = content_type_header.split(";")[0].strip().lower()
    if media != "multipart/form-data":
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Expected Content-Type 'multipart/form-data' with 'file' field.",
            retryable=False,
        )
    m = _BOUNDARY_PARAM_RE.search(content_type_header)
    if m is None:
        raise AppError(
            status_code=400,
            code="bad_request",
            message="Malformed multipart/form-data Content-Type header (missing boundary).",
            retryable=False,
        )
    boundary_str = (m.group(1) or m.group(2) or "").strip()
    if not (1 <= len(boundary_str) <= 128):
        raise AppError(
            status_code=400,
            code="bad_request",
            message="Multipart boundary length is invalid.",
            retryable=False,
        )
    try:
        return boundary_str.encode("ascii")
    except UnicodeEncodeError as exc:
        raise AppError(
            status_code=400,
            code="bad_request",
            message="Multipart boundary must be ASCII.",
            retryable=False,
        ) from exc


def parse_multipart_upload(
    *,
    raw_body: bytes,
    content_type_header: str,
    max_file_bytes: int,
) -> ParsedMultipartUpload:
    """Parse `multipart/form-data` containing required `file` binary part and optional `metadata_json` part."""
    if not raw_body:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Multipart upload body is empty.",
            retryable=False,
        )
    boundary = _extract_boundary(content_type_header)
    delimiter = b"--" + boundary
    end_marker = delimiter + b"--"

    end_idx = raw_body.find(end_marker)
    if end_idx < 0:
        raise AppError(
            status_code=400,
            code="bad_request",
            message="Malformed multipart/form-data stream (missing closing boundary).",
            retryable=False,
        )

    trimmed = raw_body[:end_idx]
    raw_segments = trimmed.split(delimiter)
    # First segment before initial `--boundary` is preamble (typically empty)
    part_segments = raw_segments[1:]
    if not part_segments or len(part_segments) > MAX_MULTIPART_PARTS:
        raise AppError(
            status_code=422,
            code="validation_error",
            message=f"Multipart upload must contain between 1 and {MAX_MULTIPART_PARTS} form parts.",
            retryable=False,
        )

    file_bytes: bytes | None = None
    filename: str = "upload.bin"
    part_content_type: str = "application/octet-stream"
    metadata_obj: dict[str, Any] = {}
    extra_form_fields: dict[str, str] = {}

    for seg in part_segments:
        if seg.startswith(b"\r\n"):
            seg = seg[2:]
        elif seg.startswith(b"\n"):
            seg = seg[1:]
        if seg.endswith(b"\r\n"):
            seg = seg[:-2]
        elif seg.endswith(b"\n"):
            seg = seg[:-1]
        if not seg:
            continue

        hdr_sep = seg.find(b"\r\n\r\n")
        sep_len = 4
        if hdr_sep < 0:
            hdr_sep = seg.find(b"\n\n")
            sep_len = 2
        if hdr_sep < 0 or hdr_sep > MAX_PART_HEADER_BYTES:
            raise AppError(
                status_code=400,
                code="bad_request",
                message="Malformed or oversized multipart part headers.",
                retryable=False,
            )

        raw_headers = seg[:hdr_sep].decode("utf-8", errors="replace")
        body = seg[hdr_sep + sep_len :]

        headers_map: dict[str, str] = {}
        for line in raw_headers.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                headers_map[k.strip().lower()] = v.strip()

        disp = headers_map.get("content-disposition", "")
        if not disp.lower().startswith("form-data"):
            raise AppError(
                status_code=400,
                code="bad_request",
                message="Multipart part missing form-data Content-Disposition.",
                retryable=False,
            )
        params: dict[str, str] = {}
        for pm in _DISPOSITION_PARAM_RE.finditer(disp):
            key = pm.group(1).lower()
            val = pm.group(2) if pm.group(2) is not None else (pm.group(3) or "")
            params[key] = val

        field_name = params.get("name", "")
        if field_name == "file":
            if file_bytes is not None:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message="Duplicate 'file' part in multipart upload.",
                    retryable=False,
                )
            if len(body) == 0:
                raise AppError(
                    status_code=422,
                    code="invalid_media_bytes",
                    message="Uploaded file part is empty (0 bytes).",
                    retryable=False,
                )
            if len(body) > max_file_bytes:
                raise AppError(
                    status_code=422,
                    code="payload_too_large",
                    message=f"Uploaded file ({len(body)} bytes) exceeds maximum allowed size of {max_file_bytes} bytes.",
                    retryable=False,
                )
            file_bytes = body
            filename = params.get("filename", "upload.bin") or "upload.bin"
            part_content_type = headers_map.get("content-type", "application/octet-stream")
        elif field_name == "metadata_json":
            raw_text = body.decode("utf-8", errors="strict").strip()
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                except ValueError as exc:
                    raise AppError(
                        status_code=422,
                        code="validation_error",
                        message="metadata_json field is not valid JSON.",
                        retryable=False,
                    ) from exc
                if not isinstance(parsed, dict):
                    raise AppError(
                        status_code=422,
                        code="validation_error",
                        message="metadata_json must be a JSON object.",
                        retryable=False,
                    )
                metadata_obj = parsed
        elif field_name:
            if len(body) > 4096:
                raise AppError(
                    status_code=422,
                    code="validation_error",
                    message=f"Form field '{field_name}' exceeds 4096-byte scalar limit.",
                    retryable=False,
                )
            raw_val = body.decode("utf-8", errors="strict")
            extra_form_fields[field_name] = (
                raw_val if field_name in _RAW_PRESERVE_FORM_FIELDS else raw_val.strip()
            )

    if file_bytes is None:
        raise AppError(
            status_code=422,
            code="validation_error",
            message="Multipart upload is missing required 'file' part.",
            retryable=False,
        )

    for k, v in extra_form_fields.items():
        metadata_obj.setdefault(k, v)

    return ParsedMultipartUpload(
        file_bytes=file_bytes,
        filename=filename,
        content_type=part_content_type,
        metadata=metadata_obj,
    )
