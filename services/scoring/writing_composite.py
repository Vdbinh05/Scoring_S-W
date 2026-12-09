"""Writing Task 1 subtype/grounded-context analyzer, Academic visual-source guard, GT letter register check,
and Full Writing `1:2` (`(T1 + 2*T2)/3`) composite rounding & eligibility guard (`sw-rounding-v1`).

Invariants (`#20 B4` & `Campaign 12 C3`):
- Academic Task 1 requires either an attached `visual_asset_id` or explicit grounded source data/stages in the prompt;
  when missing, `quality` is `incomplete` (`overall_estimate=None`, `TA=None`) and factual chart/diagram numbers are
  NEVER fabricated or confirmed!
- General Training Task 1 checks letter register (`formal | semi_formal | informal`) without misclassifying strong
  semi-formal letters containing isolated contractions as informal.
- Full Writing composite averages `(T1 + 2 * T2) / 3` using `sw-rounding-v1` (`.25->.5`, `.75->+1.0`, `.125->.0`, `.625->.5`),
  scoped strictly to the Writing skill (`is_four_skill_ielts_overall = False`), and requires both a valid materialized
  Task 1 (`TA/CC/LR/GRA` non-null) and compatible Task 2 (`TR/CC/LR/GRA` non-null, matching rubric & protocol versions).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal

from services.scoring.invariants import (
    VALID_HALF_BANDS,
    LimitationNotice,
    ScoringInvariantError,
    compute_task_overall_band,
    normalize_band_or_none,
)
from services.scoring.rubric import TASK1_CRITERIA_ORDER, TASK2_CRITERIA_ORDER

ROUNDING_VERSION = "sw-rounding-v1"
RegisterKind = Literal["formal", "semi_formal", "informal"]
Task1Subtype = Literal["gt_letter", "academic_report"]

TASK1_VISUAL_CONTEXT_MISSING_LIMITATION = LimitationNotice(
    code="task1_visual_context_missing",
    message=(
        "Academic Writing Task 1 prompt references an external visual without grounded source data or image "
        "attachment in sw-api-v1; Task Achievement (TA) and overall_estimate are withheld as null (incomplete) "
        "without fabricating chart numbers."
    ),
    message_vi=(
        "Đề Writing Task 1 Academic tham chiếu biểu đồ/hình ảnh bên ngoài nhưng không có dữ liệu nguồn hoặc tệp ảnh "
        "trong sw-api-v1; điểm TA và overall_estimate được giữ là null (incomplete), tuyệt đối không bịa số liệu."
    ),
)

MISSING_VISUAL_SOURCE_LIMITATION = LimitationNotice(
    code="missing_visual_source_cannot_verify_chart_data",
    message=(
        "Factual chart, table, map, or diagram accuracy cannot be verified without grounded visual source context."
    ),
    message_vi=(
        "Không thể xác minh độ chính xác số liệu biểu đồ, bảng, bản đồ hoặc sơ đồ khi thiếu ngữ cảnh nguồn hình ảnh."
    ),
)


class WritingCompositeEligibilityError(ScoringInvariantError):
    """Typed domain error raised when Full Writing 1:2 composite inputs are incomplete or incompatible."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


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


