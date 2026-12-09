"""Scoped evaluation cache (`Campaign 18.1`) preventing cross-owner, cross-mode, or benchmark cache pollution.

Key invariants:
- Strictly keyed on `(owner_user_id, input_sha256, consent_fingerprint, mode, protocol_version, provider_id,
  model_version, rubric_version, calibration_version)` — NEVER shares entries across users, consent states,
  modes (`daily` vs `advanced` vs `mock`), models, or rubric/calibration versions.
- Bounded in-memory LRU (`max_entries=256`, `ttl_seconds=1800.0`) with zero resident heavy memory and zero PII persisted to disk.
- Completely bypassed whenever `enabled=False` or `bypass_cache=True` (e.g. `sw-bench --no-cache`).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True, frozen=True)
class ScopedEvalCacheKey:
    owner_user_id: str
    input_sha256: str
    consent_fingerprint: str
    mode: str
    protocol_version: str
    provider_id: str
    model_version: str
    rubric_version: str
    calibration_version: str
    examiner_role: str = "examiner_a"

    def digest(self) -> str:
        canonical = json.dumps(
            {
                "owner_user_id": self.owner_user_id,
                "input_sha256": self.input_sha256,
                "consent_fingerprint": self.consent_fingerprint,
                "mode": self.mode,
                "protocol_version": self.protocol_version,
                "provider_id": self.provider_id,
                "model_version": self.model_version,
                "rubric_version": self.rubric_version,
                "calibration_version": self.calibration_version,
                "examiner_role": self.examiner_role,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_input_sha256(
    *,
    skill: str,
    task: str,
    module: str | None,
    prompt: str,
    answer: str,
    extra_grounding_fingerprint: str = "",
) -> str:
    payload = json.dumps(
        {
            "skill": skill,
            "task": task,
            "module": module or "",
            "prompt": prompt,
            "answer": answer,
            "grounding": extra_grounding_fingerprint,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_consent_fingerprint(
    *,
    cloud_text: bool,
    cloud_image: bool = False,
    cloud_audio: bool = False,
) -> str:
    return f"txt={int(bool(cloud_text))};img={int(bool(cloud_image))};aud={int(bool(cloud_audio))}"


class ScopedEvaluationCache:
    """Thread-safe bounded LRU cache with strict owner/input/consent/mode/protocol/model/rubric/version isolation."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: float = 1800.0) -> None:
        self._max_entries = max(1, int(max_entries))
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._store),
                "hits": self._hits,
                "misses": self._misses,
                "max_entries": self._max_entries,
            }

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def get(
        self,
        key: ScopedEvalCacheKey,
        *,
        enabled: bool = True,
        bypass_cache: bool = False,
    ) -> Any | None:
        if not enabled or bypass_cache or not key.owner_user_id:
            return None
        digest = key.digest()
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(digest)
            if entry is None:
                self._misses += 1
                return None
            expires_at, val = entry
            if now >= expires_at:
                self._store.pop(digest, None)
                self._misses += 1
                return None
            self._store.move_to_end(digest)
            self._hits += 1
            return deepcopy(val)

    def put(
        self,
        key: ScopedEvalCacheKey,
        value: Any,
        *,
        enabled: bool = True,
        bypass_cache: bool = False,
    ) -> None:
        if not enabled or bypass_cache or not key.owner_user_id:
            return
        digest = key.digest()
        expires_at = time.monotonic() + self._ttl_seconds
        cloned = deepcopy(value)
        with self._lock:
            if digest in self._store:
                self._store.move_to_end(digest)
            self._store[digest] = (expires_at, cloned)
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)
