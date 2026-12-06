"""Argon2id password hashing, constant-time token helpers, and bounded sliding-window rate limiter."""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time
from collections import deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.errors import AppError

_PH = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)
# Precomputed dummy hash to equalize timing when email does not exist on login
_DUMMY_HASH = _PH.hash("sw-dummy-timing-equalizer-not-a-valid-account")


def hash_password(plain_password: str) -> str:
    return _PH.hash(plain_password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    target = password_hash if password_hash is not None else _DUMMY_HASH
    try:
        ok = _PH.verify(target, plain_password)
        return ok and (password_hash is not None)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    return f"csrf_{secrets.token_hex(24)}"


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class SlidingWindowRateLimiter:
    """Bounded per-actor 60-second sliding-window rate limiter emitting `429` + `Retry-After` (`BE-TKT-001`).

    - Evicts expired timestamps and deletes empty deques immediately.
    - Caps `_buckets` at `max_buckets` (sweeping expired buckets first, then evicting oldest LRU entry)
      so spoofed client identifiers can never exhaust server memory.
    """

    def __init__(
        self,
        requests_per_minute: int = 120,
        window_seconds: float = 60.0,
        max_buckets: int = 4096,
    ) -> None:
        self._limit = max(1, requests_per_minute)
        self._window = window_seconds
        self._max_buckets = max(16, max_buckets)
        self._buckets: dict[str, deque[float]] = {}

    def _prune_expired_all(self, cutoff: float) -> None:
        empty_keys: list[str] = []
        for k, dq in self._buckets.items():
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                empty_keys.append(k)
        for k in empty_keys:
            self._buckets.pop(k, None)

    def check(self, key: str, now_monotonic: float | None = None) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        cutoff = now - self._window

        dq = self._buckets.get(key)
        if dq is not None:
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                self._buckets.pop(key, None)
                dq = None

        if dq is None:
            if len(self._buckets) >= self._max_buckets:
                self._prune_expired_all(cutoff)
                if len(self._buckets) >= self._max_buckets:
                    oldest_key = next(iter(self._buckets))
                    self._buckets.pop(oldest_key, None)
            dq = deque()
            self._buckets[key] = dq
        else:
            # Refresh LRU order
            self._buckets[key] = self._buckets.pop(key)

        if len(dq) >= self._limit:
            oldest = dq[0]
            retry_after = max(1, math.ceil((oldest + self._window) - now))
            raise AppError(
                status_code=429,
                code="rate_limited",
                message="Rate limit exceeded; retry after the duration specified in Retry-After.",
                retryable=True,
                retry_after=retry_after,
            )
        dq.append(now)