_EXPLICIT_GT_LETTER_INSTRUCTION_RE = re.compile(
    r"(?i)(?:\bwrite\s+a\s+letter\b|\bwrite\s+an\s+email\b|\bin\s+your\s+letter\b|"
    r"\bin\s+your\s+email\b|\bbegin\s+your\s+letter\b|\bbegin\s+your\s+email\b)"
)
_GT_LETTER_PROMPT_RE = re.compile(
    r"(?i)(?:\bwrite\s+a\s+letter\b|\bwrite\s+an\s+email\b|\bin\s+your\s+letter\b|"
    r"\bin\s+your\s+email\b|\bbegin\s+your\s+letter\b|\bbegin\s+your\s+email\b|"
    r"\bdear\s+(?:sir|madam|mr|ms|mrs|miss|dr|prof|[a-z]+)\b)"
)
_EXPLICIT_ACADEMIC_VISUAL_OVERRIDE_RE = re.compile(
    r"(?i)(?:\b(?:bar|pie|line|flow)\s*(?:charts?|graphs?)\b|"
    r"\b(?:charts?|graphs?|tables?|diagrams?|maps?|plans?|figures?|illustrations?|pictures?)\s+below\b|"
    r"\b(?:shown|illustrated|depicted|given)\s+below\b|"
    r"\bbelow\s+(?:shows?|illustrates?|compares?|depicts?|gives?)\b|"
    r"\bsummari[sz]e\s+the\s+information\s+by\s+selecting\s+and\s+reporting\b)"
)
_ACADEMIC_VISUAL_PROMPT_RE = re.compile(
    r"(?i)\b(bar\s+charts?|pie\s+charts?|line\s+graphs?|flow\s*charts?|charts?|graphs?|tables?|"
    r"diagrams?|maps?|(?:floor|site)\s+plans?|plans?\s+below|figures?|illustrations?|illustrates?|"
    r"pictures?|process|shown\s+below|below\s+shows?)\b"
)
_PROMPT_META_BOILERPLATE_RE = re.compile(
    r"(?i)(?:\bspend\s+about\s+\d+\s+minutes?\b|\bat\s+least\s+\d+\s+words?\b|\btask\s*1\b|"
    r"\b(?:between|from)\s+(?:18|19|20)\d{2}\s+(?:and|to|-|\u2013)\s+(?:18|19|20)\d{2}\b|"
    r"\bin\s+(?:18|19|20)\d{2}\s+and\s+(?:18|19|20)\d{2}\b)"
)
_EXPLICIT_GROUNDED_HEADER_RE = re.compile(
    r"(?i)\b(grounded\s+(?:source\s+)?data|source\s+data|dataset|data\s+values|process\s+stages|stages\s*:|steps\s*:)\b"
)
_PIPE_TABLE_ROW_RE = re.compile(r"(?m)^\s*\|.+\|.+\|\s*$")
_KEY_VALUE_NUMERIC_RE = re.compile(r"(?i)\b[a-z][a-z0-9 _/-]{1,30}\s*[:=]\s*\d+(?:\.\d+)?")
_ARROW_SEQUENCE_RE = re.compile(r"(?:->|→|=>)")
_NUMBERED_STAGE_RE = re.compile(
    r"(?im)(?:^\s*(?:stage|step)\s*\d+\b|^\s*\d+[\).\:]\s+[a-z]|\bstage\s*1\b.*\bstage\s*2\b.*\bstage\s*3\b|\bstep\s*1\b.*\bstep\s*2\b.*\bstep\s*3\b)"
)

_INFORMAL_RECIPIENT_RE = re.compile(
    r"(?i)\b(friend|penfriend|pen\s+pal|classmate|flatmate|roommate|cousin|brother|sister|relative|dear\s+[a-z]+\s*,)\b"
)
_SEMI_FORMAL_RECIPIENT_RE = re.compile(
    r"(?i)\b(landlord|landlady|neighbour|neighbor|building\s+manager|line\s+manager|your\s+manager|"
    r"your\s+employer|supervisor|professor|tutor|teacher|colleague|club\s+organizer|"
    r"(?:mr|ms|mrs|miss|dr|prof)\.?\s+[a-z]+)\b"
)
_FORMAL_RECIPIENT_RE = re.compile(
    r"(?i)\b(dear\s+sir\s+or\s+madam|dear\s+sir/madam|local\s+council|city\s+council|airline|airport|"
    r"insurance\s+company|bank|newspaper|editor|hotel\s+management|customer\s+service|director|ministry)\b"
)


@dataclass(slots=True, frozen=True)
class Task1PromptAnalysis:
    subtype: Task1Subtype
    expected_register: RegisterKind
    references_external_visual: bool
    has_grounded_source_context: bool
    visual_guard: AcademicTask1GuardOutcome | None


def _infer_expected_gt_register(prompt: str) -> RegisterKind:
    if _FORMAL_RECIPIENT_RE.search(prompt) and not _SEMI_FORMAL_RECIPIENT_RE.search(prompt):
        return "formal"
    if _SEMI_FORMAL_RECIPIENT_RE.search(prompt):
        return "semi_formal"
    if _INFORMAL_RECIPIENT_RE.search(prompt):
        return "informal"
    if _FORMAL_RECIPIENT_RE.search(prompt):
        return "formal"
    return "semi_formal"


