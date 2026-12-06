"""Per-provider circuit breaker protecting background workers from cascading upstream outages."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from services.providers.base import ProviderTransientError


@dataclass(slots=True)
class _BreakerState:
    consecutive_failures: int = 0
    opened_until_monotonic: float = 0.0


class CircuitBreakerRegistry:
    def __init__(self, *, failure_threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._cooldown_seconds = max(1.0, cooldown_seconds)
        self._states: dict[str, _BreakerState] = {}

    def check_before_call(self, provider_id: str, now_monotonic: float | None = None) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        st = self._states.get(provider_id)
        if st and st.opened_until_monotonic > now:
            rem = max(1, math.ceil(st.opened_until_monotonic - now))
            raise ProviderTransientError(
                provider_id=provider_id,
                reason_code="circuit_open",
                retry_after_seconds=rem,
                message=f"Circuit breaker open for '{provider_id}'; retry in {rem}s.",
            )

    def record_success(self, provider_id: str) -> None:
        self._states[provider_id] = _BreakerState(consecutive_failures=0, opened_until_monotonic=0.0)

    def record_failure(self, provider_id: str, now_monotonic: float | None = None) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        st = self._states.setdefault(provider_id, _BreakerState())
        st.consecutive_failures += 1
        if st.consecutive_failures >= self._failure_threshold:
            st.opened_until_monotonic = now + self._cooldown_seconds
