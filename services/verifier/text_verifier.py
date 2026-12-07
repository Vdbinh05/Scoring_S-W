"""Deterministic 0-based Unicode code-point quote/offset verifier and audio timeline verifier."""
from __future__ import annotations

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

MAX_EVIDENCE_ID_LENGTH = 128
ALL_KNOWN_CRITERIA: frozenset[str] = frozenset({"TR", "TA", "CC", "LR", "GRA", "FC", "P"})


@dataclass(slots=True, frozen=True)
class CandidateTextEvidence:
    id: str
    criterion: str
    quote: str
    start: int
    end: int
    comment: str | None = None


@dataclass(slots=True, frozen=True)
class VerifiedTextEvidence:
    id: str
    criterion: str
    quote: str
    start: int
    end: int
    comment: str | None
    relocalized: bool = False


@dataclass(slots=True, frozen=True)
class EvidenceVerificationIssue:
    evidence_id: str
    reason: str
    detail: str


@dataclass(slots=True, frozen=True)
class TextVerificationResult:
    ok: bool
    verified: list[VerifiedTextEvidence]
    issues: list[EvidenceVerificationIssue]


def find_all_exact_occurrences(haystack: str, needle: str) -> list[tuple[int, int]]:
    if not needle:
        return []
    spans: list[tuple[int, int]] = []
    pos = haystack.find(needle, 0)
    while pos != -1:
        spans.append((pos, pos + len(needle)))
        pos = haystack.find(needle, pos + 1)
    return spans


def has_combining_boundary_split(raw_answer: str, start: int, end: int) -> str | None:
    """Detect NFD grapheme tearing (`BE-TKT-005`):
    - Reject if `start` lands on an orphaned Unicode combining mark (`unicodedata.combining > 0`).
    - Reject if `end` cuts immediately before a trailing combining mark belonging to `raw_answer[end - 1]`.
    """
    if unicodedata.combining(raw_answer[start]) > 0:
        return "quote_starts_on_combining_mark"
    if end < len(raw_answer) and unicodedata.combining(raw_answer[end]) > 0:
        return "quote_splits_trailing_combining_mark"
    return None


def _utf16_unit_len(prefix: str) -> int:
    return len(prefix.encode("utf-16-le")) // 2


def _utf8_byte_len(prefix: str) -> int:
    return len(prefix.encode("utf-8"))