def _has_grounded_academic_data_in_prompt(prompt: str) -> bool:
    cleaned = _PROMPT_META_BOILERPLATE_RE.sub(" ", prompt)
    if len(_PIPE_TABLE_ROW_RE.findall(cleaned)) >= 2:
        return True
    if len(_KEY_VALUE_NUMERIC_RE.findall(cleaned)) >= 2:
        return True
    if len(_ARROW_SEQUENCE_RE.findall(cleaned)) >= 2:
        return True
    if len(_NUMBERED_STAGE_RE.findall(cleaned)) >= 3:
        return True
    hdr_match = _EXPLICIT_GROUNDED_HEADER_RE.search(cleaned)
    if hdr_match is not None:
        after_header = cleaned[hdr_match.end() :]
        non_year_nums = [
            tok
            for tok in re.findall(r"\b\d+(?:\.\d+)?\b", after_header)
            if not (len(tok) == 4 and tok.startswith(("19", "20")))
        ]
        if len(non_year_nums) >= 2 or len(_ARROW_SEQUENCE_RE.findall(after_header)) >= 1:
            return True
    return False


def analyze_task1_prompt(
    prompt: str,
    *,
    visual_asset_id: str | None = None,
) -> Task1PromptAnalysis:
    """Deterministically classify Writing Task 1 prompt into `gt_letter` vs `academic_report`
    and check whether Academic prompts have grounded source data or an attached visual asset.
    """
    has_attached_visual = bool(visual_asset_id and visual_asset_id.strip())
    is_explicit_letter = bool(_EXPLICIT_GT_LETTER_INSTRUCTION_RE.search(prompt))
    is_letter = is_explicit_letter or bool(_GT_LETTER_PROMPT_RE.search(prompt))
    has_explicit_academic_visual = bool(_EXPLICIT_ACADEMIC_VISUAL_OVERRIDE_RE.search(prompt))
    refs_visual = bool(_ACADEMIC_VISUAL_PROMPT_RE.search(prompt))

    if not has_attached_visual and (
        (is_explicit_letter and not has_explicit_academic_visual)
        or (is_letter and not refs_visual)
    ):
        return Task1PromptAnalysis(
            subtype="gt_letter",
            expected_register=_infer_expected_gt_register(prompt),
            references_external_visual=False,
            has_grounded_source_context=True,
            visual_guard=None,
        )

    has_grounded = has_attached_visual or _has_grounded_academic_data_in_prompt(prompt)
    effective_asset = (
        visual_asset_id.strip()  # type: ignore[union-attr]
        if has_attached_visual
        else ("inline-grounded-prompt-data" if has_grounded else None)
    )
    guard = evaluate_academic_task1_visual_guard(visual_asset_id=effective_asset)
    return Task1PromptAnalysis(
        subtype="academic_report",
        expected_register="formal",
        references_external_visual=refs_visual or not is_letter,
        has_grounded_source_context=has_grounded,
        visual_guard=guard,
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
    r"(?i)\b(can't|won't|don't|didn't|isn't|aren't|i'm|i'll|i've|i'd|you're|we're|it's|that's)\b"
)


def evaluate_gt_task1_register(*, answer: str, expected_register: RegisterKind) -> GtRegisterCheckOutcome:
    has_formal = bool(_FORMAL_EXPLICIT_RE.search(answer))
    has_semi = bool(_SEMI_FORMAL_EXPLICIT_RE.search(answer))
    has_informal_salutation = bool(_INFORMAL_SALUTATION_RE.search(answer))
    has_informal_markers = bool(_INFORMAL_MARKERS_RE.search(answer))
    contraction_count = len(_CONTRACTIONS_RE.findall(answer))
    has_contractions = contraction_count > 0

    if (has_informal_salutation or has_informal_markers) and not (has_formal or has_semi):
        detected: RegisterKind = "informal"
    elif has_semi and not has_formal and not has_informal_salutation and not has_informal_markers:
        # Isolated contractions (<= 2) are acceptable in polite semi-formal letters ("Dear Mr. ... / Yours sincerely")
        detected = "informal" if contraction_count >= 3 else "semi_formal"
    elif has_formal and not has_semi:
        if has_informal_markers or has_informal_salutation:
            detected = "informal"
        elif has_contractions:
            detected = "semi_formal"
        else:
            detected = "formal"
    elif has_semi and has_formal:
        detected = "semi_formal"
    elif has_contractions:
        detected = "informal"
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
    ineligible_reason: str | None = None


