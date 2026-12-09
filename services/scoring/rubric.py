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

TASK1_CLEAN_ROOM_RUBRIC: tuple[CriterionDefinition, ...] = (
    CriterionDefinition(
        code="TA",
        title_en="Task Achievement",
        title_vi="Mức độ hoàn thành yêu cầu bài viết",
        operational_focus=(
            "Coverage of core Task 1 prompt requirements: clear overview and accurate comparison of salient "
            "trends or process stages when grounded source data is provided (Academic), or clear communicative "
            "purpose, complete bullet-point coverage, and consistent audience tone (General Training)."
        ),
        negative_limiters=(
            "Withhold as null (`incomplete`) when Academic visual source data is ungrounded; cap sharply when "
            "an overview or required letter bullet points are omitted, register is inappropriate, or text is a stub."
        ),
    ),
    CriterionDefinition(
        code="CC",
        title_en="Coherence and Cohesion",
        title_vi="Tính mạch lạc và liên kết",
        operational_focus=(
            "Clear paragraphing and information grouping, logical progression from overview or opening purpose "
            "to grouped details, and accurate cohesive/referential links."
        ),
        negative_limiters=(
            "Cap when information is listed mechanically without logical grouping, transitions are faulty, "
            "or paragraphing is absent."
        ),
    ),
    CriterionDefinition(
        code="LR",
        title_en="Lexical Resource",
        title_vi="Vốn từ vựng",
        operational_focus=(
            "Precision and variety of vocabulary suited to comparative data/process description (Academic) or "
            "situational correspondence register (General Training), with accurate collocation and spelling."
        ),
        negative_limiters=(
            "Cap when lexis relies heavily on copied prompt phrasing, mismatches letter formality, or suffers "
            "from frequent word-choice and spelling errors."
        ),
    ),
    CriterionDefinition(
        code="GRA",
        title_en="Grammatical Range and Accuracy",
        title_vi="Độ đa dạng và chính xác ngữ pháp",
        operational_focus=(
            "Control of simple and complex sentence structures, appropriate tense/voice selection for timeframes "
            "or processes, and accurate punctuation."
        ),
        negative_limiters=(
            "Cap when clause patterns are repetitive/fragmented or frequent tense, agreement, and punctuation "
            "errors impede clarity."
        ),
    ),
)


SPEAKING_CLEAN_ROOM_RUBRIC: tuple[CriterionDefinition, ...] = (
    CriterionDefinition(
        code="FC",
        title_en="Fluency and Coherence",
        title_vi="Độ trôi chảy và mạch lạc",
        operational_focus=(
            "Continuity of spoken turns, topical relevance and expansion, natural discourse markers, "
            "and distinction between content-search hesitation versus language-search breakdown."
        ),
        negative_limiters=(
            "Cap when speech stalls frequently to search for basic words, relies on self-correction loops, "
            "or fails to extend turns coherently."
        ),
    ),
    CriterionDefinition(
        code="LR",
        title_en="Lexical Resource",
        title_vi="Vốn từ vựng nói",
        operational_focus=(
            "Range and idiomatic precision of spoken vocabulary across everyday and abstract prompts, "
            "including effective paraphrasing when lexical gaps arise."
        ),
        negative_limiters=(
            "Cap when vocabulary is restricted to repetitive basic words, frequent word-choice errors obscure meaning, "
            "or memorized off-topic chunks appear."
        ),
    ),
    CriterionDefinition(
        code="GRA",
        title_en="Grammatical Range and Accuracy",
        title_vi="Độ đa dạng và chính xác ngữ pháp nói",
        operational_focus=(
            "Flexible mix of simple and subordinate spoken clauses with reliable tense, agreement, "
            "and clause-boundary control."
        ),
        negative_limiters=(
            "Cap when turns consist mostly of short basic clauses or systematic grammatical errors "
            "force listener effort."
        ),
    ),
    CriterionDefinition(
        code="P",
        title_en="Pronunciation",
        title_vi="Phát âm",
        operational_focus=(
            "Overall listener intelligibility grounded strictly in verified acoustic word/phoneme evidence "
            "(never linear 0-100 rescaling and never inferred from transcript text alone)."
        ),
        negative_limiters=(
            "Withhold as null whenever raw audio or acoustic Pronunciation Assessment is unavailable; "
            "cap when frequent mispronunciations reduce intelligibility."
        ),
    ),
)


def get_task_criteria_order(task: str) -> tuple[str, ...]:
    if task == "task2":
        return TASK2_CRITERIA_ORDER
    if task == "task1":
        return TASK1_CRITERIA_ORDER
    if task in {"speaking_full", "part1", "part2", "part3"}:
        return SPEAKING_CRITERIA_ORDER
    raise ValueError(f"Unsupported rubric task: {task!r}")


def get_task_clean_room_rubric(task: str) -> tuple[CriterionDefinition, ...]:
    if task == "task2":
        return TASK2_CLEAN_ROOM_RUBRIC
    if task == "task1":
        return TASK1_CLEAN_ROOM_RUBRIC
    if task in {"speaking_full", "part1", "part2", "part3"}:
        return SPEAKING_CLEAN_ROOM_RUBRIC
    raise ValueError(f"Clean-room rubric is not defined for task: {task!r}")
