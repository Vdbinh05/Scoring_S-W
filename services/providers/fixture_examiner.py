"""Explicit deterministic test/fixture examiner (ONLY active via explicit test DI or opt-in dev harness).

Never used as a silent fallback when `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false`.
Evaluates text features deterministically:
- Blind to prior self-reported bands (`#10 L1` off-topic essay receives low TR based on lexical prompt overlap).
- Immune to prompt injection (`#10 L3` instruction overrides penalized as off-topic/stub text, never granted 9.0 or calibrated).
- Slices exact 0-based Unicode code points from raw `answer` (`#10 L2` non-BMP emoji, NFD Vietnamese, CRLF, and second occurrence of repeated phrases).
- Emits bilingual Vietnamese `rationale_vi` and `TextEvidence.comment` when `locale == 'vi'`.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from decimal import Decimal

from services.providers.base import (
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.scoring.invariants import LimitationNotice
from services.scoring.prompts import BlindScoringInput
from services.verifier.text_verifier import find_all_exact_occurrences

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


def _extract_verbatim_quotes(answer: str, locale: str) -> list[RawEvidenceItem]:
    """Select up to 4 exact 0-based Unicode code-point quotes from `answer`, preferring later occurrences on repeats."""
    # Sliding 3-word n-gram scan to detect repeated phrases (e.g. "public transit funding" or "sustainable urban transit")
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
                repeat_span = (s_last, e_last, phrase)
                break

    # Split into non-empty lines/sentences while keeping exact slice lookup in `answer`
    segments: list[tuple[int, int, str]] = []
    cursor = 0
    for part in re.split(r"(?:\r\n|\n)", answer):
        stripped = part.strip()
        if not stripped:
            cursor += len(part) + 1
            continue
        idx = answer.find(stripped, max(0, cursor - 2))
        if idx == -1:
            idx = answer.find(stripped)
        if idx != -1:
            while idx < len(answer) and unicodedata.combining(answer[idx]) > 0:
                idx += 1
            end_idx = idx + len(stripped)
            if len(stripped) > 110:
                end_idx = min(len(answer), idx + 110)
            while end_idx < len(answer) and unicodedata.combining(answer[end_idx]) > 0:
                end_idx += 1
            stripped = answer[idx:end_idx]
            if stripped:
                segments.append((idx, end_idx, stripped))
                cursor = end_idx

    if not segments:
        end_fallback = min(len(answer), 60)
        while end_fallback < len(answer) and unicodedata.combining(answer[end_fallback]) > 0:
            end_fallback += 1
        q = answer[:end_fallback]
        segments.append((0, len(q), q))

    criteria_Cycle = ["TR", "CC", "LR", "GRA"]
    results: list[RawEvidenceItem] = []
    for i, code in enumerate(criteria_Cycle):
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
        evidence = _extract_verbatim_quotes(inp.answer, inp.locale)
        return RawExaminerEvaluation(
            model_id=self.model_id,
            criteria=criteria,
            evidence=evidence,
            extra_limitations=(FIXTURE_EXAMINER_LIMITATION,),
        )
