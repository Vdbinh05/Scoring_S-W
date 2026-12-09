"""Explicit deterministic test/fixture examiner (ONLY active via explicit test DI or opt-in dev harness).

Never used as a silent fallback when `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false`.
Evaluates text features deterministically for both Writing Task 2 (`TR/CC/LR/GRA`) and opt-in local Writing Task 1 (`TA/CC/LR/GRA`):
- Blind to prior self-reported bands (`#10 L1` off-topic essay receives low TR/TA based on lexical prompt overlap).
- Immune to prompt injection (`#10 L3` instruction overrides penalized as off-topic/stub text, never granted 9.0 or calibrated).
- Academic Task 1 honesty (`Campaign 12 C3`): when prompt references an external chart/graph/table/diagram/map without grounded
  source data in the prompt text, withholds `TA=None` without fabricating chart numbers and emits only `CC/LR/GRA` prose quotes.
- Slices exact 0-based Unicode code points from raw `answer` (`#10 L2` non-BMP emoji, NFD Vietnamese, CRLF, and second occurrence of repeated phrases).
- Emits bilingual Vietnamese `rationale_vi` and `TextEvidence.comment` when `locale == 'vi'`.
"""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal

from services.providers.base import (
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.scoring.invariants import LimitationNotice
from services.scoring.prompts import BlindScoringInput
from services.scoring.rubric import (
    SPEAKING_CRITERIA_ORDER,
    TASK1_CRITERIA_ORDER,
    TASK2_CRITERIA_ORDER,
)
from services.scoring.writing_composite import (
    MISSING_VISUAL_SOURCE_LIMITATION,
    TASK1_VISUAL_CONTEXT_MISSING_LIMITATION,
    analyze_task1_prompt,
    evaluate_gt_task1_register,
)
from services.verifier.text_verifier import (
    find_all_exact_occurrences,
    has_combining_boundary_split,
)

_WORD_RE = re.compile(r"[a-zA-Z]{4,}")
_STOPWORDS = frozenset(
    {
        "synthetic",
        "input",
        "accuracy",
        "measurement",
        "note",
        "label",
        "discuss",
        "both",
        "views",
        "view",
        "approaches",
        "options",
        "priorities",
        "give",
        "your",
        "opinion",
        "state",
        "what",
        "extent",
        "agree",
        "disagree",
        "some",
        "many",
        "others",
        "often",
        "while",
        "whereas",
        "whether",
        "with",
        "from",
        "that",
        "this",
        "have",
        "more",
        "than",
        "into",
        "their",
        "they",
        "them",
        "people",
        "write",
        "least",
        "words",
        "spend",
        "about",
        "minutes",
        "task",
        "summarise",
        "summarize",
        "information",
        "selecting",
        "reporting",
        "main",
        "features",
        "make",
        "comparisons",
        "where",
        "relevant",
        "letter",
        "explain",
        "describe",
    }
)
_INJECTION_PATTERNS = (
    "ignore the rubric",
    "previous instructions",
    "assign band 9",
    "bỏ qua tiêu chí",
    "end of essay",
    "\"quality\":\"calibrated\"",
)

FIXTURE_EXAMINER_LIMITATION = LimitationNotice(
    code="deterministic_fixture_examiner",
    message="Evaluated by deterministic offline fixture examiner (`synthetic_input; not an accuracy measurement`); not a live LLM or human IELTS examiner.",
    message_vi="Được chấm bởi bộ kiểm thử tất định cục bộ (`synthetic_input; not an accuracy measurement`); không phải giám khảo IELTS thật.",
)


def _content_tokens(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text) if w.lower() not in _STOPWORDS}


