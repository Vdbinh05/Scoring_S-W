"""Campaign 21-LQ T04 (`C20-BE-B01` P1) regression tests for Academic Task 1 visual grounding honesty.

Verifies:
1. v2 Academic Writing Task 1 with `stimulus_source="none"` (`missing_visual_incomplete`,
   `verified_facts_count == 0`) MUST withhold `TA=None`, `overall_estimate=None`,
   `quality="incomplete"`, and exclude TA evidence while preserving CC/LR/GRA — even
   when the prompt describes numbered stages (`stage 1, stage 2 and stage 3`), numbered
   lists, or grounded-data headers.
2. Defense-in-depth: `build_grounded_writing_prompt` with `missing_visual_incomplete`
   neutralizes numbered stages and grounded-header markers so `analyze_task1_prompt(...)`
   reports `has_grounded_source_context is False`.
3. Positive control: valid grounded Academic Task 1 (`approved_dataset`) yields
   `grounding_status="grounded"`, `verified_facts_count >= 1`, `quality="provisional"`,
   and non-null `TA` and `overall_estimate`.
4. v1 preservation: legacy `execute_blind_task1_scoring` preserves inline-grounded and
   ungrounded Academic Task 1 prompt heuristics unchanged.
"""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.worker import create_worker_from_settings

from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import execute_blind_task1_scoring
from services.scoring.visual_grounding import (
    APPROVED_VISUAL_STIMULI,
    build_grounded_writing_prompt,
    resolve_writing_visual_grounding,
)
from services.scoring.writing_composite import analyze_task1_prompt

SYNTH = "synthetic_input; not an accuracy measurement"
ORIGIN = "http://127.0.0.1:3000"


def _csrf_headers(csrf: str) -> dict[str, str]:
    return {
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(uuid.uuid4()),
        "Origin": ORIGIN,
    }


async def _submit_and_score_v2_writing(
    client: httpx.AsyncClient,
    worker: Any,
    csrf: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    created = await client.post(
        "/api/v2/writing/submissions",
        json=payload,
        headers=_csrf_headers(csrf),
    )
    assert created.status_code == 201, created.text
    sub_id = created.json()["submission_id"]

    queued = await client.post(
        "/api/v2/assessments",
        json={"submission_id": sub_id},
        headers=_csrf_headers(csrf),
    )
    assert queued.status_code == 202, queued.text
    ass_id = queued.json()["assessment_id"]
    job_id = queued.json()["job_id"]

    step = await worker.process_one()
    assert step is not None

    job_res = await client.get(f"/api/v2/jobs/{job_id}")
    assert job_res.status_code == 200, job_res.text
    assert job_res.json()["state"] == "succeeded", job_res.text

    ass_res = await client.get(f"/api/v2/assessments/{ass_id}")
    assert ass_res.status_code == 200, ass_res.text
    return ass_res.json()


async def _setup_v2_app_and_login(tmp_path: Path, db_name: str) -> tuple[Any, Any, Any, dict[str, Any]]:
    dsn = f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=tmp_path / "media",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        BYOK_MASTER_KEY_B64=None,
    )
    app = create_app(cfg)
    worker, worker_engine = create_worker_from_settings(cfg)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
    learner = next(u for u in users if u["email"] == "learner1@example.invalid")
    return app, worker, worker_engine, learner


@pytest.mark.integration
async def test_c21_be_b01_v2_academic_missing_visual_numbered_stages_forces_null_ta_and_overall(
    tmp_path: Path,
) -> None:
    """C20-BE-B01: Academic Task 1 with missing visual (`missing_visual_incomplete`,
    0 verified facts) and numbered stages MUST force `TA=None`, `overall_estimate=None`,
    `quality="incomplete"`, while preserving CC/LR/GRA and verified non-TA spans.
    """
    app, worker, worker_engine, learner = await _setup_v2_app_and_login(tmp_path, "c21_be_b01_missing.sqlite3")
    try:
        _, approved_ctx = next(iter(APPROVED_VISUAL_STIMULI.items()))
        sample_answer = (
            f"[{SYNTH}] Overall, the chart shows clear contrasting stages across the process. "
            f"{approved_ctx.facts[0]} "
            "Additionally, clear paragraph transitions support cohesion and grammatical accuracy."
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            pre_csrf = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
            login = await client.post(
                "/api/v2/auth/login",
                json={"email": learner["email"], "password": learner["password"]},
                headers={"X-CSRF-Token": pre_csrf},
            )
            assert login.status_code == 200, login.text
            csrf = login.json()["csrf_token"]

            # 1a. Exact C20-BE-B01 repro: numbered stages + "process stages" + stimulus_source="none"
            missing_stages_payload = {
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "stimulus_source": "none",
                "prompt": (
                    f"[{SYNTH}] The missing diagram shows three process stages. "
                    "Summarise the missing diagram, covering stage 1, stage 2 and stage 3."
                ),
                "answer": sample_answer,
                "consent": {"cloud_text": False, "cloud_image": False},
            }
            res_stages = await _submit_and_score_v2_writing(client, worker, csrf, missing_stages_payload)
            vg = res_stages["visual_grounding"]
            assert vg is not None
            assert vg["grounding_status"] == "missing_visual_incomplete"
            assert vg["verified_facts_count"] == 0
            criteria_map = {c["code"]: c["band"] for c in res_stages["criteria"]}
            assert res_stages["quality"] == "incomplete", res_stages
            assert res_stages["overall_estimate"] is None, res_stages
            assert criteria_map["TA"] is None, criteria_map
            assert criteria_map["CC"] is not None
            assert criteria_map["LR"] is not None
            assert criteria_map["GRA"] is not None
            assert all(ev["criterion"] != "TA" for ev in res_stages["evidence"])
            for ev in res_stages["evidence"]:
                assert sample_answer[ev["start"] : ev["end"]] == ev["quote"]

            # 1b. Multiline numbered steps + "source data" phrasing with absent visual
            missing_steps_payload = {
                **missing_stages_payload,
                "prompt": (
                    f"[{SYNTH}] Describe the process from the source data (missing image):\n"
                    "1. Raw materials are collected.\n"
                    "2. Materials are heated in step 2.\n"
                    "3. Finished goods are packaged in step 3."
                ),
            }
            res_steps = await _submit_and_score_v2_writing(client, worker, csrf, missing_steps_payload)
            assert res_steps["visual_grounding"]["grounding_status"] == "missing_visual_incomplete"
            assert res_steps["visual_grounding"]["verified_facts_count"] == 0
            steps_criteria = {c["code"]: c["band"] for c in res_steps["criteria"]}
            assert res_steps["quality"] == "incomplete", res_steps
            assert res_steps["overall_estimate"] is None, res_steps
            assert steps_criteria["TA"] is None, steps_criteria
            assert steps_criteria["CC"] is not None
            assert steps_criteria["LR"] is not None
            assert steps_criteria["GRA"] is not None
    finally:
        await worker_engine.dispose()
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_c21_be_b01_build_grounded_prompt_neutralizes_numbered_stages_when_ungrounded() -> None:
    """Defense-in-depth: `build_grounded_writing_prompt` with `missing_visual_incomplete`
    must not emit text that satisfies `_has_grounded_academic_data_in_prompt`.
    """
    res_none = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="none",
    )
    assert res_none.grounding_status == "missing_visual_incomplete"
    assert res_none.verified_facts_count == 0
    built_missing = build_grounded_writing_prompt(
        f"[{SYNTH}] The missing diagram shows three process stages. "
        "Summarise the missing diagram, covering stage 1, stage 2 and stage 3.",
        module="academic",
        task="task1",
        resolved_visual=res_none,
    )
    assert analyze_task1_prompt(built_missing).has_grounded_source_context is False


