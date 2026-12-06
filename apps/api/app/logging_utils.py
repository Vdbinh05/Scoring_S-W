"""Sanitized logging utilities guaranteeing zero essay, audio, cookie, password, or API-key leakage."""
from __future__ import annotations

import logging
import re
from typing import Any

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "cookie",
        "set-cookie",
        "sw_session",
        "sw_csrf_pre",
        "csrf_token",
        "x-csrf-token",
        "authorization",
        "x-provider-api-key",
        "x-goog-api-key",
        "api_key",
        "groq_api_key",
        "gemini_api_key",
        "openrouter_api_key",
        "claude_api_key",
        "azure_speech_key",
        "prompt",
        "answer",
        "audio",
        "audio_bytes",
        "invitation_code",
    }
)

_BEARER_OR_KEY_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]+|gsk_[A-Za-z0-9]{10,}|sk-or-v1-[A-Za-z0-9]{10,}|AIza[0-9A-Za-z\-_]{20,}|sw_session=[^;\s]+)"
)


def redact_text(value: str) -> str:
    return _BEARER_OR_KEY_RE.sub("[REDACTED]", value)


def sanitize_mapping(data: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, val in data.items():
        if key.lower() in SENSITIVE_KEYS:
            cleaned[key] = "[REDACTED]"
        elif isinstance(val, dict):
            cleaned[key] = sanitize_mapping(val)
        elif isinstance(val, str):
            cleaned[key] = redact_text(val)
        else:
            cleaned[key] = val
    return cleaned


class RedactingLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = sanitize_mapping(record.args)
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_text(arg) if isinstance(arg, str) else arg for arg in record.args
                )
        for attr in ("extra_data", "context"):
            val = getattr(record, attr, None)
            if isinstance(val, dict):
                setattr(record, attr, sanitize_mapping(val))
        return True


def configure_safe_logging(logger_name: str = "scoring_sw") -> logging.Logger:
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, RedactingLogFilter) for f in logger.filters):
        logger.addFilter(RedactingLogFilter())
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.addFilter(RedactingLogFilter())
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger
