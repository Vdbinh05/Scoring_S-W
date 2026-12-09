"""Milestone B4 & Campaign 12 C2 Speaking domain guards & Part 1/2/3 evaluator (`#20 B4`, `BE-12-022`):
- Separate `raw_transcript` (preserving fillers `um`/`uh` + ms spans on raw audio) vs `normalized_transcript`.
- Hard rule: **No audio or no acoustic Pronunciation Assessment -> `P = None` (never `0`, never guessed from text!)
  and `overall_estimate = None` (`quality = "incomplete"`)** with `pronunciation_requires_audio_assessment` +
  `MANDATORY_SINGLE_TASK_LIMITATION`.
- Hard rule: **Never map Azure 0-100 (`PronScore` / `AccuracyScore`) linearly to IELTS 1.0-9.0**.
- Hard rule: Missing required Speaking parts (`part1`, `part2`, `part3`) -> `incomplete` (`overall_estimate=None`).
- Hard rule: Unvalidated `mock` Speaking -> `deferred` (`mock_speaking_unvalidated`), preserving learner submission.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from services.scoring.invariants import (
    MANDATORY_SINGLE_TASK_LIMITATION,
    PROVISIONAL_UNCALIBRATED_LIMITATION,
    LimitationNotice,
    compute_task_overall_band,
    normalize_band_or_none,
)
from services.verifier.audio_verifier import (
    CandidateAudioEvidence,
    VerifiedAudioEvidence,
    verify_audio_evidence_batch,
    verify_v2_speaking_evidence_batch,
)

if TYPE_CHECKING:
    from services.providers.speech_adapters import (
        PronunciationAssessmentPayload,
        TranscriptSegmentSpan,
    )

REQUIRED_FULL_SPEAKING_PARTS: frozenset[str] = frozenset({"part1", "part2", "part3"})
_FILLER_RE = re.compile(r"\b(?:um+|uh+|er+|erm+|hmm+)\b", re.IGNORECASE)

PRONUNCIATION_REQUIRES_AUDIO_LIMITATION = LimitationNotice(
    code="pronunciation_requires_audio_assessment",
    message=(
        "Pronunciation (P) requires verified raw audio and acoustic pronunciation assessment; "
        "P and overall_estimate are withheld as null (never 0 or guessed from transcript text)."
    ),
    message_vi=(
        "Tiêu chí Phát âm (P) bắt buộc có âm thanh gốc và phân tích âm học hợp lệ; "
        "P và overall_estimate được giữ là null (không bao giờ gán 0 hoặc đoán từ văn bản ASR)."
    ),
)

PRONUNCIATION_ACOUSTIC_RUBRIC_UNAVAILABLE_LIMITATION = LimitationNotice(
    code="pronunciation_acoustic_rubric_unavailable",
    message=(
        "Acoustic pronunciation observations were collected separately and preserved as evidence, "
        "but no validated acoustic Pronunciation (P) rubric consumed them; P and overall_estimate "
        "are withheld as null (never guessed from transcript text or mapped linearly from 0-100 scores)."
    ),
    message_vi=(
        "Dữ liệu âm học phát âm đã được thu thập và lưu riêng làm bằng chứng, nhưng chưa có rubric "
        "đánh giá Phát âm (P) tiêu thụ trực tiếp dữ liệu âm học đã xác minh; P và overall_estimate "
        "được giữ là null (không đoán từ văn bản ASR hay quy đổi tuyến tính từ thang 0-100)."
    ),
)

SINGLE_PART_SPEAKING_PRACTICE_LIMITATION = LimitationNotice(
    code="single_part_speaking_practice_only",
    message=(
        "Single-part Speaking practice estimate covers only the submitted part and is never a "
        "holistic 3-part IELTS Speaking session score or a 4-skill IELTS Overall Band Score."
    ),
    message_vi=(
        "Điểm luyện tập Speaking từng phần chỉ phản ánh riêng phần đã nộp, không phải điểm "
        "Speaking toàn bài 3 phần hay điểm IELTS Overall 4 kỹ năng."
    ),
)

SINGLE_QUESTION_SPEAKING_PRACTICE_LIMITATION = LimitationNotice(
    code="single_question_speaking_practice_only",
    message=(
        "Single-question Speaking practice provides per-question diagnostic feedback only; "
        "overall_estimate is always withheld as null and never averaged into a full IELTS Speaking band "
        "or a 4-skill IELTS Overall Band Score."
    ),
    message_vi=(
        "Luyện tập Speaking từng câu lẻ chỉ cung cấp nhận xét chẩn đoán theo từng câu; "
        "overall_estimate luôn được giữ là null và tuyệt đối không tính trung bình thành band Speaking toàn bài "
        "hay điểm IELTS Overall 4 kỹ năng."
    ),
)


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


def _normalize_transcript_text(text: str) -> str:
    stripped = _FILLER_RE.sub("", text)
    return re.sub(r"\s{2,}", " ", stripped).strip()


def build_transcript_pair(
    segments: list[RawTranscriptSegment],
    *,
    fallback_unaligned_texts: Sequence[str] = (),
) -> TranscriptPair:
    """Keep verbatim `raw_transcript` (with fillers and ms spans) distinct from cleaned `normalized_transcript`."""
    for seg in segments:
        if seg.start_ms < 0 or seg.end_ms <= seg.start_ms:
            raise ValueError(f"Invalid audio segment timestamps [{seg.start_ms}, {seg.end_ms}).")
    cleaned_parts: list[str] = []
    if segments:
        for seg in segments:
            stripped = _normalize_transcript_text(seg.verbatim_text)
            if stripped:
                cleaned_parts.append(stripped)
    else:
        for raw in fallback_unaligned_texts:
            stripped = _normalize_transcript_text(raw)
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


_UNSET = object()


def _is_pos_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value > 0


def _is_valid_score_0_100(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    num = float(value)
    return math.isfinite(num) and 0.0 <= num <= 100.0


def _is_non_empty_clean_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\x00" not in value


def is_valid_pronunciation_assessment_payload(pa: Any) -> bool:
    """Strictly validate acoustic `PronunciationAssessmentPayload` before allowing `P` to be scored."""
    if pa is None:
        return False
    if not _is_pos_int(getattr(pa, "duration_ms", None)):
        return False
    if not _is_pos_int(getattr(pa, "estimated_audio_seconds", None)):
        return False
    rep_sec = getattr(pa, "provider_reported_audio_seconds", None)
    if rep_sec is not None and not _is_pos_int(rep_sec):
        return False
    for str_attr in ("provider_id", "region", "stable_resource_key", "recognized_text"):
        if not _is_non_empty_clean_str(getattr(pa, str_attr, None)):
            return False
    for req_score in ("accuracy_score", "fluency_score"):
        if not _is_valid_score_0_100(getattr(pa, req_score, None)):
            return False
    # Unscripted Azure PA omits ReferenceText and may return CompletenessScore as None (C13-BE-07)
    for opt_score in ("completeness_score", "prosody_score", "pron_score"):
        val = getattr(pa, opt_score, None)
        if val is not None and not _is_valid_score_0_100(val):
            return False
    words = getattr(pa, "words", None)
    if not isinstance(words, (tuple, list)) or len(words) == 0:
        return False
    for w in words:
        if not _is_non_empty_clean_str(getattr(w, "word", None)):
            return False
        if not _is_non_empty_clean_str(getattr(w, "error_type", None)):
            return False
        if not _is_valid_score_0_100(getattr(w, "accuracy_score", None)):
            return False
        ws = getattr(w, "start_ms", None)
        we = getattr(w, "end_ms", None)
        if (
            isinstance(ws, bool)
            or not isinstance(ws, int)
            or isinstance(we, bool)
            or not isinstance(we, int)
            or ws < 0
            or we <= ws
        ):
            return False
    return True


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
    has_acoustic_pa: bool = True,
    pronunciation_assessment: Any = _UNSET,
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

    # 2. No valid raw audio -> NO Pronunciation (`P = None`) and NO Speaking overall (`overall_estimate = None`)!
    if not (isinstance(has_raw_audio, bool) and has_raw_audio) or not _is_pos_int(audio_duration_ms):
        return SpeakingGuardEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            reason_code="missing_audio_no_pronunciation_or_overall",
        )

    # 2b. Missing or invalid acoustic Pronunciation Assessment -> withhold `P = None` and `overall_estimate = None`!
    if not (isinstance(has_acoustic_pa, bool) and has_acoustic_pa) or (
        pronunciation_assessment is not _UNSET
        and not is_valid_pronunciation_assessment_payload(pronunciation_assessment)
    ):
        return SpeakingGuardEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            reason_code="pronunciation_requires_audio_assessment",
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


@dataclass(slots=True, frozen=True)
class SpeakingPartInput:
    part: Literal["part1", "part2", "part3"]
    prompt: str
    segments: tuple[TranscriptSegmentSpan, ...]
    cue_card_bullets: tuple[str, ...] = ()
    preparation_seconds: int | None = None
    audio_artifact_id: str | None = None
    audio_duration_ms: int | None = None
    pronunciation_assessment: PronunciationAssessmentPayload | None = None


@dataclass(slots=True, frozen=True)
class SpeakingV2PartInput:
    part: Literal["part1", "part2", "part3"]
    audio_artifact_id: str
    audio_duration_ms: int
    prompt: str
    segments: tuple[TranscriptSegmentSpan, ...]
    pronunciation_assessment: PronunciationAssessmentPayload | None = None
    raw_text: str | None = None


@dataclass(slots=True, frozen=True)
class SpeakingAssessmentEvaluation:
    defer_job: bool
    quality: Literal["provisional", "calibrated", "incomplete", "needs_human_review"] | None
    overall_estimate: Decimal | None
    criteria_bands: dict[str, Decimal | None]
    transcript_pair: TranscriptPair
    present_parts: frozenset[str]
    verified_audio_evidence: tuple[VerifiedAudioEvidence, ...]
    limitations: tuple[LimitationNotice, ...]
    reason_code: str | None
    is_four_skill_ielts_overall: bool = False


def evaluate_speaking_foundation(
    *,
    mode: Literal["daily", "advanced", "mock"],
    parts: Sequence[SpeakingPartInput],
    has_raw_audio: bool,
    audio_duration_ms: int,
    candidate_criteria: dict[str, Decimal | float | int | str | None],
    candidate_audio_evidence: Sequence[CandidateAudioEvidence],
    pronunciation_assessment: PronunciationAssessmentPayload | None,
    speaking_calibration_validated: bool = False,
) -> SpeakingAssessmentEvaluation:
    """Pure Speaking Part 1/2/3 evaluator enforcing AudioEvidence bounds and the Pronunciation hard honesty invariant.

    - `FC`, `LR`, `GRA` may be evaluated from verified ASR transcript + timestamps (`[1.0..9.0]` step `0.5` or `None`).
    - `P` (*Pronunciation*) is scored ONLY when valid raw audio (`has_raw_audio and audio_duration_ms > 0`),
      valid `AudioEvidence` (`verify_audio_evidence_batch`), AND valid acoustic `PronunciationAssessmentPayload` exist.
    - When transcript-only or PA is absent/failed/unconsented, `P` MUST be `None` (never `0`, never guessed from text!),
      `overall_estimate` MUST be `None`, `quality` MUST be `"incomplete"`, and `limitations` MUST include
      `PRONUNCIATION_REQUIRES_AUDIO_LIMITATION` + `MANDATORY_SINGLE_TASK_LIMITATION`.
    """
    raw_segments: list[RawTranscriptSegment] = []
    present_parts: set[str] = set()
    for p_inp in parts:
        has_spoken_text = False
        for seg in p_inp.segments:
            if _is_non_empty_clean_str(seg.text):
                has_spoken_text = True
            raw_segments.append(
                RawTranscriptSegment(
                    part=p_inp.part,
                    verbatim_text=seg.text,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )
        if has_spoken_text:
            present_parts.add(p_inp.part)
    transcript_pair = build_transcript_pair(raw_segments)

    if mode == "mock" and not speaking_calibration_validated:
        return SpeakingAssessmentEvaluation(
            defer_job=True,
            quality=None,
            overall_estimate=None,
            criteria_bands={"FC": None, "LR": None, "GRA": None, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=(),
            limitations=(MANDATORY_SINGLE_TASK_LIMITATION,),
            reason_code="mock_speaking_unvalidated",
            is_four_skill_ielts_overall=False,
        )

    fc = normalize_band_or_none(candidate_criteria.get("FC"))
    lr = normalize_band_or_none(candidate_criteria.get("LR"))
    gra = normalize_band_or_none(candidate_criteria.get("GRA"))
    candidate_p = normalize_band_or_none(candidate_criteria.get("P"))

    valid_raw_audio = isinstance(has_raw_audio, bool) and has_raw_audio and _is_pos_int(audio_duration_ms)
    audio_ver = (
        verify_audio_evidence_batch(list(candidate_audio_evidence), audio_duration_ms=audio_duration_ms)
        if valid_raw_audio
        else None
    )
    verified_ev = tuple(audio_ver.verified) if (audio_ver is not None and audio_ver.ok) else ()
    has_valid_p_evidence = any(ev.criterion == "P" for ev in verified_ev)
    has_valid_acoustic_pa = (
        valid_raw_audio
        and is_valid_pronunciation_assessment_payload(pronunciation_assessment)
        and audio_ver is not None
        and audio_ver.ok
        and len(verified_ev) > 0
        and has_valid_p_evidence
    )

    limitations: list[LimitationNotice] = [MANDATORY_SINGLE_TASK_LIMITATION]
    if not speaking_calibration_validated:
        limitations.append(PROVISIONAL_UNCALIBRATED_LIMITATION)

    if not has_valid_acoustic_pa:
        limitations.append(PRONUNCIATION_REQUIRES_AUDIO_LIMITATION)
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=tuple(ev for ev in verified_ev if ev.criterion != "P"),
            limitations=tuple(limitations),
            reason_code="pronunciation_requires_audio_assessment",
            is_four_skill_ielts_overall=False,
        )

    guard_res = evaluate_speaking_submission_guards(
        mode=mode,
        has_raw_audio=has_raw_audio,
        audio_duration_ms=audio_duration_ms,
        present_parts=present_parts,
        candidate_criteria={"FC": fc, "LR": lr, "GRA": gra, "P": candidate_p},
        speaking_calibration_validated=speaking_calibration_validated,
        has_acoustic_pa=has_valid_acoustic_pa,
        pronunciation_assessment=pronunciation_assessment,
    )
    if guard_res.quality == "incomplete" and guard_res.reason_code is not None:
        limitations.append(
            LimitationNotice(
                code=guard_res.reason_code,
                message=f"Speaking assessment incomplete ({guard_res.reason_code}); overall_estimate is null.",
                message_vi=f"Đánh giá Speaking chưa đủ dữ liệu ({guard_res.reason_code}); overall_estimate là null.",
            )
        )

    return SpeakingAssessmentEvaluation(
        defer_job=guard_res.defer_job,
        quality=guard_res.quality,
        overall_estimate=guard_res.overall_estimate,
        criteria_bands=guard_res.criteria_bands,
        transcript_pair=transcript_pair,
        present_parts=frozenset(present_parts),
        verified_audio_evidence=verified_ev,
        limitations=tuple(limitations),
        reason_code=guard_res.reason_code,
        is_four_skill_ielts_overall=False,
    )


def _has_complete_valid_v2_pa(
    *,
    required_parts: frozenset[str],
    parts: Sequence[SpeakingPartInput | SpeakingV2PartInput],
    pronunciation_assessment: PronunciationAssessmentPayload | None,
    pronunciation_assessments: (
        Sequence[PronunciationAssessmentPayload | None]
        | Mapping[str, PronunciationAssessmentPayload | None]
        | None
    ),
    pa_skipped_reason: str | None,
) -> bool:
    if pa_skipped_reason is not None:
        return False
    if pronunciation_assessments is not None:
        if isinstance(pronunciation_assessments, Mapping):
            return bool(required_parts) and all(
                part_key in pronunciation_assessments
                and is_valid_pronunciation_assessment_payload(pronunciation_assessments[part_key])
                for part_key in required_parts
            )
        seq = list(pronunciation_assessments)
        return len(seq) >= len(required_parts) and all(is_valid_pronunciation_assessment_payload(item) for item in seq)
    if pronunciation_assessment is not None:
        return is_valid_pronunciation_assessment_payload(pronunciation_assessment)

    part_pa_map = {
        p_item.part: p_item.pronunciation_assessment
        for p_item in parts
        if getattr(p_item, "pronunciation_assessment", None) is not None
    }
    if part_pa_map:
        return bool(required_parts) and all(
            part_key in part_pa_map and is_valid_pronunciation_assessment_payload(part_pa_map[part_key])
            for part_key in required_parts
        )
    return False


def evaluate_speaking_v2_assessment(
    *,
    task: Literal["part1", "part2", "part3", "speaking_full"],
    mode: Literal["daily", "advanced", "mock"],
    parts: Sequence[SpeakingPartInput | SpeakingV2PartInput],
    candidate_criteria: dict[str, Decimal | float | int | str | None],
    candidate_audio_evidence: Sequence[CandidateAudioEvidence],
    part_artifact_durations_ms: Mapping[tuple[str, str], int] | None = None,
    pronunciation_assessment: PronunciationAssessmentPayload | None = None,
    pronunciation_assessments: (
        Sequence[PronunciationAssessmentPayload | None]
        | Mapping[str, PronunciationAssessmentPayload | None]
        | None
    ) = None,
    pa_skipped_reason: str | None = None,
    speaking_calibration_validated: bool = False,
    acoustic_p_rubric_verified: bool = False,
    assessment_scope: Literal["single_question", "single_part", "full_speaking"] | None = None,
) -> SpeakingAssessmentEvaluation:
    """`sw-api-v2` Speaking evaluator supporting `part1`, `part2`, `part3`, and `speaking_full` (`C13-BE-07`, `C22-22B`)."""
    if task not in {"part1", "part2", "part3", "speaking_full"}:
        raise ValueError(f"Unsupported Speaking v2 task: {task!r}")

    effective_scope: Literal["single_question", "single_part", "full_speaking"] = (
        assessment_scope
        if assessment_scope is not None
        else ("full_speaking" if task == "speaking_full" else "single_part")
    )
    if effective_scope == "single_question" and task not in {"part1", "part3"}:
        raise ValueError(
            f"assessment_scope='single_question' is only permitted for part1 and part3 (got task={task!r})."
        )

    raw_segments: list[RawTranscriptSegment] = []
    unaligned_texts: list[str] = []
    present_parts: set[str] = set()
    for p_inp in parts:
        has_spoken_text = False
        for seg in p_inp.segments:
            if _is_non_empty_clean_str(seg.text):
                has_spoken_text = True
            raw_segments.append(
                RawTranscriptSegment(
                    part=p_inp.part,
                    verbatim_text=seg.text,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )
        part_raw = getattr(p_inp, "raw_text", None)
        if not p_inp.segments and _is_non_empty_clean_str(part_raw):
            has_spoken_text = True
            unaligned_texts.append(str(part_raw).strip())
        if has_spoken_text:
            present_parts.add(p_inp.part)
    transcript_pair = build_transcript_pair(raw_segments, fallback_unaligned_texts=unaligned_texts)

    is_single_question = effective_scope == "single_question"
    is_single_part = (not is_single_question) and (task in {"part1", "part2", "part3"})
    limitations: list[LimitationNotice] = [MANDATORY_SINGLE_TASK_LIMITATION]
    if is_single_question:
        limitations.append(SINGLE_QUESTION_SPEAKING_PRACTICE_LIMITATION)
    elif is_single_part:
        limitations.append(SINGLE_PART_SPEAKING_PRACTICE_LIMITATION)

    if mode == "mock" and not speaking_calibration_validated:
        return SpeakingAssessmentEvaluation(
            defer_job=True,
            quality=None,
            overall_estimate=None,
            criteria_bands={"FC": None, "LR": None, "GRA": None, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=(),
            limitations=tuple(limitations),
            reason_code="mock_speaking_unvalidated",
            is_four_skill_ielts_overall=False,
        )

    if is_single_question or is_single_part or not speaking_calibration_validated:
        limitations.append(PROVISIONAL_UNCALIBRATED_LIMITATION)

    fc = normalize_band_or_none(candidate_criteria.get("FC"))
    lr = normalize_band_or_none(candidate_criteria.get("LR"))
    gra = normalize_band_or_none(candidate_criteria.get("GRA"))
    candidate_p = normalize_band_or_none(candidate_criteria.get("P"))

    if part_artifact_durations_ms is not None:
        effective_durations = dict(part_artifact_durations_ms)
    else:
        effective_durations = {}
        for p_inp in parts:
            art_id = getattr(p_inp, "audio_artifact_id", None)
            dur_ms = getattr(p_inp, "audio_duration_ms", None)
            if isinstance(art_id, str) and art_id.strip() and _is_pos_int(dur_ms):
                effective_durations[(art_id.strip(), p_inp.part)] = int(dur_ms)  # type: ignore[arg-type]

    if not effective_durations or any(not _is_pos_int(dur) for dur in effective_durations.values()):
        limitations.append(PRONUNCIATION_REQUIRES_AUDIO_LIMITATION)
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=(),
            limitations=tuple(limitations),
            reason_code="missing_audio_no_pronunciation_or_overall",
            is_four_skill_ielts_overall=False,
        )

    required_parts = REQUIRED_FULL_SPEAKING_PARTS if task == "speaking_full" else frozenset({task})
    pa_valid = _has_complete_valid_v2_pa(
        required_parts=required_parts,
        parts=parts,
        pronunciation_assessment=pronunciation_assessment,
        pronunciation_assessments=pronunciation_assessments,
        pa_skipped_reason=pa_skipped_reason,
    )

    if not pa_valid:
        non_p_candidates = [item for item in candidate_audio_evidence if item.criterion != "P"]
        non_p_ver = verify_v2_speaking_evidence_batch(
            non_p_candidates,
            part_artifact_durations_ms=effective_durations,
        )
        if not non_p_ver.ok:
            return SpeakingAssessmentEvaluation(
                defer_job=False,
                quality="needs_human_review",
                overall_estimate=None,
                criteria_bands={"FC": None, "LR": None, "GRA": None, "P": None},
                transcript_pair=transcript_pair,
                present_parts=frozenset(present_parts),
                verified_audio_evidence=(),
                limitations=tuple(limitations),
                reason_code="audio_evidence_verification_failed",
                is_four_skill_ielts_overall=False,
            )
        limitations.append(PRONUNCIATION_REQUIRES_AUDIO_LIMITATION)
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=tuple(non_p_ver.verified),
            limitations=tuple(limitations),
            reason_code="pronunciation_requires_audio_assessment",
            is_four_skill_ielts_overall=False,
        )

    all_ver = verify_v2_speaking_evidence_batch(
        list(candidate_audio_evidence),
        part_artifact_durations_ms=effective_durations,
    )
    if not all_ver.ok:
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="needs_human_review",
            overall_estimate=None,
            criteria_bands={"FC": None, "LR": None, "GRA": None, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=(),
            limitations=tuple(limitations),
            reason_code="audio_evidence_verification_failed",
            is_four_skill_ielts_overall=False,
        )

    verified_ev = tuple(all_ver.verified)
    has_valid_p_evidence = any(
        ev.criterion == "P" and ev.evidence_source == "azure_pa_unscripted"
        for ev in verified_ev
    )
    if not verified_ev or not has_valid_p_evidence:
        limitations.append(PRONUNCIATION_REQUIRES_AUDIO_LIMITATION)
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=tuple(ev for ev in verified_ev if ev.criterion != "P"),
            limitations=tuple(limitations),
            reason_code="pronunciation_requires_audio_assessment",
            is_four_skill_ielts_overall=False,
        )

    # C20-SPEECH-01: Never persist a non-null P band or dependent overall unless a validated
    # acoustic rubric actually consumed per-part acoustic observations; keep separate PA evidence intact.
    if not acoustic_p_rubric_verified:
        limitations.append(PRONUNCIATION_ACOUSTIC_RUBRIC_UNAVAILABLE_LIMITATION)
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": None},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=verified_ev,
            limitations=tuple(limitations),
            reason_code="pronunciation_acoustic_rubric_unavailable",
            is_four_skill_ielts_overall=False,
        )

    if task == "speaking_full":
        missing_parts = not REQUIRED_FULL_SPEAKING_PARTS.issubset(present_parts)
    else:
        missing_parts = (task not in present_parts) or any(p != task for p in present_parts)

    if missing_parts:
        limitations.append(
            LimitationNotice(
                code="missing_required_speaking_parts",
                message="Speaking assessment incomplete (missing_required_speaking_parts); overall_estimate is null.",
                message_vi="Đánh giá Speaking thiếu phần nói bắt buộc (missing_required_speaking_parts); overall_estimate là null.",
            )
        )
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands={"FC": fc, "LR": lr, "GRA": gra, "P": candidate_p},
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=verified_ev,
            limitations=tuple(limitations),
            reason_code="missing_required_speaking_parts",
            is_four_skill_ielts_overall=False,
        )

    bands = {"FC": fc, "LR": lr, "GRA": gra, "P": candidate_p}
    # C22-22B: Single-question Speaking practice NEVER emits an overall band or calibrated quality,
    # even when acoustic PA rubric is verified and all criteria are present.
    if is_single_question:
        missing_any_crit = any(val is None for val in bands.values())
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete" if missing_any_crit else "provisional",
            overall_estimate=None,
            criteria_bands=bands,
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=verified_ev,
            limitations=tuple(limitations),
            reason_code="single_question_speaking_practice_only",
            is_four_skill_ielts_overall=False,
        )

    overall = compute_task_overall_band("speaking_full", bands)
    if overall is None:
        limitations.append(
            LimitationNotice(
                code="incomplete_speaking_criteria",
                message="Speaking assessment incomplete (incomplete_speaking_criteria); overall_estimate is null.",
                message_vi="Đánh giá Speaking thiếu điểm tiêu chí (incomplete_speaking_criteria); overall_estimate là null.",
            )
        )
        return SpeakingAssessmentEvaluation(
            defer_job=False,
            quality="incomplete",
            overall_estimate=None,
            criteria_bands=bands,
            transcript_pair=transcript_pair,
            present_parts=frozenset(present_parts),
            verified_audio_evidence=verified_ev,
            limitations=tuple(limitations),
            reason_code="incomplete_speaking_criteria",
            is_four_skill_ielts_overall=False,
        )

    quality_out: Literal["provisional", "calibrated"] = (
        "calibrated" if (task == "speaking_full" and speaking_calibration_validated) else "provisional"
    )
    return SpeakingAssessmentEvaluation(
        defer_job=False,
        quality=quality_out,
        overall_estimate=overall,
        criteria_bands=bands,
        transcript_pair=transcript_pair,
        present_parts=frozenset(present_parts),
        verified_audio_evidence=verified_ev,
        limitations=tuple(limitations),
        reason_code=None,
        is_four_skill_ielts_overall=False,
    )