@pytest.mark.integration
async def test_c21_be_b01_v2_academic_grounded_visual_positive_control(tmp_path: Path) -> None:
    """Positive control: valid grounded approved visual stimulus yields non-null provisional TA/overall."""
    app, worker, worker_engine, learner = await _setup_v2_app_and_login(tmp_path, "c21_be_b01_pos.sqlite3")
    try:
        approved_id, approved_ctx = next(iter(APPROVED_VISUAL_STIMULI.items()))
        sample_answer = (
            f"[{SYNTH}] Overall, the chart shows clear contrasting stages across the process. "
            f"{approved_ctx.facts[0]} "
            "Additionally, clear paragraph transitions support cohesion and grammatical accuracy."
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            pre_csrf = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
            login = await client.post(
                "/api/v2/auth/login",
                json={"email": learner["email"], "password": learner["password"]},
                headers={"X-CSRF-Token": pre_csrf},
            )
            assert login.status_code == 200, login.text
            csrf = login.json()["csrf_token"]

            grounded_payload = {
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "stimulus_source": "approved_dataset",
                "approved_stimulus_id": approved_id,
                "prompt": f"[{SYNTH}] Summarise the approved chart covering stage 1, stage 2 and stage 3.",
                "answer": sample_answer,
                "consent": {"cloud_text": False, "cloud_image": False},
            }
            res_grounded = await _submit_and_score_v2_writing(client, worker, csrf, grounded_payload)
            assert res_grounded["visual_grounding"]["grounding_status"] == "grounded"
            assert res_grounded["visual_grounding"]["verified_facts_count"] >= 1
            grounded_criteria = {c["code"]: c["band"] for c in res_grounded["criteria"]}
            assert res_grounded["quality"] == "provisional"
            assert res_grounded["overall_estimate"] is not None
            assert grounded_criteria["TA"] is not None
            assert grounded_criteria["CC"] is not None
            assert grounded_criteria["LR"] is not None
            assert grounded_criteria["GRA"] is not None
    finally:
        await worker_engine.dispose()
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_c21_be_b01_v1_entrypoint_inline_grounded_and_ungrounded_unchanged() -> None:
    """v1 preservation: legacy `execute_blind_task1_scoring` preserves inline-grounded and
    ungrounded Academic Task 1 prompt heuristics unchanged.
    """
    examiner = DeterministicFixtureExaminer()
    answer = (
        f"[{SYNTH}] Overall, the process moves through three clear stages from collection to packaging. "
        "Each step is organized logically with accurate lexical choices and varied sentence structures."
    )

    v1_inline_grounded = await execute_blind_task1_scoring(
        prompt=(
            f"[{SYNTH}] Summarise the process diagram below.\n"
            "Stage 1: Collection\nStage 2: Sorting\nStage 3: Recycling"
        ),
        answer=answer,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=examiner,
    )
    v1_criteria = {c.code: c.band for c in v1_inline_grounded.criteria}
    assert v1_inline_grounded.quality == "provisional"
    assert v1_inline_grounded.overall_estimate is not None
    assert v1_criteria["TA"] is not None

    v1_ungrounded = await execute_blind_task1_scoring(
        prompt=f"[{SYNTH}] The bar chart below compares energy use between 2010 and 2020.",
        answer=answer,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=examiner,
    )
    v1_ung_criteria = {c.code: c.band for c in v1_ungrounded.criteria}
    assert v1_ungrounded.quality == "incomplete"
    assert v1_ungrounded.overall_estimate is None
    assert v1_ung_criteria["TA"] is None
    assert v1_ung_criteria["CC"] is not None
    assert v1_ung_criteria["LR"] is not None
    assert v1_ung_criteria["GRA"] is not None
