"""Milestone B4 Writing foundations: Academic Task 1 visual-source guard, GT Task 1 register check,
and Full Writing `1:2` (`(T1 + 2*T2)/3`) composite rounding (`sw-rounding-v1`).

Invariants (`#20 B4`):
- Academic Task 1 requires `visual_asset_id`; when missing, quality is `incomplete` (`overall_estimate=None`)
  and factual chart/diagram numbers are NEVER confirmed without the original visual!
- General Training Task 1 checks letter register (`formal | semi_formal | informal`).
- Full Writing composite averages `(T1 + 2 * T2) / 3` using `sw-rounding-v1` (`.25->.5`, `.75->+1.0`, `.125->.0`, `.625->.5`),
  scoped strictly to the Writing skill (`is_four_skill_ielts_overall = False`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from services.scoring.invariants import normalize_band_or_none, round_ielts_half_band

ROUNDING_VERSION = "sw-rounding-v1"
RegisterKind = Literal["formal", "semi_formal", "informal"]


@dataclass(slots=True, frozen=True)
class AcademicTask1GuardOutcome:
    can_verify_factual_chart_numbers: bool
    quality: Literal["provisional", "incomplete"]
    overall_estimate: Decimal | None
    limitation_code: str


def evaluate_academic_task1_visual_guard(
    *,
    visual_asset_id: str | None,
    tentative_overall: Decimal | None = None,
) -> AcademicTask1GuardOutcome:
    """Enforce hard rule: without the original chart/visual source, NEVER confirm factual data accuracy (`incomplete`)."""
    if not visual_asset_id or not visual_asset_id.strip():
        return AcademicTask1GuardOutcome(
            can_verify_factual_chart_numbers=False,
            quality="incomplete",
            overall_estimate=None,
            limitation_code="missing_visual_source_cannot_verify_chart_data",
        )
    return AcademicTask1GuardOutcome(
        can_verify_factual_chart_numbers=True,
        quality="provisional",
        overall_estimate=normalize_band_or_none(tentative_overall),
        limitation_code="visual_source_attached_single_task_scope",
    )


@dataclass(slots=True, frozen=True)
class GtRegisterCheckOutcome:
    expected_register: RegisterKind
    detected_register: RegisterKind
    matches_expected: bool
    advisory_code: str


_FORMAL_EXPLICIT_RE = re.compile(
    r"(?i)\b(dear\s+sir\s+or\s+madam|dear\s+sir/madam|to\s+whom\s+it\s+may\s+concern|yours\s+faithfully)\b"
)
_SEMI_FORMAL_EXPLICIT_RE = re.compile(
    r"(?i)(?:\bdear\s+(?:mr|ms|mrs|miss|dr|prof)\.?\s+[a-z][a-z'\-]+|\b(?:yours\s+sincerely|kind\s+regards|best\s+regards)\b)"
)
_INFORMAL_SALUTATION_RE = re.compile(
    r"(?i)\bdear\s+(?!(?:sir|madam|mr|ms|mrs|miss|dr|prof)\b)[a-z][a-z'\-]*\s*,"
)
_INFORMAL_MARKERS_RE = re.compile(
    r"(?i)\b(hi|hey|hello|best\s+wishes|warm\s+wishes|all\s+the\s+best|lots\s+of\s+love|cheers|take\s+care|see\s+you\s+soon)\b"
)
_CONTRACTIONS_RE = re.compile(
    r"(?i)\b(can't|won't|don't|didn't|isn't|aren't|i'm|i'll|i've|you're|we're|it's|that's)\b"
)


def evaluate_gt_task1_register(*, answer: str, expected_register: RegisterKind) -> GtRegisterCheckOutcome:
    has_formal = bool(_FORMAL_EXPLICIT_RE.search(answer))
    has_semi = bool(_SEMI_FORMAL_EXPLICIT_RE.search(answer))
    has_informal_salutation = bool(_INFORMAL_SALUTATION_RE.search(answer))
    has_informal_markers = bool(_INFORMAL_MARKERS_RE.search(answer))
    has_contractions = bool(_CONTRACTIONS_RE.search(answer))

    if has_contractions:
        detected: RegisterKind = "informal"
    elif (has_informal_salutation or has_informal_markers) and not (has_formal or has_semi):
        detected = "informal"
    elif has_semi and not has_formal:
        detected = "semi_formal"
    elif has_formal and not has_semi:
        detected = "formal"
    elif has_semi and has_formal:
        detected = "semi_formal"
    else:
        detected = "semi_formal"

    matched = detected == expected_register
    return GtRegisterCheckOutcome(
        expected_register=expected_register,
        detected_register=detected,
        matches_expected=matched,
        advisory_code="register_aligned" if matched else f"register_mismatch_expected_{expected_register}",
    )


@dataclass(slots=True, frozen=True)
class WritingSkillCompositeResult:
    skill: Literal["writing"]
    rounding_version: str
    task1_band: Decimal | None
    task2_band: Decimal | None
    writing_band_estimate: Decimal | None
    is_four_skill_ielts_overall: Literal[False]


def compute_full_writing_composite(
    *,
    task1_band: Decimal | float | int | None,
    task2_band: Decimal | float | int | None,
) -> WritingSkillCompositeResult:
    """Compute single-skill Writing composite `(T1 + 2 * T2) / 3` using `sw-rounding-v1`.

    - Returns `writing_band_estimate=None` when either task band is `None` (never `0`).
    - Explicitly tags `is_four_skill_ielts_overall=False`.
    """
    b1 = normalize_band_or_none(task1_band)
    b2 = normalize_band_or_none(task2_band)
    if b1 is None or b2 is None:
        return WritingSkillCompositeResult(
            skill="writing",
            rounding_version=ROUNDING_VERSION,
            task1_band=b1,
            task2_band=b2,
            writing_band_estimate=None,
            is_four_skill_ielts_overall=False,
        )

    weighted_mean = (b1 + (Decimal(2) * b2)) / Decimal(3)
    rounded = round_ielts_half_band(weighted_mean)
    return WritingSkillCompositeResult(
        skill="writing",
        rounding_version=ROUNDING_VERSION,
        task1_band=b1,
        task2_band=b2,
        writing_band_estimate=rounded,
        is_four_skill_ielts_overall=False,
    )
