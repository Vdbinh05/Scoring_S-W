"""RFC 9562 UUIDv7 generator and UTC clock helpers."""
from __future__ import annotations

import secrets
import time
import uuid
from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)


def uuid7() -> uuid.UUID:
    """Generate a time-ordered RFC 9562 UUIDv7 using 48-bit Unix millisecond timestamp + CSPRNG."""
    ts_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand_a = secrets.randbits(12)
    rand_b = secrets.randbits(62)
    value = (
        (ts_ms << 80)
        | (0x7 << 76)
        | (rand_a << 64)
        | (0b10 << 62)
        | rand_b
    )
    return uuid.UUID(int=value)


def uuid7_str() -> str:
    return str(uuid7())
