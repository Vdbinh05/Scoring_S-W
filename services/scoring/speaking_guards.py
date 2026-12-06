"""Milestone B4 Speaking domain guards (`#20 B4`):
- Separate `raw_transcript` (preserving fillers `um`/`uh` + ms spans on raw audio) vs `normalized_transcript`.
- Hard rule: **No audio -> no `P` (Pronunciation) band and no Speaking `overall_estimate`** (`None`, `incomplete`).
- Hard rule: **Never map Azure 0-100 (`PronScore` / `AccuracyScore`) linearly to IELTS 1.0-9.0**.
- Hard rule: Missing required Speaking parts (`part1`, `part2`, `part3`) -> `incomplete` (`overall_estimate=None`).
- Hard rule: Unvalidated `mock` Speaking -> `deferred` (`mock_speaking_unvalidated`), preserving learner submission.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from services.scoring.invariants import compute_task_overall_band, normalize_band_or_none

REQUIRED_FULL_SPEAKING_PARTS: frozenset[str] = frozenset({"part1", "part2", "part3"})
_FILLER_RE = re.compile(r"\b(?:um+|uh+|er+|erm+|hmm+)\b", re.IGNORECASE)


class LinearAzureMappingForbiddenError(ValueError):
    """Raised if any caller attempts to linearly map a 0-100 acoustic score onto IELTS 1.0-9.0."""


@dataclass(slots=True, frozen=True)
class RawTranscriptSegment:
    part: Literal["part1", "part2", "part3"]
    verbatim_text: str
    start_ms: int
    end_ms: int


@dataclass(slots=True, frozen=True)
class TranscriptPair:
    raw_transcript: tuple[RawTranscriptSegment, ...]
    normalized_transcript: str


def build_transcript_pair(segments: list[RawTranscriptSegment]) -> TranscriptPair:
    """Keep verbatim `raw_transcript` (with fillers and ms spans) distinct from cleaned `normalized_transcript`."""
    for seg in segments:
        if seg.start_ms < 0 or seg.end_ms <= seg.start_ms:
            raise ValueError(f"Invalid audio segment timestamps [{seg.start_ms}, {seg.end_ms}).")
    cleaned_parts: list[str] = []
    for seg in segments:
        stripped = _FILLER_RE.sub("", seg.verbatim_text)
        stripped = re.sub(r"\s{2,}", " ", stripped).strip()
        if stripped:
            cleaned_parts.append(stripped)
    return TranscriptPair(
        raw_transcript=tuple(segments),
        normalized_transcript=" ".join(cleaned_parts),
    )


def reject_linear_azure_score_mapping(azure_score_0_to_100: float) -> None:
    """Explicit domain guard prohibiting linear `score / 100 * 9` conversion to IELTS bands."""
    raise LinearAzureMappingForbiddenError(
        f"Linear mapping of Azure acoustic score ({azure_score_0_to_100}) to an IELTS band is strictly prohibited."
    )


@dataclass(slots=True, frozen=True)
class SpeakingGuardEvaluation:
    defer_job: bool
    quality: Literal["provisional", "calibrated", "incomplete", "needs_human_review"] | None
    overall_estimate: Decimal | None
    criteria_bands: dict[str, Decimal | None]
    reason_code: str | None


def evaluate_speaking_submission_guards(
    *,
    mode: Literal["daily", "advanced", "mock"],
    has_raw_audio: bool,
    audio_duration_ms: int,
    present_parts: set[str],
    candidate_criteria: dict[str, Decimal | float | int | None],
    speaking_calibration_validated: bool = False,
) -> SpeakingGuardEvaluation:
    """Enforce non-negotiable IELTS Speaking integrity rules."""
    # 1. Unvalidated `mock` Speaking defers honestly while preserving submission
    if mode == "mock" and not speaking_calibration_validated:
        return SpeakingGuardEvaluation(
            defer_job=True,
            quality=None,
            overall_estimate=None,
            criteria_bands={"FC": None, "LR": None, "GRA": None, "P": None},
            reason_code="mock_speaking_unvalidated",
        )

    fc = normalize_band_or_none(candidate_criteria.get("FC"))
    lr = normalize_band_or_none(candidate_criteria.get("LR"))
    gra = normalize_band_or_none(candidate_criteria.get("GRA"))
    p_band = normalize_band_or_none(candidate_criteria.get("P"))

    # 2. No audio -> NO Pronunciation (`P = None`) and NO Speaking overall (`overall_estimate = None`)!
    if not has_raw_audio or audio_duration_ms <= 0:
        return SpeakingGuardEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            reason_code="missing_audio_no_pronunciation_or_overall",
        )

    # 3. Missing required Speaking parts (`part1`, `part2`, `part3`) -> `incomplete`, `overall_estimate = None`
    if not REQUIRED_FULL_SPEAKING_PARTS.issubset(present_parts):
        return SpeakingGuardEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": p_band},
            reason_code="missing_required_speaking_parts",
        )

    bands = {"FC": fc, "LR": lr, "GRA": gra, "P": p_band}
    overall = compute_task_overall_band("speaking_full", bands)
    if overall is None:
        return SpeakingGuardEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands=bands,
            reason_code="incomplete_speaking_criteria",
        )

    return SpeakingGuardEvaluation(
        defer_job=False,
        quality="calibrated" if speaking_calibration_validated else "provisional",
        overall_estimate=overall,
        criteria_bands=bands,
        reason_code=None,
    )
