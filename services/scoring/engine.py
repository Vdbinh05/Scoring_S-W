"""End-to-end blind Writing Task 2 scoring & deterministic verification pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from services.providers.base import ExaminerPort, RawExaminerEvaluation
from services.scoring.adjudicator import adjudicate_blind_evaluations
from services.scoring.invariants import (
    MANDATORY_SINGLE_TASK_LIMITATION,
    PROVISIONAL_UNCALIBRATED_LIMITATION,
    LimitationNotice,
    ScoringInvariantError,
    enforce_assessment_cross_field_invariants,
    normalize_band_or_none,
)
from services.scoring.prompts import BlindScoringInput
from services.scoring.retrieval import SafeBM25Retriever
from services.scoring.rubric import (
    PROTOCOL_VERSION,
    RUBRIC_VERSION,
    TASK2_CRITERIA_ORDER,
)
from services.verifier.text_verifier import (
    CandidateTextEvidence,
    VerifiedTextEvidence,
    verify_text_evidence_batch,
)


@dataclass(slots=True, frozen=True)
class ValidatedCriterionResult:
    code: str
    band: Decimal | None
    rationale: str
    rationale_vi: str | None


@dataclass(slots=True, frozen=True)
class MaterializedAssessmentResult:
    quality: str
    overall_estimate: Decimal | None
    criteria: list[ValidatedCriterionResult]
    evidence: list[VerifiedTextEvidence]
    limitations: list[LimitationNotice]
    version_rubric: str
    version_protocol: str
    version_model: str | None
    version_calibration: str | None


def _human_review_fallback(
    *,
    reason_code: str,
    message_en: str,
    message_vi: str,
    locale: str,
    model_id: str | None,
    calibration_version: str | None,
    extra_limitations: tuple[LimitationNotice, ...] = (),
) -> MaterializedAssessmentResult:
    criteria = [
        ValidatedCriterionResult(
            code=code,
            band=None,
            rationale=f"Withheld pending human review ({reason_code}); unassessed band is null, never 0.",
            rationale_vi=(
                f"Tạm giữ chờ người chấm kiểm tra ({reason_code}); band chưa chấm được giữ là null, không bao giờ gán 0."
                if locale == "vi"
                else None
            ),
        )
        for code in TASK2_CRITERIA_ORDER
    ]
    lims = [
        MANDATORY_SINGLE_TASK_LIMITATION,
        LimitationNotice(
            code=reason_code,
            message=message_en,
            message_vi=message_vi if locale == "vi" else message_vi,
        ),
        *extra_limitations,
    ]
    return MaterializedAssessmentResult(
        quality="needs_human_review",
        overall_estimate=None,
        criteria=criteria,
        evidence=[],
        limitations=lims,
        version_rubric=RUBRIC_VERSION,
        version_protocol=PROTOCOL_VERSION,
        version_model=model_id,
        version_calibration=calibration_version,
    )


def _ensure_bilingual_comment(comment: str | None, criterion: str, locale: str) -> str | None:
    if locale != "vi":
        return comment
    if not comment:
        return f"Trích dẫn nguyên văn làm bằng chứng cho tiêu chí {criterion}."
    # If comment contains ASCII only (English-only LLM comment), append concise Vietnamese anchor label
    if all(ord(ch) < 128 for ch in comment):
        return f"[Tiêu chí {criterion}] {comment}"
    return comment


async def execute_blind_task2_scoring(
    *,
    prompt: str,
    answer: str,
    mode: str,
    locale: str,
    consent_cloud_text: bool,
    primary_examiner: ExaminerPort,
    secondary_examiner: ExaminerPort | None = None,
    tie_breaker_examiner: ExaminerPort | None = None,
    retriever: SafeBM25Retriever | None = None,
    calibration_version: str | None = None,
    max_repairs: int = 1,
) -> MaterializedAssessmentResult:
    """Run blind scoring, optional dual-examiner adjudication, deterministic 0-based Unicode code-point verification,
    bounded single-pass repair (`max_repairs <= 1`), and strict cross-field invariant enforcement.
    """
    hits = tuple(retriever.retrieve(prompt, top_k=2)) if retriever is not None else ()
    blind_input = BlindScoringInput(
        task="task2",
        mode=mode,
        prompt=prompt,
        answer=answer,
        locale=locale,
        reference_hits=hits,
    )

    try:
        raw_a = await primary_examiner.evaluate(
            blind_input, consent_cloud_text=consent_cloud_text, examiner_role="examiner_a"
        )
    except ValueError:
        raw_a = None

    # Bounded structural repair if initial JSON parse failed
    if raw_a is None and max_repairs >= 1:
        try:
            raw_a = await primary_examiner.evaluate(
                blind_input,
                consent_cloud_text=consent_cloud_text,
                examiner_role="examiner_a",
                repair_feedback="Previous output was not valid structured rubric JSON.",
            )
        except ValueError:
            raw_a = None

    if raw_a is None:
        return _human_review_fallback(
            reason_code="malformed_examiner_output",
            message_en="Examiner output failed schema parsing after bounded repair; routed to needs_human_review.",
            message_vi="Kết quả chấm tự động lỗi định dạng sau bước sửa giới hạn; chuyển sang chờ người kiểm tra.",
            locale=locale,
            model_id=None,
            calibration_version=calibration_version,
        )

    selected_eval: RawExaminerEvaluation = raw_a

    # Optional dual-examiner blind adjudication
    if secondary_examiner is not None:
        try:
            raw_b = await secondary_examiner.evaluate(
                blind_input, consent_cloud_text=consent_cloud_text, examiner_role="examiner_b"
            )
            tie_fn = (
                (
                    lambda: tie_breaker_examiner.evaluate(
                        blind_input, consent_cloud_text=consent_cloud_text, examiner_role="examiner_c"
                    )
                )
                if tie_breaker_examiner is not None
                else None
            )
            adj = await adjudicate_blind_evaluations(raw_a, raw_b, tie_breaker=tie_fn)
        except (ValueError, ScoringInvariantError):
            adj = None

        if adj is None or adj.needs_human_review or adj.selected is None:
            return _human_review_fallback(
                reason_code=(adj.reason_code if adj and adj.reason_code else "examiner_disagreement_needs_human_review"),
                message_en="Blind examiners disagreed by >= 0.5 band without tie-breaker consensus; routed to needs_human_review rather than mechanically averaging.",
                message_vi="Hai giám khảo độc lập lệch nhau >= 0.5 band và không đạt đồng thuận; chuyển sang needs_human_review thay vì cộng trung bình cơ học.",
                locale=locale,
                model_id=raw_a.model_id,
                calibration_version=calibration_version,
                extra_limitations=raw_a.extra_limitations,
            )
        selected_eval = adj.selected

    # Deterministic 0-based Unicode code-point quote/offset verification (+ at most 1 bounded repair)
    def _to_candidates(ev: RawExaminerEvaluation) -> list[CandidateTextEvidence]:
        return [
            CandidateTextEvidence(
                id=item.id,
                criterion=item.criterion,
                quote=item.quote,
                start=item.start,
                end=item.end,
                comment=item.comment,
            )
            for item in ev.evidence
        ]

    ver_res = verify_text_evidence_batch(answer, _to_candidates(selected_eval))
    if (not ver_res.ok or len(ver_res.verified) == 0) and max_repairs >= 1:
        issue_summary = "; ".join(f"{i.evidence_id}: {i.reason} ({i.detail})" for i in ver_res.issues) or "empty_evidence"
        try:
            repaired_eval = await primary_examiner.evaluate(
                blind_input,
                consent_cloud_text=consent_cloud_text,
                examiner_role="examiner_a_repair",
                repair_feedback=issue_summary,
            )
            ver_res_2 = verify_text_evidence_batch(answer, _to_candidates(repaired_eval))
            if ver_res_2.ok and len(ver_res_2.verified) > 0:
                selected_eval = repaired_eval
                ver_res = ver_res_2
        except ValueError:
            pass

    if not ver_res.ok or len(ver_res.verified) == 0:
        return _human_review_fallback(
            reason_code="evidence_verification_failed",
            message_en="Automated evidence quotes failed deterministic 0-based Unicode code-point verification against raw essay after bounded repair.",
            message_vi="Trích dẫn bằng chứng tự động không khớp với bài viết gốc sau bước sửa giới hạn; chuyển sang needs_human_review.",
            locale=locale,
            model_id=selected_eval.model_id,
            calibration_version=calibration_version,
            extra_limitations=selected_eval.extra_limitations,
        )

    # Validate criteria codes, band domain ([1.0..9.0] step 0.5), and cross-field invariants
    try:
        by_code = {c.code: c for c in selected_eval.criteria}
        if set(by_code.keys()) != set(TASK2_CRITERIA_ORDER):
            raise ScoringInvariantError("Missing or unexpected Task 2 criteria.")
        criteria_bands: dict[str, Decimal | None] = {}
        validated_criteria: list[ValidatedCriterionResult] = []
        for code in TASK2_CRITERIA_ORDER:
            raw_c = by_code[code]
            b = normalize_band_or_none(raw_c.band)
            if b is None or not raw_c.rationale.strip():
                raise ScoringInvariantError(f"Criterion {code} missing band or rationale.")
            criteria_bands[code] = b
            r_vi = raw_c.rationale_vi
            if locale == "vi" and not r_vi:
                r_vi = f"[{code}] {raw_c.rationale.strip()}"
            validated_criteria.append(
                ValidatedCriterionResult(
                    code=code,
                    band=b,
                    rationale=raw_c.rationale.strip(),
                    rationale_vi=r_vi,
                )
            )

        quality = "calibrated" if calibration_version else "provisional"
        overall = enforce_assessment_cross_field_invariants(
            task="task2",
            quality=quality,
            criteria_bands=criteria_bands,
            calibration_version=calibration_version,
        )
    except ScoringInvariantError:
        return _human_review_fallback(
            reason_code="rubric_invariant_violation",
            message_en="Examiner output violated half-band or rubric completeness invariants; routed to needs_human_review.",
            message_vi="Kết quả chấm vi phạm ràng buộc thang điểm 0.5 hoặc thiếu tiêu chí; chuyển sang needs_human_review.",
            locale=locale,
            model_id=selected_eval.model_id,
            calibration_version=calibration_version,
            extra_limitations=selected_eval.extra_limitations,
        )

    final_evidence = [
        VerifiedTextEvidence(
            id=ev.id,
            criterion=ev.criterion,
            quote=ev.quote,
            start=ev.start,
            end=ev.end,
            comment=_ensure_bilingual_comment(ev.comment, ev.criterion, locale),
            relocalized=ev.relocalized,
        )
        for ev in ver_res.verified
    ]

    limitations: list[LimitationNotice] = [MANDATORY_SINGLE_TASK_LIMITATION]
    if quality == "provisional":
        limitations.append(PROVISIONAL_UNCALIBRATED_LIMITATION)
    for extra in selected_eval.extra_limitations:
        if all(existing.code != extra.code for existing in limitations):
            limitations.append(extra)

    return MaterializedAssessmentResult(
        quality=quality,
        overall_estimate=overall,
        criteria=validated_criteria,
        evidence=final_evidence,
        limitations=limitations,
        version_rubric=RUBRIC_VERSION,
        version_protocol=PROTOCOL_VERSION,
        version_model=selected_eval.model_id,
        version_calibration=calibration_version,
    )
