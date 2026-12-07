"""TDD regression suite for BE v2 remediation (`BE-RR-001`, `BE-RR-002`, `OPS-002`).

All inputs are synthetic (`synthetic_input; not an accuracy measurement`),
execute strictly in-process / loopback without live cloud calls, and never mutate global `DATABASE_URL`.
"""
from __future__ import annotations

import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentEvidence, AssessmentJob
from app.main import create_app
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from tests.conftest import authenticate_client

from services.providers.adapters import parse_structured_examiner_json
from services.providers.base import (
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.scoring.engine import execute_blind_task2_scoring
from services.scoring.prompts import BlindScoringInput
from services.scoring.rubric import TASK2_CRITERIA_ORDER
from services.worker.runner import AssessmentWorker

SYNTHETIC_LABEL = "synthetic_input; not an accuracy measurement"
SYNTHETIC_PROMPT = f"{SYNTHETIC_LABEL}. Discuss whether public transit funding outweighs highway expansion."
SYNTHETIC_UNICODE_ANSWER = (
    f"Note: {SYNTHETIC_LABEL}.\r\n"
    + "In Vie\u0323\u0302t Nam 🌍, electrified rail corridors cut commuter delays significantly.\r\n"
    + unicodedata.normalize(
        "NFD",
        "Đầu tư giao thông công cộng tạo đồng thuận xã hội 📊 và giảm ùn tắc bền vững.\r\n",
    )
    + "Public transit supports growing towns with reliable daily mobility."
)


class _ScriptedExaminer:
    """Controllable non-fixture `ExaminerPort` double recording every call."""

    def __init__(
        self,
        responses: list[RawExaminerEvaluation | Exception],
        *,
        provider_id: str = "groq",
        model_family: str = "openai-oss",
        is_fixture: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self.model_family = model_family
        self.is_fixture = is_fixture
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def evaluate(
        self,
        inp: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        self.calls.append(
            {
                "consent_cloud_text": consent_cloud_text,
                "examiner_role": examiner_role,
                "repair_feedback": repair_feedback,
            }
        )
        if not self._responses:
            raise AssertionError("Examiner double called more times than scripted.")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


async def _run_full_pipeline_and_fetch_db_and_dto(
    tmp_path: Path,
    *,
    tag: str,
    answer: str,
    examiner: _ScriptedExaminer,
    locale: str = "en",
) -> tuple[Assessment, dict[str, Any], AssessmentJob]:
    """Run POST /submissions -> POST /assessments -> worker.process_one -> inspect DB row + GET /assessments/{id} DTO."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / f'{tag}.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        PRIVATE_STORAGE_DIR=tmp_path / f"priv_{tag}",
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        learner = next(a for a in accounts if a["email"] == "learner1@example.invalid")

        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=lambda _pid, **_kw: examiner,
            retriever=app.state.retriever,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, learner["email"], learner["password"])
            sub_resp = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"sub-{tag}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": answer,
                    "locale": locale,
                    "consent": {"cloud_text": True},
                },
            )
            assert sub_resp.status_code == 201, sub_resp.text
            ass_resp = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"ass-{tag}"},
                json={"submission_id": sub_resp.json()["submission_id"]},
            )
            assert ass_resp.status_code == 202, ass_resp.text
            ass_id = ass_resp.json()["assessment_id"]
            job_id = ass_resp.json()["job_id"]

            await worker.process_one(target_job_id=job_id)

            dto_resp = await client.get(f"/api/v1/assessments/{ass_id}")
            assert dto_resp.status_code == 200, dto_resp.text
            dto = dto_resp.json()

        async with app.state.session_factory() as db:
            db_ass = (
                await db.execute(
                    select(Assessment)
                    .options(
                        selectinload(Assessment.criteria_rows),
                        selectinload(Assessment.evidence_rows),
                    )
                    .where(Assessment.id == ass_id)
                )
            ).scalar_one()
            db_job = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_id))).scalar_one()
            # Detach loaded children cleanly before engine dispose
            _ = list(db_ass.criteria_rows)
            _ = list(db_ass.evidence_rows)
            return db_ass, dto, db_job
    finally:
        await app.state.engine.dispose()


def _assert_withheld_human_review(db_ass: Assessment, dto: dict[str, Any]) -> None:
    """Verify BOTH persisted SQL records and GET /api/v1/assessments/{id} DTO withheld all bands & evidence."""
    assert db_ass.is_materialized is True
    assert db_ass.quality == "needs_human_review"
    assert db_ass.overall_estimate is None
    assert len(db_ass.criteria_rows) == 4
    assert all(row.band is None for row in db_ass.criteria_rows)
    assert list(db_ass.evidence_rows) == []

    assert dto["quality"] == "needs_human_review"
    assert dto["overall_estimate"] is None
    assert len(dto["criteria"]) == 4
    assert all(item["band"] is None for item in dto["criteria"])
    assert dto["evidence"] == []


# ==============================================================================
# BE-RR-001 (P1, BE-004/H4) — Quote Repair Semantic & Judgment Integrity
# ==============================================================================


@pytest.mark.integration
async def test_be_rr_001a_bad_quote_repaired_span_with_intact_judgment_preserves_original_provisional(
    tmp_path: Path,
) -> None:
    """(a) Bad quote -> valid repaired span with judgment intact (span-only AND identical echo) -> provisional."""
    orig_rationale = "The writer does not give a clear opinion."
    orig_comment = "Opening paragraph hedges without stating a clear position."
    valid_quote = "Public transit supports growing towns"
    q_start = SYNTHETIC_UNICODE_ANSWER.index(valid_quote)
    q_end = q_start + len(valid_quote)

    initial_eval = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("6.0"), f"{orig_rationale} ({code})") for code in TASK2_CRITERIA_ORDER],
        evidence=[
            RawEvidenceItem(
                id="tr-1",
                criterion="TR",
                quote="fabricated quote absent from learner essay",
                start=0,
                end=42,
                comment=orig_comment,
            )
        ],
    )

    # Case 1: Span-only repair JSON (criteria omitted, evidence comment omitted) -> reconstructs strictly from initial!
    span_only_repair = parse_structured_examiner_json(
        f'{{"evidence": [{{"id": "tr-1", "criterion": "TR", "quote": "{valid_quote}", "start": {q_start}, "end": {q_end}}}]}}',
        model_id="groq:openai/gpt-oss-120b",
        allow_span_only_repair=True,
    )
    ex_span_only = _ScriptedExaminer([initial_eval, span_only_repair], is_fixture=True)
    db_ass, dto, db_job = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001a_span_only",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=ex_span_only,
    )
    assert len(ex_span_only.calls) == 2
    assert db_job.state == "succeeded"
    assert db_ass.quality == "provisional"
    assert db_ass.overall_estimate == Decimal("6.0")
    assert [r.band for r in db_ass.criteria_rows] == [Decimal("6.0")] * 4
    assert [r.rationale for r in db_ass.criteria_rows] == [f"{orig_rationale} ({c})" for c in TASK2_CRITERIA_ORDER]
    assert len(db_ass.evidence_rows) == 1
    ev_row: AssessmentEvidence = db_ass.evidence_rows[0]
    assert ev_row.evidence_key == "tr-1"
    assert ev_row.criterion == "TR"
    assert ev_row.comment == orig_comment
    assert ev_row.quote == valid_quote
    assert (ev_row.start_offset, ev_row.end_offset) == (q_start, q_end)
    assert SYNTHETIC_UNICODE_ANSWER[ev_row.start_offset : ev_row.end_offset] == ev_row.quote

    assert dto["quality"] == "provisional"
    assert dto["overall_estimate"] == 6.0
    assert dto["evidence"] == [
        {
            "id": "tr-1",
            "kind": "text",
            "criterion": "TR",
            "quote": valid_quote,
            "start": q_start,
            "end": q_end,
            "comment": orig_comment,
        }
    ]


@pytest.mark.integration
async def test_be_rr_001b_plain_prose_evidence_comment_reversal_without_band_mention_withholds_to_human_review(
    tmp_path: Path,
) -> None:
    """(b) Keep 6.0 & rationale unchanged, reverse evidence comment in plain prose without mentioning any band -> needs_human_review."""
    initial_text = "The writer does not give a clear opinion."
    reversed_text = "The writer gives a clear opinion throughout."
    valid_quote = "Public transit supports growing towns"
    q_start = SYNTHETIC_UNICODE_ANSWER.index(valid_quote)
    q_end = q_start + len(valid_quote)

    initial_eval = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("6.0"), initial_text) for code in TASK2_CRITERIA_ORDER],
        evidence=[RawEvidenceItem("tr-1", "TR", "not in essay", 0, 12, initial_text)],
    )
    reversed_comment_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("6.0"), initial_text) for code in TASK2_CRITERIA_ORDER],
        evidence=[RawEvidenceItem("tr-1", "TR", valid_quote, q_start, q_end, reversed_text)],
    )

    ex_comment_flip = _ScriptedExaminer([initial_eval, reversed_comment_repair], is_fixture=True)
    db_ass, dto, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001b_comment_flip",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=ex_comment_flip,
    )
    assert len(ex_comment_flip.calls) == 2
    _assert_withheld_human_review(db_ass, dto)

    # Plain-prose criterion rationale mutation (no band digits, no perfection keywords) MUST ALSO withhold!
    reversed_rationale_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("6.0"), reversed_text) for code in TASK2_CRITERIA_ORDER],
        evidence=[RawEvidenceItem("tr-1", "TR", valid_quote, q_start, q_end, initial_text)],
    )
    ex_rat_flip = _ScriptedExaminer([initial_eval, reversed_rationale_repair], is_fixture=True)
    db_ass_rat, dto_rat, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001b_rationale_flip",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=ex_rat_flip,
    )
    _assert_withheld_human_review(db_ass_rat, dto_rat)


@pytest.mark.integration
async def test_be_rr_001c_band_mutation_6_to_8_on_repair_withholds_to_human_review(
    tmp_path: Path,
) -> None:
    """(c) Change band 6.0 -> 8.0 on repair -> needs_human_review (null bands in DB and DTO)."""
    orig_text = "The writer does not give a clear opinion."
    valid_quote = "Public transit supports growing towns"
    q_start = SYNTHETIC_UNICODE_ANSWER.index(valid_quote)
    q_end = q_start + len(valid_quote)

    initial_eval = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("6.0"), orig_text) for code in TASK2_CRITERIA_ORDER],
        evidence=[RawEvidenceItem("tr-1", "TR", "not in essay", 0, 12, orig_text)],
    )
    band8_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=[RawCriterionScore(code, Decimal("8.0"), orig_text) for code in TASK2_CRITERIA_ORDER],
        evidence=[RawEvidenceItem("tr-1", "TR", valid_quote, q_start, q_end, orig_text)],
    )

    examiner = _ScriptedExaminer([initial_eval, band8_repair], is_fixture=True)
    db_ass, dto, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001c_band_drift",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=examiner,
    )
    _assert_withheld_human_review(db_ass, dto)


@pytest.mark.integration
async def test_be_rr_001d_swapped_evidence_id_or_criterion_or_extra_dropped_ids_withholds_to_human_review(
    tmp_path: Path,
) -> None:
    """(d) Swap evidence ID or criterion across criteria (or add/drop IDs) -> needs_human_review."""
    q_tr = "electrified rail corridors cut commuter delays"
    s_tr = SYNTHETIC_UNICODE_ANSWER.index(q_tr)
    q_cc = "Public transit supports growing towns"
    s_cc = SYNTHETIC_UNICODE_ANSWER.index(q_cc)

    base_criteria = [
        RawCriterionScore(code, Decimal("6.0"), f"Locked rationale for {code}.")
        for code in TASK2_CRITERIA_ORDER
    ]

    # Subcase d1: Swap `criterion` across existing IDs (`tr-1` becomes `CC`, `cc-1` becomes `TR`)
    init_two_broken = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem("tr-1", "TR", "missing tr span", 0, 15, None),
            RawEvidenceItem("cc-1", "CC", "missing cc span", 0, 15, None),
        ],
    )
    swapped_criteria_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem("tr-1", "CC", q_tr, s_tr, s_tr + len(q_tr), None),
            RawEvidenceItem("cc-1", "TR", q_cc, s_cc, s_cc + len(q_cc), None),
        ],
    )
    db_d1, dto_d1, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001d_swap_crit",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=_ScriptedExaminer([init_two_broken, swapped_criteria_repair], is_fixture=True),
    )
    _assert_withheld_human_review(db_d1, dto_d1)

    # Subcase d2: `tr-1` was ALREADY verified on initial pass while `cc-1` failed; repair swaps `tr-1` and `cc-1` quotes!
    init_one_valid_one_broken = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem("tr-1", "TR", q_tr, s_tr, s_tr + len(q_tr), "TR comment."),
            RawEvidenceItem("cc-1", "CC", "missing cc span", 0, 15, "CC comment."),
        ],
    )
    swapped_quote_ids_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem("tr-1", "TR", q_cc, s_cc, s_cc + len(q_cc), None),
            RawEvidenceItem("cc-1", "CC", q_tr, s_tr, s_tr + len(q_tr), None),
        ],
    )
    db_d2, dto_d2, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001d_swap_ids",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=_ScriptedExaminer([init_one_valid_one_broken, swapped_quote_ids_repair], is_fixture=True),
    )
    _assert_withheld_human_review(db_d2, dto_d2)

    # Subcase d3: Repair injects an extra unsolicited evidence ID (`lr-extra`) alongside `tr-1` and `cc-1`
    added_extra_id_repair = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem("tr-1", "TR", q_tr, s_tr, s_tr + len(q_tr), None),
            RawEvidenceItem("cc-1", "CC", q_cc, s_cc, s_cc + len(q_cc), None),
            RawEvidenceItem("lr-extra", "LR", q_cc, s_cc, s_cc + len(q_cc), None),
        ],
    )
    db_d3, dto_d3, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001d_extra_id",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=_ScriptedExaminer([init_two_broken, added_extra_id_repair], is_fixture=True),
    )
    _assert_withheld_human_review(db_d3, dto_d3)


@pytest.mark.integration
async def test_be_rr_001e_repair_retry_limit_enforced_and_four_unicode_crlf_nfd_emoji_quotes_verified(
    tmp_path: Path,
) -> None:
    """(e) Bounded repair retry limit enforced (never double-dipping structural + quote repair) + 4 Unicode/CRLF/NFD/emoji quotes."""
    base_criteria = [
        RawCriterionScore(code, Decimal("6.5"), f"Consistent rubric rationale ({code}).")
        for code in TASK2_CRITERIA_ORDER
    ]
    still_broken_eval = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[RawEvidenceItem("tr-1", "TR", "still missing from essay", 0, 24, "Locked TR comment.")],
    )

    # 1. max_repairs=1: initial JSON parse error consumes the single repair budget; if repaired JSON has a bad quote,
    #    ZERO additional repair calls are permitted (exact total calls == 2 -> needs_human_review)!
    ex_budget = _ScriptedExaminer(
        [ValueError("Malformed JSON on initial attempt"), still_broken_eval],
        is_fixture=True,
    )
    res_budget = await execute_blind_task2_scoring(
        prompt=SYNTHETIC_PROMPT,
        answer=SYNTHETIC_UNICODE_ANSWER,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=ex_budget,
        max_repairs=1,
    )
    assert len(ex_budget.calls) == 2
    assert res_budget.quality == "needs_human_review"
    assert res_budget.overall_estimate is None

    # 2. 4 Unicode/CRLF/NFD/emoji quotes across TR, CC, LR, GRA repaired cleanly with 0-based code-point spans
    q1_crlf = f"Note: {SYNTHETIC_LABEL}.\r\nIn Vie\u0323\u0302t Nam 🌍"
    q2_emoji = "Vie\u0323\u0302t Nam 🌍, electrified rail corridors"
    q3_nfd = unicodedata.normalize("NFD", "đồng thuận xã hội 📊 và giảm ùn tắc bền vững.\r\n")
    q4_tail = "Public transit supports growing towns with reliable daily mobility."
    quotes_4 = [("tr-1", "TR", q1_crlf), ("cc-2", "CC", q2_emoji), ("lr-3", "LR", q3_nfd), ("gra-4", "GRA", q4_tail)]

    init_4_broken = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem(eid, crit, f"unverified paraphrase for {crit}", 0, 10, f"Original {crit} comment.")
            for eid, crit, _ in quotes_4
        ],
    )
    repaired_4_valid = RawExaminerEvaluation(
        model_id="groq:openai/gpt-oss-120b",
        criteria=base_criteria,
        evidence=[
            RawEvidenceItem(
                eid,
                crit,
                q,
                SYNTHETIC_UNICODE_ANSWER.index(q),
                SYNTHETIC_UNICODE_ANSWER.index(q) + len(q),
                None,  # Span-only: omit comment, engine reconstructs original comment
            )
            for eid, crit, q in quotes_4
        ],
    )
    ex_4 = _ScriptedExaminer([init_4_broken, repaired_4_valid], is_fixture=True)
    db_ass4, dto4, _ = await _run_full_pipeline_and_fetch_db_and_dto(
        tmp_path,
        tag="rr001e_four_unicode",
        answer=SYNTHETIC_UNICODE_ANSWER,
        examiner=ex_4,
    )
    assert len(ex_4.calls) == 2
    assert db_ass4.quality == "provisional"
    assert db_ass4.overall_estimate == Decimal("6.5")
    assert len(db_ass4.evidence_rows) == 4
    assert len(dto4["evidence"]) == 4

    for idx, (eid, crit, expected_q) in enumerate(quotes_4):
        db_ev = db_ass4.evidence_rows[idx]
        dto_ev = dto4["evidence"][idx]
        expected_s = SYNTHETIC_UNICODE_ANSWER.index(expected_q)
        expected_e = expected_s + len(expected_q)

        assert db_ev.evidence_key == eid == dto_ev["id"]
        assert db_ev.criterion == crit == dto_ev["criterion"]
        assert db_ev.comment == f"Original {crit} comment." == dto_ev["comment"]
        assert (db_ev.start_offset, db_ev.end_offset) == (expected_s, expected_e)
        assert (dto_ev["start"], dto_ev["end"]) == (expected_s, expected_e)
        assert SYNTHETIC_UNICODE_ANSWER[dto_ev["start"] : dto_ev["end"]] == expected_q == dto_ev["quote"]


# ==============================================================================
# BE-RR-002 (P2, BE-011) — Capability Readiness vs Worker Execution Policy
# ==============================================================================


@pytest.mark.integration
@pytest.mark.parametrize("fixture_on", [False, True])
@pytest.mark.parametrize("dual_on", [False, True])
@pytest.mark.parametrize("consent_cloud", [False, True])
async def test_be_rr_002_zero_key_matrix_daily_and_advanced_across_fixture_dual_and_consent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_on: bool,
    dual_on: bool,
    consent_cloud: bool,
) -> None:
    """Test `daily` and `advanced` separately across `fixture` on/off, `dual` on/off, and `consent.cloud_text` false/true.

    Invariants:
    - 0 outbound provider HTTP calls.
    - Every mode advertised in `/api/v1/capabilities` has a working worker execution path matching its protocol.
    - `daily` succeeds on single local fixture without cloud consent even when `ENABLE_DUAL_EXAMINER=true`.
    - `advanced` is never advertised under zero-key / fixture-only configs, never lowered to single-examiner, and never uses 2 fixtures.
    - `mock` and `calibrated` remain closed (`0` calibrated rows).
    """
    from app.worker import create_worker_from_settings

    outbound_provider_calls = 0
    orig_send = httpx.AsyncClient.send

    async def _guarded_send(self: httpx.AsyncClient, request: httpx.Request, *args: Any, **kwargs: Any) -> httpx.Response:
        nonlocal outbound_provider_calls
        if request.url.host != "fixture.invalid":
            outbound_provider_calls += 1
            raise AssertionError(f"Forbidden outbound network call to {request.url}")
        return await orig_send(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)

    tag = f"f{int(fixture_on)}_d{int(dual_on)}_c{int(consent_cloud)}"
    db_url = f"sqlite+aiosqlite:///{(tmp_path / f'rr002_{tag}.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=fixture_on,
        ENABLE_DUAL_EXAMINER=dual_on,
        PRIVATE_STORAGE_DIR=tmp_path / f"priv_{tag}",
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        CLAUDE_API_KEY=None,
    )
    app = create_app(cfg)
    worker, worker_engine = create_worker_from_settings(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        learner = next(a for a in accounts if a["email"] == "learner1@example.invalid")

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://fixture.invalid",
        ) as client:
            caps = (await client.get("/api/v1/capabilities")).json()
            t2 = next(f for f in caps["features"] if f["id"] == "writing.task2.scoring")
            assert "mock" not in t2["modes"]

            if fixture_on:
                assert t2["status"] == "experimental"
                assert t2["modes"] == ["daily"]
            else:
                assert t2["status"] == "unavailable"
                assert t2["modes"] == []

            csrf = await authenticate_client(client, learner["email"], learner["password"])

            # 1. Exercise `daily` mode
            sub_daily = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"daily-sub-{tag}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_UNICODE_ANSWER,
                    "locale": "en",
                    "consent": {"cloud_text": consent_cloud},
                },
            )
            assert sub_daily.status_code == 201, sub_daily.text
            ass_daily = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"daily-ass-{tag}"},
                json={"submission_id": sub_daily.json()["submission_id"]},
            )
            assert ass_daily.status_code == 202
            await worker.process_one(target_job_id=ass_daily.json()["job_id"])
            job_daily = (await client.get(f"/api/v1/jobs/{ass_daily.json()['job_id']}")).json()

            if fixture_on:
                assert "daily" in t2["modes"]
                assert job_daily["state"] == "succeeded", job_daily
                dto_daily = (await client.get(f"/api/v1/assessments/{ass_daily.json()['assessment_id']}")).json()
                assert dto_daily["quality"] == "provisional"
                assert dto_daily["versions"]["calibration"] is None
                # Single fixture examiner only — never two fixtures masquerading as dual examiners
                assert dto_daily["versions"]["model"] == "deterministic-synthetic-stub-v1"
            else:
                assert "daily" not in t2["modes"]
                assert job_daily["state"] == "deferred"
                assert job_daily["reason_code"] == "missing_credentials"

            # 2. Exercise `advanced` mode separately
            sub_adv = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"adv-sub-{tag}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "advanced",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_UNICODE_ANSWER,
                    "locale": "en",
                    "consent": {"cloud_text": consent_cloud},
                },
            )
            assert sub_adv.status_code == 201, sub_adv.text
            ass_adv = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"adv-ass-{tag}"},
                json={"submission_id": sub_adv.json()["submission_id"]},
            )
            assert ass_adv.status_code == 202
            await worker.process_one(target_job_id=ass_adv.json()["job_id"])
            job_adv = (await client.get(f"/api/v1/jobs/{ass_adv.json()['job_id']}")).json()

            assert "advanced" not in t2["modes"]
            assert job_adv["state"] == "deferred", job_adv
            assert job_adv["reason_code"] == "dual_examiner_family_unavailable"
            not_ready_adv = await client.get(f"/api/v1/assessments/{ass_adv.json()['assessment_id']}")
            assert not_ready_adv.status_code == 409

        async with app.state.session_factory() as db:
            calibrated_rows = (
                await db.execute(select(Assessment).where(Assessment.quality == "calibrated"))
            ).scalars().all()
            assert calibrated_rows == []

        assert outbound_provider_calls == 0
    finally:
        await worker_engine.dispose()
        await app.state.engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("dual_on", [False, True])
async def test_be_rr_002_single_vs_dual_cloud_families_advertised_modes_match_worker_execution(
    tmp_path: Path,
    dual_on: bool,
) -> None:
    """Verify `/api/v1/capabilities` and worker execution align when 1 cloud family vs 2 distinct cloud families are configured."""
    import json as _json

    from app.services.provider_policy import build_dual_examiner_resolvers

    quote = "Public transit supports growing towns"
    q_start = SYNTHETIC_UNICODE_ANSWER.index(quote)
    q_end = q_start + len(quote)
    mock_calls: list[str] = []

    def _mock_cloud_handler(req: httpx.Request) -> httpx.Response:
        mock_calls.append(req.url.host)
        content = _json.dumps(
            {
                "criteria": [
                    {"code": code, "band": 6.5, "rationale": f"Consistent rubric analysis ({code})."}
                    for code in TASK2_CRITERIA_ORDER
                ],
                "evidence": [{"id": "ev-tr-1", "criterion": "TR", "quote": quote, "start": q_start, "end": q_end}],
            }
        )
        resolved_model = (
            "openai/gpt-oss-120b"
            if "groq.com" in req.url.host
            else "nvidia/nemotron-3-ultra-550b-a55b:free"
        )
        return httpx.Response(
            200,
            json={"model": resolved_model, "choices": [{"message": {"content": content}}]},
        )

    mock_transport = httpx.MockTransport(_mock_cloud_handler)

    # --- Subcase A: Only 1 cloud family configured (`groq` only) -> ONLY `daily` advertised, `advanced` held! ---
    db_1 = f"sqlite+aiosqlite:///{(tmp_path / f'one_fam_{int(dual_on)}.db').as_posix()}"
    cfg_1 = Settings(
        APP_ENV="test",
        DATABASE_URL=db_1,
        ENABLE_DUAL_EXAMINER=dual_on,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY="gsk_synthetic_test_only",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
    )
    app_1 = create_app(cfg_1)
    p1, s1, tb1 = build_dual_examiner_resolvers(cfg_1, transport=mock_transport)
    w_1 = AssessmentWorker(
        session_factory=app_1.state.session_factory,
        examiner_resolver=p1,
        secondary_examiner_resolver=s1,
        tie_breaker_resolver=tb1,
    )
    try:
        async with app_1.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts_1 = await seed_ephemeral_dev_users(database_url=db_1, create_schema_if_sqlite=False)
        learner_1 = next(a for a in accounts_1 if a["email"] == "learner1@example.invalid")

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_1), base_url="http://fixture.invalid") as c1:
            caps_1 = (await c1.get("/api/v1/capabilities")).json()
            t2_1 = next(f for f in caps_1["features"] if f["id"] == "writing.task2.scoring")
            assert t2_1["status"] == "ready"
            assert t2_1["modes"] == ["daily"]

            csrf_1 = await authenticate_client(c1, learner_1["email"], learner_1["password"])
            mock_calls.clear()
            sub_d1 = await c1.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_1, "Idempotency-Key": f"c1-daily-{int(dual_on)}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_UNICODE_ANSWER,
                    "consent": {"cloud_text": True},
                },
            )
            ass_d1 = await c1.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf_1, "Idempotency-Key": f"c1-daily-a-{int(dual_on)}"},
                json={"submission_id": sub_d1.json()["submission_id"]},
            )
            await w_1.process_one(target_job_id=ass_d1.json()["job_id"])
            job_d1 = (await c1.get(f"/api/v1/jobs/{ass_d1.json()['job_id']}")).json()
            assert job_d1["state"] == "succeeded"
            assert len(mock_calls) == 1
    finally:
        await app_1.state.engine.dispose()

    # --- Subcase B: 2 distinct cloud families + fixture=True -> `daily` & `advanced` advertised (`mock` closed) ---
    db_2 = f"sqlite+aiosqlite:///{(tmp_path / f'two_fam_{int(dual_on)}.db').as_posix()}"
    cfg_2 = Settings(
        APP_ENV="test",
        DATABASE_URL=db_2,
        ENABLE_DUAL_EXAMINER=dual_on,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        GROQ_API_KEY="gsk_synthetic_test_only",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_FREE_TIER_VERIFIED=True,
        OPENROUTER_API_KEY="sk-or-synthetic-test-only",
        OPENROUTER_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free",
    )
    app_2 = create_app(cfg_2)
    p2, s2, tb2 = build_dual_examiner_resolvers(cfg_2, transport=mock_transport)
    w_2 = AssessmentWorker(
        session_factory=app_2.state.session_factory,
        examiner_resolver=p2,
        secondary_examiner_resolver=s2,
        tie_breaker_resolver=tb2,
    )
    try:
        async with app_2.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts_2 = await seed_ephemeral_dev_users(database_url=db_2, create_schema_if_sqlite=False)
        learner_2 = next(a for a in accounts_2 if a["email"] == "learner1@example.invalid")

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_2), base_url="http://fixture.invalid") as c2:
            caps_2 = (await c2.get("/api/v1/capabilities")).json()
            t2_2 = next(f for f in caps_2["features"] if f["id"] == "writing.task2.scoring")
            assert t2_2["status"] == "ready"
            assert t2_2["modes"] == ["daily", "advanced"]
            assert "mock" not in t2_2["modes"]

            csrf_2 = await authenticate_client(c2, learner_2["email"], learner_2["password"])

            # Advanced + consent=False MUST fail closed (`consent_required`, 0 cloud calls, never downgraded to fixture!)
            mock_calls.clear()
            sub_adv_nc = await c2.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_2, "Idempotency-Key": f"c2-adv-nc-{int(dual_on)}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "advanced",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_UNICODE_ANSWER,
                    "consent": {"cloud_text": False},
                },
            )
            ass_adv_nc = await c2.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf_2, "Idempotency-Key": f"c2-adv-nc-a-{int(dual_on)}"},
                json={"submission_id": sub_adv_nc.json()["submission_id"]},
            )
            await w_2.process_one(target_job_id=ass_adv_nc.json()["job_id"])
            job_adv_nc = (await c2.get(f"/api/v1/jobs/{ass_adv_nc.json()['job_id']}")).json()
            assert job_adv_nc["state"] == "failed"
            assert job_adv_nc["reason_code"] == "consent_required"
            assert len(mock_calls) == 0

            # Advanced + consent=True MUST execute BOTH distinct model families (`groq` + `openrouter`)!
            mock_calls.clear()
            sub_adv_ok = await c2.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_2, "Idempotency-Key": f"c2-adv-ok-{int(dual_on)}"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "advanced",
                    "prompt": SYNTHETIC_PROMPT,
                    "answer": SYNTHETIC_UNICODE_ANSWER,
                    "consent": {"cloud_text": True},
                },
            )
            ass_adv_ok = await c2.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf_2, "Idempotency-Key": f"c2-adv-ok-a-{int(dual_on)}"},
                json={"submission_id": sub_adv_ok.json()["submission_id"]},
            )
            await w_2.process_one(target_job_id=ass_adv_ok.json()["job_id"])
            job_adv_ok = (await c2.get(f"/api/v1/jobs/{ass_adv_ok.json()['job_id']}")).json()
            assert job_adv_ok["state"] == "succeeded", job_adv_ok
            assert len(mock_calls) == 2
            dto_adv_ok = (await c2.get(f"/api/v1/assessments/{ass_adv_ok.json()['assessment_id']}")).json()
            assert dto_adv_ok["quality"] == "provisional"
            assert "examiner_a=groq:" in dto_adv_ok["versions"]["model"]
            assert "examiner_b=openrouter:" in dto_adv_ok["versions"]["model"]
    finally:
        await app_2.state.engine.dispose()


@pytest.mark.unit
def test_ops_002_agents_md_and_handoffs_document_active_sql_outbox_worker_truthfully() -> None:
    """OPS-002: Verify AGENTS.md:4 accurately describes the active SQL outbox DB-polling worker vs Redis/ARQ relay."""
    from app._paths import REPO_ROOT

    agents_lines = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    line_4 = agents_lines[3]
    assert "python -m app.worker" in line_4
    assert "services/worker/runner.py" in line_4
    assert "not on the active runtime consumer path" in line_4

    required_headings = (
        "## 1. Mục tiêu hiện tại",
        "## 2. Vừa hoàn thành & Quyết định thiết kế",
        "## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)",
        "## 4. Bước tiếp theo ngay lập tức",
        "## 5. Bug / Cảnh báo tồn đọng",
    )
    for rel in ("HANDOFF.md", "docs/lanes/be/HANDOFF.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert len(text.splitlines()) < 100, f"{rel} exceeded 100-line governance limit"
        for heading in required_headings:
            assert heading in text, f"{rel} missing required heading {heading!r}"


# ==============================================================================
# INT-008 — Bounded O(1)-Memory Drain Before 422 payload_too_large
# ==============================================================================


async def _invoke_raw_asgi(
    asgi_app: Any,
    *,
    headers: list[tuple[bytes, bytes]],
    chunks: list[bytes],
    stall_event: Any | None = None,
) -> tuple[int, dict[str, str], bytes, int, int]:
    """Drive raw ASGI `http` scope and count exact `receive()` calls before and total."""
    idx = 0
    receive_calls = 0
    receives_before_response_start: int | None = None
    sent_messages: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        nonlocal idx, receive_calls
        receive_calls += 1
        if idx < len(chunks):
            body = chunks[idx]
            idx += 1
            more = (idx < len(chunks)) or (stall_event is not None)
            return {"type": "http.request", "body": body, "more_body": more}
        if stall_event is not None:
            await stall_event.wait()
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: dict[str, Any]) -> None:
        nonlocal receives_before_response_start
        if message["type"] == "http.response.start" and receives_before_response_start is None:
            receives_before_response_start = receive_calls
        sent_messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/submissions",
        "raw_path": b"/api/v1/submissions",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 18310),
        "server": ("127.0.0.1", 18311),
    }
    await asgi_app(scope, _receive, _send)

    start_msg = next(m for m in sent_messages if m["type"] == "http.response.start")
    resp_headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start_msg.get("headers", [])}
    resp_body = b"".join(m.get("body", b"") for m in sent_messages if m["type"] == "http.response.body")
    return (
        int(start_msg["status"]),
        resp_headers,
        resp_body,
        receives_before_response_start or 0,
        receive_calls,
    )


@pytest.mark.security
async def test_int_008a_declared_content_length_within_drain_bound_drains_all_chunks_before_422(
    tmp_path: Path,
) -> None:
    """INT-008: ~146 KB POST (`Content-Length > 65536` and `<= 1 MiB`) drains all chunks in O(1) memory before 422
    so Uvicorn `Connection: close` never triggers Winsock TCP RST (`read ECONNRESET`) through Next rewrite.
    """
    import json as _json

    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'int008a.db').as_posix()}",
        MAX_BODY_SIZE_BYTES=65536,
        CORS_ALLOWED_ORIGINS="http://127.0.0.1:18310",
    )
    app = create_app(cfg)
    try:
        chunks = [b"x" * 16384 for _ in range(8)] + [b"y" * 14959]  # 146,031 bytes across 9 chunks
        total_len = sum(len(c) for c in chunks)
        assert total_len == 146031

        status, hdrs, body, before_start, total_recvs = await _invoke_raw_asgi(
            app,
            headers=[
                (b"host", b"127.0.0.1:18311"),
                (b"origin", b"http://127.0.0.1:18310"),
                (b"connection", b"close"),
                (b"content-type", b"application/json"),
                (b"content-length", str(total_len).encode("ascii")),
            ],
            chunks=chunks,
        )
        assert status == 422
        parsed = _json.loads(body.decode("utf-8"))
        assert parsed["error"]["code"] == "payload_too_large"
        assert hdrs.get("access-control-allow-origin") == "http://127.0.0.1:18310"
        assert hdrs.get("access-control-allow-credentials") == "true"
        assert bool(hdrs.get("x-request-id"))
        assert before_start == len(chunks) == total_recvs == 9
    finally:
        await app.state.engine.dispose()


@pytest.mark.security
async def test_int_008b_declared_content_length_above_dos_drain_cap_skips_drain_and_forces_connection_close(
    tmp_path: Path,
) -> None:
    """INT-008 DoS guard: `Content-Length > max_drain_bytes` (e.g. 5 MiB > 1 MiB) reads 0 chunks and sets Connection: close."""
    import json as _json

    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'int008b.db').as_posix()}",
        MAX_BODY_SIZE_BYTES=65536,
        CORS_ALLOWED_ORIGINS="http://127.0.0.1:18310",
    )
    app = create_app(cfg)
    try:
        status, hdrs, body, before_start, total_recvs = await _invoke_raw_asgi(
            app,
            headers=[
                (b"host", b"127.0.0.1:18311"),
                (b"origin", b"http://127.0.0.1:18310"),
                (b"content-type", b"application/json"),
                (b"content-length", b"5000000"),
            ],
            chunks=[b"z" * 16384],
        )
        assert status == 422
        assert _json.loads(body.decode("utf-8"))["error"]["code"] == "payload_too_large"
        assert before_start == 0
        assert total_recvs == 0
        assert hdrs.get("connection") == "close"
        assert hdrs.get("access-control-allow-origin") == "http://127.0.0.1:18310"
    finally:
        await app.state.engine.dispose()


@pytest.mark.security
async def test_int_008c_chunked_streaming_oversized_drains_within_bound_and_caps_on_byte_or_timeout_limit() -> None:
    """INT-008 chunked/streaming: drains ~146 KB chunked stream cleanly, and enforces both byte ceiling and timeout ceiling."""
    import asyncio
    import json as _json

    from app.middleware import RequestIdAndBodyLimitMiddleware

    async def _unreachable_inner(_scope: Any, _receive: Any, _send: Any) -> None:
        raise AssertionError("Inner ASGI app must never execute on oversized body.")

    # 1. Chunked ~146 KB (`<= 256 KB` custom drain cap) -> drains all 9 chunks before sending 422!
    mw = RequestIdAndBodyLimitMiddleware(
        _unreachable_inner,
        max_body_size_bytes=65536,
        max_drain_bytes=262144,
        max_drain_seconds=1.0,
    )
    chunks_9 = [b"a" * 16384 for _ in range(9)]  # 147,456 bytes
    st1, hdrs1, body1, before1, total1 = await _invoke_raw_asgi(
        mw,
        headers=[(b"transfer-encoding", b"chunked"), (b"content-type", b"application/json")],
        chunks=chunks_9,
    )
    assert st1 == 422
    assert _json.loads(body1.decode("utf-8"))["error"]["code"] == "payload_too_large"
    assert before1 == total1 == 9
    assert "connection" not in hdrs1

    # 2. Chunked stream exceeding `max_drain_bytes=131072` (30 chunks * 16 KB = 480 KB) -> stops at byte cap (9 chunks = 144 KB)!
    mw_byte_cap = RequestIdAndBodyLimitMiddleware(
        _unreachable_inner,
        max_body_size_bytes=65536,
        max_drain_bytes=131072,
        max_drain_seconds=1.0,
    )
    st2, hdrs2, body2, before2, total2 = await _invoke_raw_asgi(
        mw_byte_cap,
        headers=[(b"transfer-encoding", b"chunked"), (b"content-type", b"application/json")],
        chunks=[b"b" * 16384 for _ in range(30)],
    )
    assert st2 == 422
    assert _json.loads(body2.decode("utf-8"))["error"]["code"] == "payload_too_large"
    assert before2 == total2 == 9  # 9 * 16384 = 147456 > 131072 -> halted strictly without reading chunks 10..30!
    assert hdrs2.get("connection") == "close"

    # 3. Stalled sender exceeding `max_drain_seconds=0.05` -> aborts drain on timeout and sets `Connection: close`!
    mw_time_cap = RequestIdAndBodyLimitMiddleware(
        _unreachable_inner,
        max_body_size_bytes=65536,
        max_drain_bytes=1_048_576,
        max_drain_seconds=0.05,
    )
    never_set = asyncio.Event()
    st3, hdrs3, body3, _, _ = await _invoke_raw_asgi(
        mw_time_cap,
        headers=[(b"content-length", b"146076"), (b"content-type", b"application/json")],
        chunks=[b"c" * 32768],
        stall_event=never_set,
    )
    assert st3 == 422
    assert _json.loads(body3.decode("utf-8"))["error"]["code"] == "payload_too_large"
    assert hdrs3.get("connection") == "close"


@pytest.mark.integration
async def test_int_008d_live_uvicorn_loopback_connection_close_146kb_zero_tcp_rst(tmp_path: Path) -> None:
    """INT-008 live TCP proof: real Uvicorn H11Protocol on 127.0.0.1:181xx returns 422 payload_too_large (0 TCP RST)
    across repeated ~146 KB requests streamed in 16 KB chunks with `Connection: close` (Content-Length & chunked).
    """
    import os
    import socket
    import subprocess
    import sys
    import time

    from app._paths import REPO_ROOT

    port = 18135
    for cand in range(18135, 18185):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", cand))
                port = cand
                break
            except OSError:
                continue

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'int008_tcp.db').as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["CORS_ALLOWED_ORIGINS"] = "http://127.0.0.1:18310"
    env["COOKIE_SECURE"] = "false"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
        cwd=str(REPO_ROOT / "apps" / "api"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/api/v1/capabilities", timeout=1.0)
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.15)
        else:
            raise AssertionError("Loopback Uvicorn failed to start on 127.0.0.1")

        body_146k = (b'{"answer":"' + (b"A" * 146018) + b'"}')  # 146,031 bytes
        assert len(body_146k) == 146031

        def _send_raw_connection_close(*, chunked: bool) -> bytes:
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
                if not chunked:
                    head = (
                        "POST /api/v1/submissions HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{port}\r\n"
                        "Origin: http://127.0.0.1:18310\r\n"
                        "Content-Type: application/json\r\n"
                        f"Content-Length: {len(body_146k)}\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("ascii")
                    sock.sendall(head)
                    for off in range(0, len(body_146k), 16384):
                        sock.sendall(body_146k[off : off + 16384])
                else:
                    head = (
                        "POST /api/v1/submissions HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{port}\r\n"
                        "Origin: http://127.0.0.1:18310\r\n"
                        "Content-Type: application/json\r\n"
                        "Transfer-Encoding: chunked\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("ascii")
                    sock.sendall(head)
                    for off in range(0, len(body_146k), 16384):
                        piece = body_146k[off : off + 16384]
                        sock.sendall(f"{len(piece):x}\r\n".encode("ascii") + piece + b"\r\n")
                    sock.sendall(b"0\r\n\r\n")

                received = bytearray()
                while True:
                    buf = sock.recv(4096)
                    if not buf:
                        break
                    received.extend(buf)
                return bytes(received)

        for chunked_flag in (False, True):
            for _ in range(5):
                raw_resp = _send_raw_connection_close(chunked=chunked_flag)
                text_resp = raw_resp.decode("utf-8", errors="replace")
                assert text_resp.startswith("HTTP/1.1 422 "), text_resp[:200]
                assert '"payload_too_large"' in text_resp
                assert "access-control-allow-origin: http://127.0.0.1:18310" in text_resp.lower()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3.0)