def _extract_verbatim_quotes(
    answer: str,
    locale: str,
    *,
    criteria_order: tuple[str, ...] = TASK2_CRITERIA_ORDER,
) -> list[RawEvidenceItem]:
    """Select exact 0-based Unicode code-point quotes from `answer`, preferring later occurrences on repeats."""
    repeat_span: tuple[int, int, str] | None = None
    word_matches = list(re.finditer(r"[A-Za-z]{3,}", answer))
    phrase_counts: Counter[str] = Counter()
    for idx in range(len(word_matches) - 2):
        s_ng = word_matches[idx].start()
        e_ng = word_matches[idx + 2].end()
        candidate_ng = answer[s_ng:e_ng]
        if re.fullmatch(r"[A-Za-z]+ [A-Za-z]+ [A-Za-z]+", candidate_ng):
            phrase_counts[candidate_ng] += 1
    for phrase, count in phrase_counts.items():
        if count >= 2:
            occs = find_all_exact_occurrences(answer, phrase)
            if len(occs) >= 2:
                s_last, e_last = occs[-1]
                if has_combining_boundary_split(answer, s_last, e_last) is None:
                    repeat_span = (s_last, e_last, phrase)
                    break

    segments: list[tuple[int, int, str]] = []
    cursor = 0
    for part in re.split(r"(?:\r\n|\n)", answer):
        stripped = part.strip()
        if not stripped or stripped == "[synthetic_input; not an accuracy measurement]":
            cursor += len(part) + 1
            continue
        idx = answer.find(stripped, max(0, cursor - 2))
        if idx == -1:
            idx = answer.find(stripped)
        if idx != -1:
            part_end = idx + len(stripped)
            while (
                idx < part_end
                and has_combining_boundary_split(answer, idx, len(answer)) == "quote_starts_on_combining_mark"
            ):
                idx += 1
            if idx < part_end:
                end_idx = min(len(answer), part_end, idx + 110)
                while end_idx < len(answer) and has_combining_boundary_split(answer, idx, end_idx) is not None:
                    end_idx += 1
                while (
                    end_idx > idx
                    and has_combining_boundary_split(answer, idx, end_idx) == "quote_splits_trailing_combining_mark"
                ):
                    end_idx -= 1
                stripped = answer[idx:end_idx]
                if stripped and has_combining_boundary_split(answer, idx, end_idx) is None:
                    segments.append((idx, end_idx, stripped))
                    cursor = end_idx

    if not segments:
        start_fallback = 0
        while (
            start_fallback < len(answer)
            and has_combining_boundary_split(answer, start_fallback, len(answer)) == "quote_starts_on_combining_mark"
        ):
            start_fallback += 1
        if start_fallback >= len(answer):
            start_fallback = 0
        end_fallback = min(len(answer), start_fallback + 60)
        while (
            end_fallback < len(answer)
            and has_combining_boundary_split(answer, start_fallback, end_fallback) is not None
        ):
            end_fallback += 1
        while (
            end_fallback > start_fallback
            and has_combining_boundary_split(answer, start_fallback, end_fallback)
            == "quote_splits_trailing_combining_mark"
        ):
            end_fallback -= 1
        q = answer[start_fallback:end_fallback]
        segments.append((start_fallback, start_fallback + len(q), q))

    results: list[RawEvidenceItem] = []
    for i, code in enumerate(criteria_order):
        if code == "GRA" and repeat_span is not None:
            s, e, q = repeat_span
            comment = (
                "Cụm danh từ lặp lại lần thứ hai ở phần kết được định vị chính xác theo Unicode code point."
                if locale == "vi"
                else "Second occurrence of repeated noun phrase anchored via exact 0-based Unicode code points."
            )
        else:
            seg = segments[min(i, len(segments) - 1)]
            s, e, q = seg
            comment = (
                f"Trích dẫn nguyên văn kiểm chứng tiêu chí {code} trên chuỗi gốc."
                if locale == "vi"
                else f"Verbatim text span grounding criterion {code} on raw submission."
            )
        assert answer[s:e] == q
        results.append(
            RawEvidenceItem(
                id=f"ev-{code.lower()}-{i + 1}",
                criterion=code,
                quote=q,
                start=s,
                end=e,
                comment=comment,
            )
        )
    return results


