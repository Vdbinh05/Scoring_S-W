"""Clean-room IELTS Writing Task 2 rubric specification (`sw-rubric-v1`).

Zero verbatim IELTS Band Descriptor prose is stored or transmitted.
Mapped to verified official facts in `docs/lanes/be/sources.md` (`IELTS-01`, `IELTS-02`, `IELTS-04`, `IELTS-06`, read `2026-12-07`).
"""
from __future__ import annotations

from dataclasses import dataclass

RUBRIC_VERSION = "sw-rubric-v1"
PROTOCOL_VERSION = "sw-blind-protocol-v1"
SOURCES_VERIFIED_DATE = "2026-12-07"
RUBRIC_SOURCE_IDS: tuple[str, ...] = ("IELTS-01", "IELTS-02", "IELTS-04", "IELTS-06")

TASK2_CRITERIA_ORDER: tuple[str, ...] = ("TR", "CC", "LR", "GRA")
TASK1_CRITERIA_ORDER: tuple[str, ...] = ("TA", "CC", "LR", "GRA")
SPEAKING_CRITERIA_ORDER: tuple[str, ...] = ("FC", "LR", "GRA", "P")


@dataclass(slots=True, frozen=True)
class CriterionDefinition:
    code: str
    title_en: str
    title_vi: str
    operational_focus: str
    negative_limiters: str


TASK2_CLEAN_ROOM_RUBRIC: tuple[CriterionDefinition, ...] = (
    CriterionDefinition(
        code="TR",
        title_en="Task Response",
        title_vi="Mức độ đáp ứng yêu cầu đề bài",
        operational_focus=(
            "Directness of stance relative to every part of the prompt, depth of supporting reasoning, "
            "and relevance of concrete examples."
        ),
        negative_limiters=(
            "Cap sharply when the essay drifts to an unrelated topic, omits one side of a dual-view prompt, "
            "relies on memorized boilerplate/meta-instructions, or writes an undeveloped stub."
        ),
    ),
    CriterionDefinition(
        code="CC",
        title_en="Coherence and Cohesion",
        title_vi="Tính mạch lạc và liên kết",
        operational_focus=(
            "Logical progression across introduction, body paragraphs, and conclusion; clear central topic per paragraph; "
            "accurate referential pronouns and organic discourse transitions."
        ),
        negative_limiters=(
            "Cap when paragraphs lack clear central ideas, transitions are mechanical or contradictory, "
            "or text collapses into disconnected sentences."
        ),
    ),
    CriterionDefinition(
        code="LR",
        title_en="Lexical Resource",
        title_vi="Vốn từ vựng",
        operational_focus=(
            "Range, contextual precision, and naturalness of topic-specific collocations and word formation."
        ),
        negative_limiters=(
            "Cap when vocabulary is repetitive, mismatched to register, copied wholesale from prompt wording, "
            "or impeded by frequent word-choice/spelling errors."
        ),
    ),
    CriterionDefinition(
        code="GRA",
        title_en="Grammatical Range and Accuracy",
        title_vi="Độ đa dạng và chính xác ngữ pháp",
        operational_focus=(
            "Variety of simple, compound, and subordinate clause structures paired with control of tense, "
            "agreement, articles, and punctuation."
        ),
        negative_limiters=(
            "Cap when clauses are predominantly simple fragments/run-ons or systematic agreement/punctuation errors "
            "obscure meaning."
        ),
    ),
)