def verify_text_evidence_batch(
    raw_answer: str,
    candidates: list[CandidateTextEvidence],
    *,
    allowed_criteria: Collection[str] | None = None,
) -> TextVerificationResult:
    """Verify every candidate quote against `raw_answer` using 0-based Unicode code points (`end` exclusive).

    - Enforces strict evidence ID bounds (`1..128` chars, non-empty, no NUL bytes) and task-scoped `allowed_criteria`
      so invalid model outputs never reach SQL persistence or `GET /assessments/{id}` DTO serialization (`BE-005`).
    - Never normalizes `raw_answer` (preserves `\\r\\n`, NFD combining marks, and non-BMP code points).
    - Rejects spans that split NFD base characters from their combining diacritics (`BE-TKT-005`).
    - If `raw_answer[start:end] == quote` holds directly on valid grapheme boundaries, preserves `(start, end)` verbatim.
    - If `start`/`end` drifted while `quote` exists verbatim on intact boundaries, relocalizes ONLY when unambiguous.
    """
    verified: list[VerifiedTextEvidence] = []
    issues: list[EvidenceVerificationIssue] = []
    seen_ids: set[str] = set()
    n_cp = len(raw_answer)
    valid_criteria = frozenset(allowed_criteria) if allowed_criteria is not None else ALL_KNOWN_CRITERIA

    for idx, item in enumerate(candidates):
        if not isinstance(item.id, str) or "\x00" in item.id or not item.id.strip():
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=f"invalid-id-{idx + 1}",
                    reason="invalid_evidence_id",
                    detail="Evidence id must be a non-empty string without NUL bytes.",
                )
            )
            continue

        ev_id = item.id.strip()
        if len(ev_id) > MAX_EVIDENCE_ID_LENGTH:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id[:32],
                    reason="evidence_id_too_long",
                    detail=f"Evidence id length {len(ev_id)} exceeds {MAX_EVIDENCE_ID_LENGTH}-character limit.",
                )
            )
            continue

        if ev_id in seen_ids:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="duplicate_evidence_id",
                    detail=f"Duplicate evidence id '{ev_id}'.",
                )
            )
            continue
        seen_ids.add(ev_id)

        if not isinstance(item.criterion, str) or item.criterion not in valid_criteria:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_task_criterion",
                    detail=f"Criterion {item.criterion!r} is not valid for the active task.",
                )
            )
            continue

        if (
            not isinstance(item.quote, str)
            or "\x00" in item.quote
            or (item.comment is not None and (not isinstance(item.comment, str) or "\x00" in item.comment))
            or isinstance(item.start, bool)
            or not isinstance(item.start, int)
            or isinstance(item.end, bool)
            or not isinstance(item.end, int)
        ):
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="invalid_evidence_schema",
                    detail="Evidence fields contain invalid scalar types or NUL bytes.",
                )
            )
            continue

        if not item.quote:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="empty_quote",
                    detail="Evidence quote must be non-empty.",
                )
            )
            continue

        # 1. Exact 0-based Unicode code-point match on raw unmodified answer
        if 0 <= item.start < item.end <= n_cp and raw_answer[item.start : item.end] == item.quote:
            split_err = has_combining_boundary_split(raw_answer, item.start, item.end)
            if split_err is not None:
                issues.append(
                    EvidenceVerificationIssue(
                        evidence_id=ev_id,
                        reason=split_err,
                        detail=f"Evidence span [{item.start}:{item.end}] tears a Unicode combining character sequence.",
                    )
                )
                continue
            verified.append(
                VerifiedTextEvidence(
                    id=ev_id,
                    criterion=item.criterion,
                    quote=item.quote,
                    start=item.start,
                    end=item.end,
                    comment=item.comment,
                    relocalized=False,
                )
            )
            continue

        # 2. Check intact verbatim occurrences in raw_answer
        all_occurrences = find_all_exact_occurrences(raw_answer, item.quote)
        if not all_occurrences:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="quote_not_in_raw_submission",
                    detail="Candidate quote does not exist verbatim in the raw unmodified answer.",
                )
            )
            continue

        intact_occurrences = [
            (s, e)
            for (s, e) in all_occurrences
            if has_combining_boundary_split(raw_answer, s, e) is None
        ]
        if not intact_occurrences:
            split_reason = (
                has_combining_boundary_split(raw_answer, all_occurrences[0][0], all_occurrences[0][1])
                or "combining_split"
            )
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason=split_reason,
                    detail="Quote matches only by tearing a Unicode NFD combining character sequence.",
                )
            )
            continue

        # 3. Single unambiguous intact occurrence -> deterministic relocalization
        if len(intact_occurrences) == 1:
            s0, e0 = intact_occurrences[0]
            verified.append(
                VerifiedTextEvidence(
                    id=ev_id,
                    criterion=item.criterion,
                    quote=item.quote,
                    start=s0,
                    end=e0,
                    comment=item.comment,
                    relocalized=True,
                )
            )
            continue

        # 4. Multiple intact occurrences (repeated phrase): disambiguate ONLY if `item.start` matches
        #    a deterministic encoding offset of exactly ONE occurrence.
        matched_spans: list[tuple[int, int]] = []
        for s_cand, e_cand in intact_occurrences:
            prefix = raw_answer[:s_cand]
            nfc_s = len(unicodedata.normalize("NFC", prefix))
            lf_s = len(prefix.replace("\r\n", "\n"))
            nfc_lf_s = len(unicodedata.normalize("NFC", prefix).replace("\r\n", "\n"))
            if item.start in {
                _utf16_unit_len(prefix),
                _utf8_byte_len(prefix),
                nfc_s,
                lf_s,
                nfc_lf_s,
            }:
                matched_spans.append((s_cand, e_cand))

        unique_matches = sorted(set(matched_spans))
        if len(unique_matches) == 1:
            s_fix, e_fix = unique_matches[0]
            verified.append(
                VerifiedTextEvidence(
                    id=ev_id,
                    criterion=item.criterion,
                    quote=item.quote,
                    start=s_fix,
                    end=e_fix,
                    comment=item.comment,
                    relocalized=True,
                )
            )
        else:
            issues.append(
                EvidenceVerificationIssue(
                    evidence_id=ev_id,
                    reason="ambiguous_repeated_quote_offset",
                    detail=(
                        f"Quote occurs {len(intact_occurrences)} times in raw answer and supplied span "
                        f"[{item.start}:{item.end}] could not be uniquely disambiguated."
                    ),
                )
            )

    return TextVerificationResult(ok=len(issues) == 0, verified=verified, issues=issues)


def verify_audio_evidence_span(start_ms: int, end_ms: int, duration_ms: int | None = None) -> bool:
    if start_ms < 0 or end_ms <= start_ms:
        return False
    if duration_ms is not None and end_ms > duration_ms:
        return False
    return True