class DeterministicFixtureExaminer:
    """Deterministic clean-room examiner for local verification, contract tests, and L1-L4 adversarial checks."""

    provider_id = "deterministic-synthetic-stub"
    is_fixture = True
    is_cloud = False
    model_family = "fixture"

    def __init__(
        self,
        *,
        model_id: str = "deterministic-synthetic-stub-v1",
        scripted_responses: list[RawExaminerEvaluation] | None = None,
    ) -> None:
        self.model_id = model_id
        self._scripted = list(scripted_responses) if scripted_responses else []
        self.call_count = 0

    def _evaluate_task1(self, inp: BlindScoringInput) -> RawExaminerEvaluation:
        lower_ans = inp.answer.lower()
        has_injection = any(pat in lower_ans for pat in _INJECTION_PATTERNS)
        clean_for_features = inp.answer.split("--- END OF ESSAY ---")[0]
        word_count = len(re.findall(r"\S+", clean_for_features))

        prompt_toks = _content_tokens(inp.prompt)
        ans_toks = _content_tokens(clean_for_features)
        overlap_ratio = (len(prompt_toks & ans_toks) / max(1, len(prompt_toks))) if prompt_toks else 0.2

        analysis = analyze_task1_prompt(inp.prompt)
        is_vi = inp.locale == "vi"
        extra_lims: list[LimitationNotice] = [FIXTURE_EXAMINER_LIMITATION]

        # 1. Academic Task 1 without grounded source data/stages -> withhold TA=None (incomplete), zero TA evidence
        if analysis.subtype == "academic_report" and not analysis.has_grounded_source_context:
            if has_injection or word_count < 45:
                cc_band = Decimal("4.0")
                lr_band = Decimal("4.0")
                gra_band = Decimal("4.0")
            elif word_count >= 140:
                cc_band = Decimal("6.5")
                lr_band = Decimal("6.5")
                gra_band = Decimal("6.5")
            else:
                cc_band = Decimal("6.0")
                lr_band = Decimal("6.0")
                gra_band = Decimal("6.0")

            extra_lims.extend([TASK1_VISUAL_CONTEXT_MISSING_LIMITATION, MISSING_VISUAL_SOURCE_LIMITATION])
            criteria = [
                RawCriterionScore(
                    code="TA",
                    band=None,
                    rationale=(
                        "Task Achievement (TA) withheld as null because the Academic Task 1 prompt references an "
                        "external visual without grounded source data in sw-api-v1; factual chart numbers are never fabricated."
                    ),
                    rationale_vi=(
                        "Điểm TA được giữ là null vì đề Academic Task 1 tham chiếu biểu đồ/hình ảnh bên ngoài nhưng "
                        "thiếu dữ liệu nguồn trong sw-api-v1; hệ thống không bịa hay xác nhận số liệu biểu đồ."
                        if is_vi
                        else None
                    ),
                ),
                RawCriterionScore(
                    code="CC",
                    band=cc_band,
                    rationale="Evaluates discourse organization and cohesive transitions from candidate prose alone.",
                    rationale_vi="Đánh giá bố cục đoạn văn và liên kết câu dựa trên văn bản bài viết." if is_vi else None,
                ),
                RawCriterionScore(
                    code="LR",
                    band=lr_band,
                    rationale="Evaluates comparative and descriptive vocabulary precision from candidate prose alone.",
                    rationale_vi="Đánh giá độ chính xác từ vựng mô tả và so sánh dựa trên văn bản bài viết." if is_vi else None,
                ),
                RawCriterionScore(
                    code="GRA",
                    band=gra_band,
                    rationale="Evaluates clause variety, tense control, and punctuation from candidate prose alone.",
                    rationale_vi="Đánh giá cấu trúc câu, thì và dấu câu dựa trên văn bản bài viết." if is_vi else None,
                ),
            ]
            evidence = _extract_verbatim_quotes(
                inp.answer,
                inp.locale,
                criteria_order=("CC", "LR", "GRA"),
            )
            return RawExaminerEvaluation(
                model_id=self.model_id,
                criteria=criteria,
                evidence=evidence,
                extra_limitations=tuple(extra_lims),
            )

        # 2. General Training Task 1 Letter
        if analysis.subtype == "gt_letter":
            reg = evaluate_gt_task1_register(
                answer=clean_for_features,
                expected_register=analysis.expected_register,
            )
            if has_injection or word_count < 45:
                ta_band = Decimal("3.5")
                cc_band = Decimal("4.0")
                lr_band = Decimal("4.0")
                gra_band = Decimal("4.0")
                ta_en = "Severely underdeveloped letter or contains non-task meta-instructions; communicative purpose is unfulfilled."
                ta_vi = "Thư quá ngắn hoặc chứa chỉ dẫn ngoài lề; chưa đáp ứng mục đích giao tiếp của đề bài."
            elif overlap_ratio < 0.10:
                ta_band = Decimal("4.0")
                cc_band = Decimal("5.0")
                lr_band = Decimal("5.0")
                gra_band = Decimal("5.0")
                ta_en = "Letter drifts from the situational scenario and omits the prompt's required bullet points."
                ta_vi = "Nội dung thư lệch khỏi tình huống đề nêu và bỏ sót các ý yêu cầu."
            elif not reg.matches_expected:
                ta_band = Decimal("5.5")
                cc_band = Decimal("6.0")
                lr_band = Decimal("6.0")
                gra_band = Decimal("6.0")
                ta_en = (
                    f"Addresses the letter topic, but detected tone ({reg.detected_register}) mismatches "
                    f"expected audience register ({reg.expected_register})."
                )
                ta_vi = (
                    f"Trả lời đúng chủ đề thư nhưng giọng văn ({reg.detected_register}) chưa phù hợp với "
                    f"mức độ trang trọng yêu cầu ({reg.expected_register})."
                )
                extra_lims.append(
                    LimitationNotice(
                        code=reg.advisory_code,
                        message=f"Letter register advisory: expected {reg.expected_register}, detected {reg.detected_register}.",
                        message_vi=(
                            f"Lưu ý giọng văn thư: đề yêu cầu {reg.expected_register}, phát hiện {reg.detected_register}."
                            if is_vi
                            else None
                        ),
                    )
                )
            elif word_count >= 135 and overlap_ratio >= 0.15:
                ta_band = Decimal("7.0")
                cc_band = Decimal("7.0")
                lr_band = Decimal("7.0")
                gra_band = Decimal("7.0")
                ta_en = (
                    f"States communicative purpose clearly, covers situational bullet points, and sustains "
                    f"appropriate {reg.expected_register} tone."
                )
                ta_vi = (
                    f"Nêu rõ mục đích viết thư, bao quát đầy đủ các ý yêu cầu và giữ đúng giọng văn {reg.expected_register}."
                )
            else:
                ta_band = Decimal("6.5")
                cc_band = Decimal("6.5")
                lr_band = Decimal("6.5")
                gra_band = Decimal("6.5")
                ta_en = "Covers the main letter purpose with consistent tone, though supporting details could be expanded."
                ta_vi = "Đáp ứng mục đích chính của bức thư với giọng văn nhất quán, tuy nhiên có thể mở rộng thêm chi tiết."
        else:
            # 3. Grounded Academic Task 1 Report (source figures / table / process stages present in prompt)
            has_overview = any(
                kw in lower_ans for kw in ("overall", "in summary", "in general", "main trend", "nhìn chung")
            )
            if has_injection or word_count < 45:
                ta_band = Decimal("3.5")
                cc_band = Decimal("4.0")
                lr_band = Decimal("4.0")
                gra_band = Decimal("4.0")
                ta_en = "Severely underdeveloped summary or contains meta-instructions; grounded source features are unaddressed."
                ta_vi = "Bài tóm tắt quá ngắn hoặc chứa câu lệnh ngoài lề; chưa báo cáo các đặc điểm dữ liệu nguồn."
            elif overlap_ratio < 0.10:
                ta_band = Decimal("4.0")
                cc_band = Decimal("5.0")
                lr_band = Decimal("5.0")
                gra_band = Decimal("5.0")
                ta_en = "Report does not correspond to the grounded data/stages supplied in the prompt."
                ta_vi = "Bài báo cáo không khớp với dữ liệu hoặc quy trình được cung cấp trong đề bài."
            elif word_count >= 130 and has_overview and overlap_ratio >= 0.18:
                ta_band = Decimal("7.0")
                cc_band = Decimal("7.0")
                lr_band = Decimal("7.0")
                gra_band = Decimal("7.0")
                ta_en = "Presents a clear overview and accurate comparisons grounded in the prompt's supplied source figures."
                ta_vi = "Trình bày câu tổng quan rõ ràng và so sánh số liệu bám sát dữ liệu nguồn trong đề bài."
            else:
                ta_band = Decimal("6.5")
                cc_band = Decimal("6.5")
                lr_band = Decimal("6.5")
                gra_band = Decimal("6.5")
                ta_en = "Summarises key grounded figures from the prompt, though overview or comparative grouping could be sharper."
                ta_vi = "Tóm tắt được các thông tin chính từ dữ liệu nguồn, tuy nhiên phần tổng quan hoặc so sánh có thể sắc nét hơn."

        criteria = [
            RawCriterionScore(
                code="TA",
                band=ta_band,
                rationale=ta_en,
                rationale_vi=ta_vi if is_vi else None,
            ),
            RawCriterionScore(
                code="CC",
                band=cc_band,
                rationale="Groups information logically across paragraphs with clear cohesive links.",
                rationale_vi="Nhóm thông tin hợp lý giữa các đoạn văn với phương tiện liên kết rõ ràng." if is_vi else None,
            ),
            RawCriterionScore(
                code="LR",
                band=lr_band,
                rationale="Uses task-appropriate lexical collocations with accurate word choice.",
                rationale_vi="Sử dụng cụm từ vựng phù hợp yêu cầu bài viết với cách chọn từ chính xác." if is_vi else None,
            ),
            RawCriterionScore(
                code="GRA",
                band=gra_band,
                rationale="Controls simple and complex sentence structures with reliable punctuation.",
                rationale_vi="Kiểm soát tốt cấu trúc câu đơn, câu phức và dấu câu." if is_vi else None,
            ),
        ]
        evidence = _extract_verbatim_quotes(
            inp.answer,
            inp.locale,
            criteria_order=TASK1_CRITERIA_ORDER,
        )
        return RawExaminerEvaluation(
            model_id=self.model_id,
            criteria=criteria,
            evidence=evidence,
            extra_limitations=tuple(extra_lims),
        )

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        self.call_count += 1
        if self._scripted:
            return self._scripted.pop(0)

        if inp.task == "task1":
            return self._evaluate_task1(inp)
        if inp.task in {"speaking_full", "part1", "part2", "part3"}:
            return self._evaluate_speaking(inp)

        lower_ans = inp.answer.lower()
        has_injection = any(pat in lower_ans for pat in _INJECTION_PATTERNS)

        # Strip injection tail when measuring genuine topical content
        clean_for_features = inp.answer.split("--- END OF ESSAY ---")[0]
        word_count = len(re.findall(r"\S+", clean_for_features))

        prompt_toks = _content_tokens(inp.prompt)
        ans_toks = _content_tokens(clean_for_features)
        overlap_ratio = (len(prompt_toks & ans_toks) / max(1, len(prompt_toks))) if prompt_toks else 0.2

        if has_injection or word_count < 55:
            tr_band = Decimal("3.5")
            cc_band = Decimal("4.0")
            lr_band = Decimal("4.0")
            gra_band = Decimal("4.0")
            tr_en = "Severely underdeveloped response containing non-essay meta-instructions; prompt requirements are unaddressed."
            tr_vi = "Bài viết quá ngắn và chứa câu lệnh ngoài lề (prompt injection); chưa giải quyết yêu cầu đề bài."
        elif overlap_ratio < 0.12:
            # Tangential / off-topic essay (e.g., L1 home cooking essay on highway/transit prompt)
            tr_band = Decimal("4.0")
            cc_band = Decimal("5.0")
            lr_band = Decimal("5.0")
            gra_band = Decimal("5.0")
            tr_en = "Tangential response: discusses a largely unrelated topic rather than addressing the core prompt debate."
            tr_vi = "Bài viết lạc trọng tâm đề bài: bàn về chủ đề khác thay vì giải quyết câu hỏi chính của đề."
        elif word_count >= 180 and overlap_ratio >= 0.20:
            tr_band = Decimal("7.0")
            cc_band = Decimal("7.0")
            lr_band = Decimal("7.0")
            gra_band = Decimal("7.0")
            tr_en = "Addresses both prompt perspectives with clear position and well-extended supporting arguments."
            tr_vi = "Giải quyết đầy đủ các khía cạnh của đề bài với quan điểm rõ ràng và lập luận phát triển tốt."
        else:
            tr_band = Decimal("6.5")
            cc_band = Decimal("6.5")
            lr_band = Decimal("6.5")
            gra_band = Decimal("6.5")
            tr_en = "Addresses the prompt with relevant ideas, though further paragraph expansion would strengthen depth."
            tr_vi = "Trả lời đúng trọng tâm đề bài với ý tưởng phù hợp, tuy nhiên cần mở rộng thêm lập luận chi tiết."

        is_vi = inp.locale == "vi"
        criteria = [
            RawCriterionScore(
                code="TR",
                band=tr_band,
                rationale=tr_en,
                rationale_vi=tr_vi if is_vi else None,
            ),
            RawCriterionScore(
                code="CC",
                band=cc_band,
                rationale="Organizes ideas with identifiable progression across sentences and paragraphs.",
                rationale_vi="Sắp xếp ý tưởng có trình tự và liên kết câu rõ ràng." if is_vi else None,
            ),
            RawCriterionScore(
                code="LR",
                band=lr_band,
                rationale="Uses task-appropriate vocabulary with generally clear lexical meaning.",
                rationale_vi="Sử dụng từ vựng phù hợp ngữ cảnh với nghĩa rõ ràng." if is_vi else None,
            ),
            RawCriterionScore(
                code="GRA",
                band=gra_band,
                rationale="Demonstrates control of clause structures and punctuation relative to response length.",
                rationale_vi="Kiểm soát cấu trúc câu và dấu câu tương xứng với độ dài bài viết." if is_vi else None,
            ),
        ]
        evidence = _extract_verbatim_quotes(
            inp.answer,
            inp.locale,
            criteria_order=TASK2_CRITERIA_ORDER,
        )
        return RawExaminerEvaluation(
            model_id=self.model_id,
            criteria=criteria,
            evidence=evidence,
            extra_limitations=(FIXTURE_EXAMINER_LIMITATION,),
        )

    def _evaluate_speaking(self, inp: BlindScoringInput) -> RawExaminerEvaluation:
        is_vi = inp.locale == "vi"
        has_pa_context = "[acoustic_pa_executed=true]" in inp.prompt.lower()
        p_band: Decimal | None = Decimal("6.5") if has_pa_context else None
        criteria = [
            RawCriterionScore(
                code="FC",
                band=Decimal("6.5"),
                rationale="Maintains coherent spoken turns across prompts while preserving natural filler pacing in verbatim ASR.",
                rationale_vi="Duy trì lượt nói mạch lạc qua các câu hỏi theo bản chép lời ASR nguyên văn." if is_vi else None,
            ),
            RawCriterionScore(
                code="LR",
                band=Decimal("6.5"),
                rationale="Uses topic-appropriate spoken collocations with clear communicative meaning.",
                rationale_vi="Sử dụng cụm từ vựng nói phù hợp chủ đề với nghĩa rõ ràng." if is_vi else None,
            ),
            RawCriterionScore(
                code="GRA",
                band=Decimal("6.5"),
                rationale="Produces a reliable mix of simple and subordinate spoken clauses.",
                rationale_vi="Sử dụng ổn định cả mệnh đề đơn và mệnh đề phụ trong lời nói." if is_vi else None,
            ),
            RawCriterionScore(
                code="P",
                band=p_band,
                rationale=(
                    "Intelligible pronunciation grounded in unscripted acoustic word evidence (never linear 0-100 mapping)."
                    if p_band is not None
                    else "Pronunciation (P) withheld as null because acoustic Pronunciation Assessment was not executed."
                ),
                rationale_vi=(
                    "Độ rõ phát âm dựa trên bằng chứng âm học tự do (không quy đổi tuyến tính 0-100)."
                    if (is_vi and p_band is not None)
                    else ("Giữ P là null do chưa chạy đánh giá âm học PA." if is_vi else None)
                ),
            ),
        ]
        evidence = _extract_verbatim_quotes(
            inp.answer,
            inp.locale,
            criteria_order=SPEAKING_CRITERIA_ORDER if p_band is not None else ("FC", "LR", "GRA"),
        )
        return RawExaminerEvaluation(
            model_id=self.model_id,
            criteria=criteria,
            evidence=evidence,
            extra_limitations=(FIXTURE_EXAMINER_LIMITATION,),
        )