def _round_ielts_half_band_rational(raw_mean: Fraction) -> Decimal:
    """Round an exact rational mean in [1, 9] once under `sw-rounding-v1`."""
    if raw_mean < Fraction(1) or raw_mean > Fraction(9):
        raise ScoringInvariantError(f"Mean {raw_mean} outside [1.0, 9.0].")
    half_steps = int((raw_mean * 2) + Fraction(1, 2))
    result = (Decimal(half_steps) / Decimal(2)).quantize(Decimal("0.1"))
    if result not in VALID_HALF_BANDS:
        raise ScoringInvariantError(f"Rounded band {result} outside valid domain.")
    return result


def compute_full_writing_composite(
    *,
    task1_band: Decimal | float | int | None,
    task2_band: Decimal | float | int | None,
    task1_raw_mean: Decimal | Fraction | None = None,
    task2_raw_mean: Decimal | Fraction | None = None,
) -> WritingSkillCompositeResult:
    """Compute single-skill Writing composite `(T1 + 2 * T2) / 3` using `sw-rounding-v1`.

    - Weights exact unrounded criterion means (`task1_raw_mean`, `task2_raw_mean`) when supplied so
      display rounding happens ONCE (avoiding double-rounding drift at boundaries like 6.0 / 6.25).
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
            ineligible_reason="missing_task_band",
        )

    m1 = Fraction(task1_raw_mean) if task1_raw_mean is not None else Fraction(b1)
    m2 = Fraction(task2_raw_mean) if task2_raw_mean is not None else Fraction(b2)
    weighted_mean = (m1 + (2 * m2)) / 3
    rounded = _round_ielts_half_band_rational(weighted_mean)
    return WritingSkillCompositeResult(
        skill="writing",
        rounding_version=ROUNDING_VERSION,
        task1_band=b1,
        task2_band=b2,
        writing_band_estimate=rounded,
        is_four_skill_ielts_overall=False,
        ineligible_reason=None,
    )


def _extract_criteria_map(criteria: Any) -> dict[str, Decimal | None] | None:
    if not isinstance(criteria, (list, tuple)) or len(criteria) != 4:
        return None
    out: dict[str, Decimal | None] = {}
    for item in criteria:
        code = item.get("code") if isinstance(item, dict) else getattr(item, "code", None)
        band = item.get("band") if isinstance(item, dict) else getattr(item, "band", None)
        if not isinstance(code, str) or code in out:
            return None
        out[code] = normalize_band_or_none(band)
    return out


def compute_full_writing_composite_from_assessments(
    *,
    task1_assessment: Any | None,
    task2_assessment: Any | None,
    strict: bool = False,
) -> WritingSkillCompositeResult:
    """Compute full Writing `1:2` estimate `(T1 + 2 * T2) / 3` ONLY when both a valid materialized Task 1
    (`TA/CC/LR/GRA` non-null) and compatible Task 2 (`TR/CC/LR/GRA` non-null, matching rubric/protocol scope)
    are supplied; otherwise return `writing_band_estimate=None` (or raise `WritingCompositeEligibilityError` when `strict=True`).
    """

    def _fail(reason_code: str, message: str) -> WritingSkillCompositeResult:
        if strict:
            raise WritingCompositeEligibilityError(reason_code, message)
        return WritingSkillCompositeResult(
            skill="writing",
            rounding_version=ROUNDING_VERSION,
            task1_band=None,
            task2_band=None,
            writing_band_estimate=None,
            is_four_skill_ielts_overall=False,
            ineligible_reason=reason_code,
        )

    if task1_assessment is None or task2_assessment is None:
        return _fail(
            "missing_task_component",
            "Full Writing 1:2 composite requires both a materialized Task 1 and a materialized Task 2 assessment.",
        )

    def _field(obj: Any, attr: str, dict_key: str | None = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(dict_key or attr)
        return getattr(obj, attr, None)

    q1 = _field(task1_assessment, "quality")
    q2 = _field(task2_assessment, "quality")
    if q1 not in {"provisional", "calibrated"} or q2 not in {"provisional", "calibrated"}:
        return _fail(
            "component_quality_ineligible",
            f"Full Writing 1:2 composite forbids incomplete/needs_human_review components (got task1={q1!r}, task2={q2!r}).",
        )

    versions_1 = _field(task1_assessment, "versions")
    versions_2 = _field(task2_assessment, "versions")
    rub1 = (
        versions_1.get("rubric")
        if isinstance(versions_1, dict)
        else (getattr(versions_1, "rubric", None) if versions_1 is not None else _field(task1_assessment, "version_rubric"))
    )
    rub2 = (
        versions_2.get("rubric")
        if isinstance(versions_2, dict)
        else (getattr(versions_2, "rubric", None) if versions_2 is not None else _field(task2_assessment, "version_rubric"))
    )
    prot1 = (
        versions_1.get("protocol")
        if isinstance(versions_1, dict)
        else (getattr(versions_1, "protocol", None) if versions_1 is not None else _field(task1_assessment, "version_protocol"))
    )
    prot2 = (
        versions_2.get("protocol")
        if isinstance(versions_2, dict)
        else (getattr(versions_2, "protocol", None) if versions_2 is not None else _field(task2_assessment, "version_protocol"))
    )
    if not rub1 or not prot1 or rub1 != rub2 or prot1 != prot2:
        return _fail(
            "rubric_or_protocol_mismatch",
            f"Incompatible rubric/protocol scope between Task 1 ({rub1!r}/{prot1!r}) and Task 2 ({rub2!r}/{prot2!r}).",
        )

    c1_map = _extract_criteria_map(_field(task1_assessment, "criteria"))
    c2_map = _extract_criteria_map(_field(task2_assessment, "criteria"))
    if c1_map is None or set(c1_map.keys()) != set(TASK1_CRITERIA_ORDER):
        return _fail(
            "incompatible_task_criteria",
            f"Task 1 component must carry non-duplicate criteria {TASK1_CRITERIA_ORDER}.",
        )
    if c2_map is None or set(c2_map.keys()) != set(TASK2_CRITERIA_ORDER):
        return _fail(
            "incompatible_task_criteria",
            f"Task 2 component must carry non-duplicate criteria {TASK2_CRITERIA_ORDER}.",
        )
    if any(v is None for v in c1_map.values()) or any(v is None for v in c2_map.values()):
        return _fail(
            "null_criterion_band",
            "Full Writing 1:2 composite requires all four criterion bands on both Task 1 and Task 2 to be non-null.",
        )

    t1_computed = compute_task_overall_band("task1", c1_map)
    t2_computed = compute_task_overall_band("task2", c2_map)
    t1_reported = normalize_band_or_none(_field(task1_assessment, "overall_estimate"))
    t2_reported = normalize_band_or_none(_field(task2_assessment, "overall_estimate"))
    if (
        t1_computed is None
        or t2_computed is None
        or (t1_reported is not None and t1_reported != t1_computed)
        or (t2_reported is not None and t2_reported != t2_computed)
    ):
        return _fail(
            "component_overall_mismatch",
            "Component overall_estimate is null or inconsistent with its four criterion bands.",
        )

    t1_raw_mean = sum(
        (Fraction(c1_map[code]) for code in TASK1_CRITERIA_ORDER if c1_map[code] is not None),
        start=Fraction(0),
    ) / len(TASK1_CRITERIA_ORDER)
    t2_raw_mean = sum(
        (Fraction(c2_map[code]) for code in TASK2_CRITERIA_ORDER if c2_map[code] is not None),
        start=Fraction(0),
    ) / len(TASK2_CRITERIA_ORDER)

    return compute_full_writing_composite(
        task1_band=t1_computed,
        task2_band=t2_computed,
        task1_raw_mean=t1_raw_mean,
        task2_raw_mean=t2_raw_mean,
    )
