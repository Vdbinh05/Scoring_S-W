"""Lightweight Okapi BM25 reference retrieval with hard split guard blocking `locked_test`."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

ALLOWED_RETRIEVAL_SPLITS: frozenset[str] = frozenset({"practice_reference"})
FORBIDDEN_SPLITS: frozenset[str] = frozenset({"locked_test", "calibration_holdout"})
REQUIRED_SYNTHETIC_LABEL = "synthetic_input; not an accuracy measurement"

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class LockedDatasetSplitError(PermissionError):
    """Raised when any caller attempts to index or retrieve from a locked or holdout split."""


@dataclass(slots=True, frozen=True)
class ReferenceGuidanceHit:
    id: str
    score: float
    pedagogical_notes: str
    topic_tags: tuple[str, ...]


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


class SafeBM25Retriever:
    def __init__(self, dataset_path: Path, allowed_splits: frozenset[str] = ALLOWED_RETRIEVAL_SPLITS) -> None:
        if allowed_splits & FORBIDDEN_SPLITS:
            raise LockedDatasetSplitError(
                f"Forbidden evaluation splits cannot be enabled for retrieval: {sorted(allowed_splits & FORBIDDEN_SPLITS)}"
            )
        raw = json.loads(dataset_path.read_text(encoding="utf-8"))
        if raw.get("synthetic_disclaimer") != REQUIRED_SYNTHETIC_LABEL:
            raise ValueError("Dataset missing mandatory synthetic_input disclaimer.")

        self._docs: list[dict[str, object]] = []
        self._doc_tokens: list[list[str]] = []
        self._df: dict[str, int] = {}

        for item in raw.get("items", []):
            split = str(item.get("split", ""))
            if split in FORBIDDEN_SPLITS or split not in allowed_splits:
                # Hard guard: never index `locked_test`, `calibration_holdout`, or `adversarial_regression`
                continue
            if item.get("synthetic_label") != REQUIRED_SYNTHETIC_LABEL:
                raise ValueError(f"Dataset item {item.get('id')} missing mandatory synthetic_label.")
            tokens = _tokenize(
                f"{item.get('prompt', '')} {' '.join(item.get('topic_tags', []))} {item.get('pedagogical_notes', '')}"
            )
            self._docs.append(item)
            self._doc_tokens.append(tokens)
            for tok in set(tokens):
                self._df[tok] = self._df.get(tok, 0) + 1

        self._avgdl = (
            sum(len(toks) for toks in self._doc_tokens) / len(self._doc_tokens)
            if self._doc_tokens
            else 1.0
        )

    @property
    def indexed_ids(self) -> tuple[str, ...]:
        return tuple(str(d["id"]) for d in self._docs)

    def retrieve(self, prompt: str, top_k: int = 2, requested_split: str = "practice_reference") -> list[ReferenceGuidanceHit]:
        if requested_split in FORBIDDEN_SPLITS or requested_split not in ALLOWED_RETRIEVAL_SPLITS:
            raise LockedDatasetSplitError(f"Retrieval from split {requested_split!r} is strictly prohibited.")
        if not self._docs or top_k <= 0:
            return []

        q_tokens = _tokenize(prompt)
        if not q_tokens:
            return []

        n_docs = len(self._docs)
        k1 = 1.5
        b = 0.75
        scored: list[ReferenceGuidanceHit] = []

        for item, doc_toks in zip(self._docs, self._doc_tokens, strict=True):
            dl = len(doc_toks) or 1
            tf_map: dict[str, int] = {}
            for tok in doc_toks:
                tf_map[tok] = tf_map.get(tok, 0) + 1

            score = 0.0
            for q in q_tokens:
                tf = tf_map.get(q, 0)
                if tf == 0:
                    continue
                df = self._df.get(q, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = tf + k1 * (1.0 - b + b * (dl / self._avgdl))
                score += idf * ((tf * (k1 + 1.0)) / denom)

            if score > 0.0:
                scored.append(
                    ReferenceGuidanceHit(
                        id=str(item["id"]),
                        score=round(score, 4),
                        pedagogical_notes=str(item["pedagogical_notes"]),
                        topic_tags=tuple(str(t) for t in item.get("topic_tags", [])),
                    )
                )

        scored.sort(key=lambda h: (-h.score, h.id))
        return scored[:top_k]
