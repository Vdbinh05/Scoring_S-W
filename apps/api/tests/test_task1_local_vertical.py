"""Phase C3 (`OPS-001`, `BE-12-023`) — Writing Task 1 Opt-In Local Fixture Vertical Slice & Composite Guard Tests."""
from __future__ import annotations

import json
import unicodedata
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentJob, Submission
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.security import sha256_hex
from app.worker import create_worker_from_settings
from pydantic import ValidationError
from tests.conftest import authenticate_client

from packages.contracts.validate import validate_stdlib_schema
from services.providers.base import (
    RawCriterionScore,
    RawEvidenceItem,
    RawExaminerEvaluation,
)
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import execute_blind_writing_scoring
from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION, TASK1_CLEAN_ROOM_RUBRIC
from services.scoring.writing_composite import (
    WritingCompositeEligibilityError,
    analyze_task1_prompt,
    compute_full_writing_composite_from_assessments,
    evaluate_gt_task1_register,
)
from services.worker.runner import AssessmentWorker


def _load_canonical_openapi() -> dict:
    return json.loads((REPO_ROOT / "packages" / "contracts" / "openapi.json").read_text(encoding="utf-8"))


@pytest.mark.integration
async def test_c3_default_gate_keeps_task1_unavailable_rejects_submissions_blocks_worker_and_fails_closed_in_prod(
    tmp_path: Path,
) -> None:
    openapi_doc = _load_canonical_openapi()

    # 1. Default setting is False; prod-like envs reject ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True (OPS-001)
    default_cfg = Settings(APP_ENV="test")
    assert default_cfg.enable_writing_task1_local_vertical is False

    for prod_env in ("production", "staging", "prod"):
        with pytest.raises(ValidationError, match="ENABLE_WRITING_TASK1_LOCAL_VERTICAL"):
            Settings(
                APP_ENV=prod_env,
                COOKIE_SECURE=True,
                DATABASE_URL="postgresql+asyncpg://sw_prod:strong_non_default_secret_pw@127.0.0.1:5432/scoring_sw",
                ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
                ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
            )

    # 2. Default runtime (ENABLE_WRITING_TASK1_LOCAL_VERTICAL=False) keeps Task 1 closed across capabilities, HTTP, and worker
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c3_default_closed.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=False,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            caps_resp = await client.get("/api/v1/capabilities")
            assert caps_resp.status_code == 200
            caps = caps_resp.json()
            validate_stdlib_schema(caps, {"$ref": "#/components/schemas/CapabilitiesResponse"}, openapi_doc)
            t1_cap = next(f for f in caps["features"] if f["id"] == "writing.task1.scoring")
            assert t1_cap["status"] == "unavailable"
            assert t1_cap["modes"] == []

            csrf = await authenticate_client(client, u1["email"], u1["password"])
            sub_resp = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-closed-sub-1"},
                json={
                    "skill": "writing",
                    "task": "task1",
                    "mode": "daily",
                    "prompt": "[synthetic_input; not an accuracy measurement] Write a letter to your landlord.",
                    "answer": "[synthetic_input; not an accuracy measurement] Dear Mr. Minh, I am writing to report a leak.",
                    "consent": {"cloud_text": False},
                },
            )
            assert sub_resp.status_code == 403
            err_doc = sub_resp.json()
            validate_stdlib_schema(err_doc, {"$ref": "#/components/schemas/ErrorEnvelope"}, openapi_doc)
            assert err_doc["error"]["code"] == "feature_unavailable"

        # Worker also fails closed if a task1 job exists while ENABLE_WRITING_TASK1_LOCAL_VERTICAL=False
        now = utc_now()
        sub_id = uuid7_str()
        ass_id = uuid7_str()
        job_id = uuid7_str()
        txt = "[synthetic_input; not an accuracy measurement] Task 1 gated check."
        async with app.state.session_factory() as db, db.begin():
            db.add(
                Submission(
                    id=sub_id,
                    user_id=u1["user_id"],
                    skill="writing",
                    task="task1",
                    mode="daily",
                    prompt=txt,
                    answer=txt,
                    answer_sha256=sha256_hex(txt),
                    answer_code_points=len(txt),
                    consent_cloud_text=False,
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                Assessment(
                    id=ass_id,
                    user_id=u1["user_id"],
                    submission_id=sub_id,
                    is_materialized=False,
                    limitations_json="[]",
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                AssessmentJob(
                    id=job_id,
                    user_id=u1["user_id"],
                    assessment_id=ass_id,
                    state="queued",
                    attempt_count=0,
                    max_attempts=3,
                    reconciled_count=0,
                    created_at=now,
                    updated_at=now,
                )
            )

        worker, w_engine = create_worker_from_settings(cfg)
        try:
            outcome = await worker.process_one(target_job_id=job_id)
            assert outcome.processed is True
            assert outcome.final_state == "failed"
            assert outcome.reason_code == "task_feature_gated"
        finally:
            await w_engine.dispose()
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c3_opt_in_capability_worker_parity_and_mode_cloud_rejection(tmp_path: Path) -> None:
    openapi_doc = _load_canonical_openapi()

    # 1. Opt-in True WITHOUT fixture examiner -> stays unavailable (even if cloud provider key is configured!)
    db_no_fix = f"sqlite+aiosqlite:///{(tmp_path / 'c3_optin_nofixture.db').as_posix()}"
    cfg_no_fix = Settings(
        APP_ENV="test",
        DATABASE_URL=db_no_fix,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        OPENROUTER_API_KEY="sk-or-v1-fake-offline-test-key",
        OPENROUTER_MODEL="google/gemma-4-31b-it:free",
    )
    app_no_fix = create_app(cfg_no_fix)
    try:
        async with app_no_fix.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts_nf = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_no_fix, create_schema_if_sqlite=False)
        }
        u_nf = accounts_nf["learner1@example.invalid"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_no_fix),
            base_url="http://testserver",
        ) as c_nf:
            caps_nf = (await c_nf.get("/api/v1/capabilities")).json()
            validate_stdlib_schema(caps_nf, {"$ref": "#/components/schemas/CapabilitiesResponse"}, openapi_doc)
            t1_nf = next(f for f in caps_nf["features"] if f["id"] == "writing.task1.scoring")
            assert t1_nf["status"] == "unavailable"
            assert t1_nf["modes"] == []

            csrf_nf = await authenticate_client(c_nf, u_nf["email"], u_nf["password"])
            res_nf = await c_nf.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf_nf, "Idempotency-Key": "c3-nofix-1"},
                json={
                    "skill": "writing",
                    "task": "task1",
                    "mode": "daily",
                    "prompt": "[synthetic_input; not an accuracy measurement] Write a letter to a friend.",
                    "answer": "[synthetic_input; not an accuracy measurement] Dear Lan, Thank you for the postcard.",
                    "consent": {"cloud_text": True},
                },
            )
            assert res_nf.status_code == 403
            assert res_nf.json()["error"]["code"] == "feature_unavailable"
    finally:
        await app_no_fix.state.engine.dispose()

    # 2. Opt-in True WITH fixture examiner -> experimental, modes=["daily"]; rejects advanced, mock, and cloud provider_id
    db_opt = f"sqlite+aiosqlite:///{(tmp_path / 'c3_optin_active.db').as_posix()}"
    cfg_opt = Settings(
        APP_ENV="test",
        DATABASE_URL=db_opt,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app_opt = create_app(cfg_opt)
    try:
        async with app_opt.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts_opt = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_opt, create_schema_if_sqlite=False)
        }
        u_opt = accounts_opt["learner1@example.invalid"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_opt),
            base_url="http://testserver",
        ) as c_opt:
            caps_opt = (await c_opt.get("/api/v1/capabilities")).json()
            validate_stdlib_schema(caps_opt, {"$ref": "#/components/schemas/CapabilitiesResponse"}, openapi_doc)
            t1_opt = next(f for f in caps_opt["features"] if f["id"] == "writing.task1.scoring")
            assert t1_opt["status"] == "experimental"
            assert t1_opt["modes"] == ["daily"]

            csrf_opt = await authenticate_client(c_opt, u_opt["email"], u_opt["password"])
            for disallowed_mode in ("advanced", "mock"):
                r_mode = await c_opt.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf_opt, "Idempotency-Key": f"c3-bad-mode-{disallowed_mode}"},
                    json={
                        "skill": "writing",
                        "task": "task1",
                        "mode": disallowed_mode,
                        "prompt": "[synthetic_input; not an accuracy measurement] Write a letter to your manager.",
                        "answer": "[synthetic_input; not an accuracy measurement] Dear Ms. Hoa, I am writing to request training leave.",
                        "consent": {"cloud_text": False},
                    },
                )
                assert r_mode.status_code == 403
                assert r_mode.json()["error"]["code"] == "feature_unavailable"

            for cloud_pid in ("groq", "gemini", "openrouter"):
                r_cloud = await c_opt.post(
                    "/api/v1/submissions",
                    headers={"X-CSRF-Token": csrf_opt, "Idempotency-Key": f"c3-bad-pid-{cloud_pid}"},
                    json={
                        "skill": "writing",
                        "task": "task1",
                        "mode": "daily",
                        "prompt": "[synthetic_input; not an accuracy measurement] Write a letter to your manager.",
                        "answer": "[synthetic_input; not an accuracy measurement] Dear Ms. Hoa, I am writing to request training leave.",
                        "consent": {"cloud_text": True},
                        "provider_id": cloud_pid,
                    },
                )
                assert r_cloud.status_code == 403
                assert r_cloud.json()["error"]["code"] == "provider_not_allowed"
    finally:
        await app_opt.state.engine.dispose()


@pytest.mark.integration
async def test_c3_gt_letter_e2e_persistence_unicode_crlf_quotes_register_refinement_and_disputes(
    tmp_path: Path,
) -> None:
    openapi_doc = _load_canonical_openapi()

    # Clean-room rubric check: TA, CC, LR, GRA present
    assert tuple(c.code for c in TASK1_CLEAN_ROOM_RUBRIC) == ("TA", "CC", "LR", "GRA")

    # Semi-formal letter with an isolated contraction ("I'm") must remain semi_formal (not misclassified as informal)
    gt_prompt = (
        "[synthetic_input; not an accuracy measurement] "
        "You live in an apartment building and would like to organize a quiet weekend book club in the shared lounge. "
        "Write a letter to your building manager, Mr. Nguyen. In your letter:\n"
        "- explain why you want to start the book club\n"
        "- describe when and how the shared lounge would be used\n"
        "- explain how you will keep the space clean and quiet"
    )
    nfd_vi = unicodedata.normalize("NFD", "nhà chung cư yên tĩnh")
    gt_answer = (
        f"[synthetic_input; not an accuracy measurement]\r\n"
        f"Dear Mr. Nguyen,\r\n"
        f"I'm writing to request permission to host a quiet weekend book club 📚 in our ground-floor shared lounge ({nfd_vi}). "
        f"Several residents enjoy reading contemporary history and would welcome a structured discussion group close to home.\r\n"
        f"We plan to meet every Saturday morning between nine and eleven o'clock with no more than ten neighbours attending. "
        f"No amplified music or catering equipment will be brought into the shared lounge during our two-hour session.\r\n"
        f"After every meeting, our volunteer coordinator will stack the chairs neatly, wipe the tables, and ensure all residents "
        f"leave quietly before midday so other families are never disturbed.\r\n"
        f"Yours sincerely,\r\n"
        f"Minh Tran"
    )

    prompt_analysis = analyze_task1_prompt(gt_prompt)
    assert prompt_analysis.subtype == "gt_letter"
    assert prompt_analysis.expected_register == "semi_formal"

    reg = evaluate_gt_task1_register(answer=gt_answer, expected_register="semi_formal")
    assert reg.detected_register == "semi_formal"
    assert reg.matches_expected is True

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c3_gt_e2e.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, u1["email"], u1["password"])
            sub_res = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-gt-sub-1"},
                json={
                    "skill": "writing",
                    "task": "task1",
                    "mode": "daily",
                    "prompt": gt_prompt,
                    "answer": gt_answer,
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
            assert sub_res.status_code == 201, sub_res.text
            sub_body = sub_res.json()
            validate_stdlib_schema(sub_body, {"$ref": "#/components/schemas/CreateSubmissionResponse"}, openapi_doc)
            sub_id = sub_body["submission_id"]

            ass_res = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-gt-ass-1"},
                json={"submission_id": sub_id},
            )
            assert ass_res.status_code == 202, ass_res.text
            ass_body = ass_res.json()
            validate_stdlib_schema(ass_body, {"$ref": "#/components/schemas/CreateAssessmentResponse"}, openapi_doc)
            ass_id = ass_body["assessment_id"]
            job_id = ass_body["job_id"]

            worker = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=app.state.examiner_resolver,
            )
            step = await worker.process_one(target_job_id=job_id)
            assert step.processed is True
            assert step.final_state == "succeeded"

            job_res = await client.get(f"/api/v1/jobs/{job_id}")
            assert job_res.status_code == 200
            job_doc = job_res.json()
            validate_stdlib_schema(job_doc, {"$ref": "#/components/schemas/JobStatusResponse"}, openapi_doc)
            assert job_doc["state"] == "succeeded"

            mat_res = await client.get(f"/api/v1/assessments/{ass_id}")
            assert mat_res.status_code == 200
            mat_doc = mat_res.json()
            validate_stdlib_schema(mat_doc, {"$ref": "#/components/schemas/AssessmentResponse"}, openapi_doc)

            assert mat_doc["quality"] == "provisional"
            assert mat_doc["versions"]["calibration"] is None
            assert mat_doc["overall_estimate"] is not None and mat_doc["overall_estimate"] >= 1.0
            assert [c["code"] for c in mat_doc["criteria"]] == ["TA", "CC", "LR", "GRA"]
            assert all(c["band"] is not None and c["rationale_vi"] for c in mat_doc["criteria"])
            assert len(mat_doc["evidence"]) >= 1
            for ev in mat_doc["evidence"]:
                assert ev["criterion"] in {"TA", "CC", "LR", "GRA"}
                assert gt_answer[ev["start"] : ev["end"]] == ev["quote"]

            lim_codes = {item["code"] for item in mat_doc["limitations"]}
            assert "single_task_scope_only" in lim_codes
            assert "deterministic_fixture_examiner" in lim_codes

            # Dispute intake accepts TA on Task 1 and rejects Task 2 TR with 422 invalid_dispute_criterion
            disp_ok = await client.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-gt-disp-ok"},
                json={
                    "criterion": "TA",
                    "reason": "bullet_coverage_disagreement",
                    "description": "All three requested bullet points were addressed clearly.",
                    "evidence_id": mat_doc["evidence"][0]["id"],
                    "reference_kind": "self_report",
                    "reported_band": 7.5,
                },
            )
            assert disp_ok.status_code == 201, disp_ok.text
            validate_stdlib_schema(disp_ok.json(), {"$ref": "#/components/schemas/CreateDisputeResponse"}, openapi_doc)

            disp_bad = await client.post(
                f"/api/v1/assessments/{ass_id}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-gt-disp-bad-tr"},
                json={
                    "criterion": "TR",
                    "reason": "wrong_task_criterion",
                    "description": "TR belongs to Writing Task 2, not Task 1.",
                    "reference_kind": "observable_error",
                },
            )
            assert disp_bad.status_code == 422
            assert disp_bad.json()["error"]["code"] == "invalid_dispute_criterion"
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c3_academic_task1_missing_visual_fails_closed_incomplete_vs_grounded_data_scores_all_four_criteria(
    tmp_path: Path,
) -> None:
    openapi_doc = _load_canonical_openapi()

    ungrounded_prompt = (
        "[synthetic_input; not an accuracy measurement] "
        "You should spend about 20 minutes on this task. "
        "The bar chart below shows urban household recycling rates in three coastal cities between 2015 and 2025. "
        "Summarise the information by selecting and reporting the main features, and make comparisons where relevant. "
        "Write at least 150 words."
    )
    ungrounded_answer = (
        "[synthetic_input; not an accuracy measurement]\n"
        "The bar chart compares the proportion of municipal waste recycled by households across three coastal cities "
        "over a ten-year period. Overall, recycling participation rose steadily in Harborview and Seacliff, whereas "
        "Portside remained comparatively static throughout the decade.\n"
        "At the start of the period, Harborview recorded a moderate recycling share before climbing sharply in the "
        "second half of the timeframe due to expanded kerbside collection. Seacliff followed a similar upward trajectory, "
        "narrowing the gap by the final year, while Portside lagged behind both municipalities."
    )

    grounded_prompt = (
        "[synthetic_input; not an accuracy measurement] "
        "The table below compares household solar adoption (%) across three regions in 2018, 2021, and 2024. "
        "Grounded source data:\n"
        "| Region | 2018 | 2021 | 2024 |\n"
        "| North Coast | 12% | 24% | 39% |\n"
        "| Central Valley | 18% | 29% | 44% |\n"
        "| Highland Basin | 7% | 9% | 14% |\n"
        "Summarise the information by selecting and reporting the main features, and make comparisons where relevant."
    )
    grounded_answer = (
        "[synthetic_input; not an accuracy measurement]\n"
        "The table illustrates the percentage of households using rooftop solar panels in North Coast, Central Valley, "
        "and Highland Basin in 2018, 2021, and 2024. Overall, solar uptake expanded in every region, with Central Valley "
        "maintaining the highest share while North Coast achieved the fastest relative growth.\n"
        "In 2018, Central Valley led at 18%, ahead of North Coast at 12% and Highland Basin at 7%. By 2021, Central Valley "
        "had risen to 29% and North Coast had doubled to 24%, before reaching 44% and 39% respectively in 2024. "
        "In contrast, Highland Basin grew far more modestly across the six-year span, finishing at just 14% in 2024."
    )

    a_ungrounded = analyze_task1_prompt(ungrounded_prompt)
    assert a_ungrounded.subtype == "academic_report"
    assert a_ungrounded.references_external_visual is True
    assert a_ungrounded.has_grounded_source_context is False

    a_grounded = analyze_task1_prompt(grounded_prompt)
    assert a_grounded.subtype == "academic_report"
    assert a_grounded.has_grounded_source_context is True

    # Authoritative engine guard: even if a scripted examiner tries to emit TA=7.5 on an ungrounded chart prompt,
    # engine MUST withhold TA=None, quality="incomplete", overall_estimate=None, and strip TA evidence!
    scripted_ex = DeterministicFixtureExaminer(
        scripted_responses=[
            RawExaminerEvaluation(
                model_id="deterministic-synthetic-stub-v1",
                criteria=[
                    RawCriterionScore(code="TA", band=Decimal("7.5"), rationale="Fake chart accuracy claim."),
                    RawCriterionScore(code="CC", band=Decimal("6.5"), rationale="Coherent paragraphing."),
                    RawCriterionScore(code="LR", band=Decimal("6.5"), rationale="Clear comparison lexis."),
                    RawCriterionScore(code="GRA", band=Decimal("6.5"), rationale="Controlled complex clauses."),
                ],
                evidence=[
                    RawEvidenceItem(
                        id="ev-ta-1",
                        criterion="TA",
                        quote="Overall, recycling participation rose steadily",
                        start=ungrounded_answer.index("Overall, recycling participation rose steadily"),
                        end=ungrounded_answer.index("Overall, recycling participation rose steadily")
                        + len("Overall, recycling participation rose steadily"),
                        comment="TA quote",
                    ),
                    RawEvidenceItem(
                        id="ev-cc-1",
                        criterion="CC",
                        quote="whereas Portside remained comparatively static",
                        start=ungrounded_answer.index("whereas Portside remained comparatively static"),
                        end=ungrounded_answer.index("whereas Portside remained comparatively static")
                        + len("whereas Portside remained comparatively static"),
                        comment="CC quote",
                    ),
                ],
            )
        ]
    )
    guarded_res = await execute_blind_writing_scoring(
        task="task1",
        prompt=ungrounded_prompt,
        answer=ungrounded_answer,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=scripted_ex,
    )
    assert guarded_res.quality == "incomplete"
    assert guarded_res.overall_estimate is None
    ta_crit = next(c for c in guarded_res.criteria if c.code == "TA")
    assert ta_crit.band is None
    assert all(ev.criterion != "TA" for ev in guarded_res.evidence)
    guarded_lim_codes = {lim.code for lim in guarded_res.limitations}
    assert {"single_task_scope_only", "task1_visual_context_missing", "missing_visual_source_cannot_verify_chart_data"}.issubset(
        guarded_lim_codes
    )

    # Full HTTP + Worker E2E verification for both ungrounded (incomplete) and grounded (provisional) Academic Task 1
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c3_academic_e2e.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]
        worker = AssessmentWorker(
            session_factory=app.state.session_factory,
            examiner_resolver=app.state.examiner_resolver,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, u1["email"], u1["password"])

            # Run 1: Ungrounded Academic Task 1 -> incomplete, overall_estimate=null, TA.band=null
            s1 = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-acad-ungrounded-sub"},
                json={
                    "skill": "writing",
                    "task": "task1",
                    "mode": "daily",
                    "prompt": ungrounded_prompt,
                    "answer": ungrounded_answer,
                    "consent": {"cloud_text": False},
                    "locale": "en",
                },
            )
            assert s1.status_code == 201
            a1 = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-acad-ungrounded-ass"},
                json={"submission_id": s1.json()["submission_id"]},
            )
            assert a1.status_code == 202
            out1 = await worker.process_one(target_job_id=a1.json()["job_id"])
            assert out1.final_state == "succeeded"

            doc1 = (await client.get(f"/api/v1/assessments/{a1.json()['assessment_id']}")).json()
            validate_stdlib_schema(doc1, {"$ref": "#/components/schemas/AssessmentResponse"}, openapi_doc)
            assert doc1["quality"] == "incomplete"
            assert doc1["overall_estimate"] is None
            by_code_1 = {c["code"]: c for c in doc1["criteria"]}
            assert list(by_code_1.keys()) == ["TA", "CC", "LR", "GRA"]
            assert by_code_1["TA"]["band"] is None
            assert all(by_code_1[k]["band"] is not None for k in ("CC", "LR", "GRA"))
            assert all(ev["criterion"] != "TA" for ev in doc1["evidence"])
            for ev in doc1["evidence"]:
                assert ungrounded_answer[ev["start"] : ev["end"]] == ev["quote"]
            lims1 = {item["code"] for item in doc1["limitations"]}
            assert "single_task_scope_only" in lims1
            assert "task1_visual_context_missing" in lims1
            assert "missing_visual_source_cannot_verify_chart_data" in lims1

            # Run 2: Grounded Academic Task 1 -> provisional, TA/CC/LR/GRA all scored + verified quotes
            s2 = await client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-acad-grounded-sub"},
                json={
                    "skill": "writing",
                    "task": "task1",
                    "mode": "daily",
                    "prompt": grounded_prompt,
                    "answer": grounded_answer,
                    "consent": {"cloud_text": False},
                    "locale": "en",
                },
            )
            assert s2.status_code == 201
            a2 = await client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c3-acad-grounded-ass"},
                json={"submission_id": s2.json()["submission_id"]},
            )
            assert a2.status_code == 202
            out2 = await worker.process_one(target_job_id=a2.json()["job_id"])
            assert out2.final_state == "succeeded"

            doc2 = (await client.get(f"/api/v1/assessments/{a2.json()['assessment_id']}")).json()
            validate_stdlib_schema(doc2, {"$ref": "#/components/schemas/AssessmentResponse"}, openapi_doc)
            assert doc2["quality"] == "provisional"
            assert doc2["overall_estimate"] is not None and doc2["overall_estimate"] >= 6.0
            by_code_2 = {c["code"]: c for c in doc2["criteria"]}
            assert list(by_code_2.keys()) == ["TA", "CC", "LR", "GRA"]
            assert all(by_code_2[k]["band"] is not None for k in ("TA", "CC", "LR", "GRA"))
            assert any(ev["criterion"] == "TA" for ev in doc2["evidence"])
            for ev in doc2["evidence"]:
                assert grounded_answer[ev["start"] : ev["end"]] == ev["quote"]
    finally:
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_c3_task1_span_only_immutable_repair_and_full_writing_1_to_2_composite_guard() -> None:
    gt_prompt = (
        "[synthetic_input; not an accuracy measurement] "
        "Write a letter to a friend inviting them to a weekend hiking trip and explaining what equipment to bring."
    )
    gt_answer = (
        "[synthetic_input; not an accuracy measurement]\n"
        "Dear Alex,\n"
        "I hope your exams went smoothly last week! Next Saturday I am heading up to Pine Ridge for an overnight hike "
        "and would love for you to join me. Please pack sturdy waterproof boots and a warm fleece jacket because "
        "mountain temperatures drop quickly after sunset.\n"
        "Warm wishes,\n"
        "Minh"
    )
    valid_quote = "Please pack sturdy waterproof boots and a warm fleece jacket"
    q_start = gt_answer.index(valid_quote)
    q_end = q_start + len(valid_quote)

    # 1. Valid span-only repair on Task 1 succeeds without mutating TA/CC/LR/GRA bands
    pass1_bad_span = RawExaminerEvaluation(
        model_id="deterministic-synthetic-stub-v1",
        criteria=[
            RawCriterionScore(code="TA", band=Decimal("6.5"), rationale="Covers invitation and gear advice."),
            RawCriterionScore(code="CC", band=Decimal("6.5"), rationale="Clear friendly progression."),
            RawCriterionScore(code="LR", band=Decimal("6.5"), rationale="Natural outdoor collocations."),
            RawCriterionScore(code="GRA", band=Decimal("6.5"), rationale="Accurate clause variety."),
        ],
        evidence=[
            RawEvidenceItem(
                id="ev-ta-1",
                criterion="TA",
                quote="nonexistent paraphrased quote",
                start=0,
                end=10,
                comment="Equipment advice",
            )
        ],
    )
    pass2_repaired = RawExaminerEvaluation(
        model_id="deterministic-synthetic-stub-v1",
        criteria=[],
        evidence=[
            RawEvidenceItem(
                id="ev-ta-1",
                criterion="TA",
                quote=valid_quote,
                start=q_start,
                end=q_end,
                comment=None,
            )
        ],
    )
    repaired_res = await execute_blind_writing_scoring(
        task="task1",
        prompt=gt_prompt,
        answer=gt_answer,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=DeterministicFixtureExaminer(scripted_responses=[pass1_bad_span, pass2_repaired]),
    )
    assert repaired_res.quality == "provisional"
    assert repaired_res.overall_estimate == Decimal("6.5")
    assert len(repaired_res.evidence) == 1
    assert repaired_res.evidence[0].quote == valid_quote
    assert repaired_res.evidence[0].comment == "Equipment advice"

    # 2. Repair attempting to drift TA band on Task 1 fails closed to needs_human_review (`score_drift_on_repair`)
    pass2_drifted_band = RawExaminerEvaluation(
        model_id="deterministic-synthetic-stub-v1",
        criteria=[
            RawCriterionScore(code="TA", band=Decimal("8.0"), rationale="Covers invitation and gear advice."),
            RawCriterionScore(code="CC", band=Decimal("6.5"), rationale="Clear friendly progression."),
            RawCriterionScore(code="LR", band=Decimal("6.5"), rationale="Natural outdoor collocations."),
            RawCriterionScore(code="GRA", band=Decimal("6.5"), rationale="Accurate clause variety."),
        ],
        evidence=[
            RawEvidenceItem(
                id="ev-ta-1",
                criterion="TA",
                quote=valid_quote,
                start=q_start,
                end=q_end,
            )
        ],
    )
    drift_res = await execute_blind_writing_scoring(
        task="task1",
        prompt=gt_prompt,
        answer=gt_answer,
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=DeterministicFixtureExaminer(scripted_responses=[pass1_bad_span, pass2_drifted_band]),
    )
    assert drift_res.quality == "needs_human_review"
    assert drift_res.overall_estimate is None
    assert [c.code for c in drift_res.criteria] == ["TA", "CC", "LR", "GRA"]
    assert all(c.band is None for c in drift_res.criteria)
    assert any(lim.code == "score_drift_on_repair" for lim in drift_res.limitations)

    # 3. Full Writing 1:2 Composite Guard from Materialized Assessments
    t2_res = await execute_blind_writing_scoring(
        task="task2",
        prompt="[synthetic_input; not an accuracy measurement] Some argue public libraries remain vital while others prefer digital archives. Discuss both views and give your opinion.",
        answer=(
            "[synthetic_input; not an accuracy measurement] Public libraries and digital repositories both serve modern learners. "
            "While online databases offer instant remote searchability, physical community libraries provide equitable study spaces, "
            "curated literacy workshops, and broadband access for households without private devices. Therefore, municipal governments "
            "should integrate digital catalogues into physical library branches rather than closing local reading rooms."
        ),
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=DeterministicFixtureExaminer(
            scripted_responses=[
                RawExaminerEvaluation(
                    model_id="deterministic-synthetic-stub-v1",
                    criteria=[
                        RawCriterionScore(code="TR", band=Decimal("7.0"), rationale="Addresses both views."),
                        RawCriterionScore(code="CC", band=Decimal("7.0"), rationale="Cohesive structure."),
                        RawCriterionScore(code="LR", band=Decimal("7.0"), rationale="Precise vocabulary."),
                        RawCriterionScore(code="GRA", band=Decimal("7.0"), rationale="Accurate complex grammar."),
                    ],
                    evidence=[
                        RawEvidenceItem(
                            id="ev-tr-1",
                            criterion="TR",
                            quote="Public libraries and digital repositories both serve modern learners.",
                            start=47,
                            end=116,
                        )
                    ],
                )
            ]
        ),
    )
    assert t2_res.overall_estimate == Decimal("7.0")

    # T1=6.5, T2=7.0 -> (6.5 + 14.0)/3 = 6.833... -> 7.0
    valid_comp = compute_full_writing_composite_from_assessments(
        task1_assessment=repaired_res,
        task2_assessment=t2_res,
        strict=True,
    )
    assert valid_comp.task1_band == Decimal("6.5")
    assert valid_comp.task2_band == Decimal("7.0")
    assert valid_comp.writing_band_estimate == Decimal("7.0")
    assert valid_comp.is_four_skill_ielts_overall is False

    # Task 2 alone (missing Task 1) -> None when strict=False, raises WritingCompositeEligibilityError when strict=True
    assert (
        compute_full_writing_composite_from_assessments(
            task1_assessment=None,
            task2_assessment=t2_res,
            strict=False,
        ).writing_band_estimate
        is None
    )
    with pytest.raises(WritingCompositeEligibilityError):
        compute_full_writing_composite_from_assessments(
            task1_assessment=None,
            task2_assessment=t2_res,
            strict=True,
        )

    # Incomplete or needs_human_review Task 1 component -> rejected
    assert (
        compute_full_writing_composite_from_assessments(
            task1_assessment=drift_res,
            task2_assessment=t2_res,
            strict=False,
        ).writing_band_estimate
        is None
    )
    with pytest.raises(WritingCompositeEligibilityError):
        compute_full_writing_composite_from_assessments(
            task1_assessment=drift_res,
            task2_assessment=t2_res,
            strict=True,
        )

    # Passing Task 2 as Task 1 (wrong criteria TR instead of TA) -> rejected
    with pytest.raises(WritingCompositeEligibilityError):
        compute_full_writing_composite_from_assessments(
            task1_assessment=t2_res,
            task2_assessment=t2_res,
            strict=True,
        )

    # Rubric / protocol mismatch -> rejected
    mismatched_t2 = type(t2_res)(
        quality=t2_res.quality,
        overall_estimate=t2_res.overall_estimate,
        criteria=t2_res.criteria,
        evidence=t2_res.evidence,
        limitations=t2_res.limitations,
        version_rubric="sw-rubric-v0-legacy",
        version_protocol=PROTOCOL_VERSION,
        version_model=t2_res.version_model,
        version_calibration=None,
    )
    assert RUBRIC_VERSION != mismatched_t2.version_rubric
    with pytest.raises(WritingCompositeEligibilityError):
        compute_full_writing_composite_from_assessments(
            task1_assessment=repaired_res,
            task2_assessment=mismatched_t2,
            strict=True,
        )


@pytest.mark.unit
async def test_chal_12_c3_01_ungrounded_academic_visual_with_prompt_unit_mentions_fails_closed_incomplete() -> None:
    """CHAL-12-C3-01: Academic Task 1 prompts referencing an external visual (`bar chart`, `pie chart`,
    `map`, etc.) without `visual_asset_id` must NOT treat bare unit mentions in the prompt description
    (e.g. `40 hours` + `$50,000`, or `5 km` + `20 thousand`) as grounded chart data, and must fail
    closed to `quality='incomplete'`, `overall_estimate=None`, `TA.band=None`.
    """
    ungrounded_prompts = [
        (
            "[synthetic_input; not an accuracy measurement] "
            "You should spend about 20 minutes on this task. "
            "The bar chart below shows the percentage of employees working more than 40 hours per week in three countries, "
            "and the pie chart compares the proportion earning over $50,000 per year between 2015 and 2025. "
            "Summarise the information by selecting and reporting the main features, and make comparisons where relevant. "
            "Write at least 150 words."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "The map below shows planned transit-oriented housing within 5 km of the central station for 20 thousand residents. "
            "Summarise the main changes and make comparisons where relevant."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "The line graph below shows commuters travelling 40 km daily and spending $50 weekly. Source data: unavailable."
        ),
    ]
    sample_essay = (
        "[synthetic_input; not an accuracy measurement]\n"
        "The visual compares employee working hours and annual earnings across three economies over a ten-year span. "
        "Overall, overtime hours declined steadily in two countries whereas higher-income brackets expanded across all three.\n"
        "At the start of the period, Country A recorded the highest proportion of staff working long hours while Country B "
        "and Country C reported markedly lower shares."
    )

    for p in ungrounded_prompts:
        analysis = analyze_task1_prompt(p)
        assert analysis.subtype == "academic_report"
        assert analysis.references_external_visual is True
        assert analysis.has_grounded_source_context is False, f"False positive grounded detection on: {p}"

        ev = await execute_blind_writing_scoring(
            task="task1",
            prompt=p,
            answer=sample_essay,
            mode="daily",
            locale="en",
            consent_cloud_text=False,
            primary_examiner=DeterministicFixtureExaminer(),
        )
        assert ev.quality == "incomplete"
        assert ev.overall_estimate is None
        ta = next(c for c in ev.criteria if c.code == "TA")
        assert ta.band is None
        assert all(item.criterion != "TA" for item in ev.evidence)

    # Explicit grounded structures on Academic visuals still qualify as grounded
    for grounded_p in (
        "The bar chart below shows solar uptake. North=18, Central=29, South=44.",
        "The diagram below shows cocoa processing: Harvesting -> Fermentation -> Drying -> Roasting.",
        "The diagram below illustrates water treatment:\n1. Intake screening\n2. Sand filtration\n3. Chlorination",
        "The pie chart below shows commute modes. Grounded source data: Rail 45%, Bus 35%, Cycle 20%.",
    ):
        assert analyze_task1_prompt(grounded_p).has_grounded_source_context is True


@pytest.mark.unit
async def test_chal_12_p2_c3_01_gt_letters_mentioning_everyday_table_map_figure_plan_picture_score_as_gt_letter() -> None:
    """CHAL-12-P2-C3-01: General Training Task 1 prompts with explicit letter/email instructions
    (`Write a letter`, `In your letter`, `Begin your letter`, `Write an email`, `In your email`)
    must NOT be misclassified as ungrounded Academic charts when everyday nouns like `table`, `map`,
    `figure`, `plans`, or `picture` appear in the scenario.
    """
    gt_prompts = [
        (
            "[synthetic_input; not an accuracy measurement] "
            "You recently had dinner at a local restaurant and accidentally left your jacket under your table. "
            "Write a letter to the restaurant manager. In your letter:\n"
            "- describe the jacket you left behind\n"
            "- explain where your table was located in the dining room\n"
            "- say what you would like the manager to do"
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "You are organizing a charity walk and noticed the visitor map and attendance figure on the brochure are outdated. "
            "Write an email to your colleague. In your email, explain what needs to be updated before Friday."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "You saw a picture in a local newspaper about roadworks affecting your holiday travel plans. "
            "Write a letter to the city council. Begin your letter as follows: Dear Sir or Madam,"
        ),
    ]
    gt_answer = (
        "[synthetic_input; not an accuracy measurement]\n"
        "Dear Sir or Madam,\n"
        "I am writing regarding my recent visit to your dining room on Tuesday evening, when I inadvertently left "
        "my navy wool jacket beneath the corner window table near the entrance. Could you please check your lost "
        "property cupboard and contact me so that I may arrange collection this week?\n"
        "Yours faithfully,\n"
        "Minh Tran"
    )

    for gp in gt_prompts:
        analysis = analyze_task1_prompt(gp)
        assert analysis.subtype == "gt_letter", f"Expected gt_letter on: {gp}"
        assert analysis.references_external_visual is False
        assert analysis.has_grounded_source_context is True
        assert analysis.visual_guard is None

        scored = await execute_blind_writing_scoring(
            task="task1",
            prompt=gp,
            answer=gt_answer,
            mode="daily",
            locale="en",
            consent_cloud_text=False,
            primary_examiner=DeterministicFixtureExaminer(),
        )
        assert scored.quality == "provisional"
        assert scored.overall_estimate is not None
        ta = next(c for c in scored.criteria if c.code == "TA")
        assert ta.band is not None

    # Hybrid/adversarial prompt containing explicit Academic data-visual phrasing MUST still fail closed as academic_report
    hybrid_academic = (
        "[synthetic_input; not an accuracy measurement] "
        "Write a letter about the bar chart below. "
        "Summarise the information by selecting and reporting the main features, and make comparisons where relevant."
    )
    hybrid_analysis = analyze_task1_prompt(hybrid_academic)
    assert hybrid_analysis.subtype == "academic_report"
    assert hybrid_analysis.has_grounded_source_context is False


@pytest.mark.unit
async def test_chal_12_p2_c3_02_ungrounded_academic_floor_plans_pictures_illustrations_process_with_prose_units_fail_closed() -> None:
    """CHAL-12-P2-C3-02: Academic Task 1 prompts referencing `floor plans illustrate...`, `site plan`,
    `pictures`, `illustrations`, or `process` without `visual_asset_id` or an explicit grounded data
    structure must fail closed (`has_grounded_source_context=False`, `quality='incomplete'`, `TA.band=None`)
    even when `>= 2` prose numbers with units appear in the prompt text.
    """
    ungrounded_prompts = [
        (
            "[synthetic_input; not an accuracy measurement] "
            "The two floor plans illustrate a public conference centre in 2010 (hosting 3 hours of daily seminars) "
            "and after a $5 million redevelopment in 2025. "
            "Summarise the information by selecting and reporting the main features, and make comparisons where relevant."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "The two pictures compare a coastal harbour in 1995 handling 2 tonnes of daily catch across 5 km of quay "
            "with its redeveloped marina today."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "The illustrations depict the industrial process used to recycle 500 kg of glass bottles over 24 hours."
        ),
        (
            "[synthetic_input; not an accuracy measurement] "
            "The site plan below shows a regional college campus serving 15 thousand students across 400 m2 of labs."
        ),
    ]
    sample_essay = (
        "[synthetic_input; not an accuracy measurement]\n"
        "The visual illustrates the layout and operational redevelopment of the public facility across the two periods. "
        "Overall, seminar capacity expanded markedly while pedestrian access was reorganized around a central concourse.\n"
        "Previously, smaller meeting rooms occupied the western wing, whereas the redeveloped layout consolidates them."
    )

    for up in ungrounded_prompts:
        analysis = analyze_task1_prompt(up)
        assert analysis.subtype == "academic_report"
        assert analysis.references_external_visual is True
        assert analysis.has_grounded_source_context is False, f"Ungrounded bypass on: {up}"

        scored = await execute_blind_writing_scoring(
            task="task1",
            prompt=up,
            answer=sample_essay,
            mode="daily",
            locale="en",
            consent_cloud_text=False,
            primary_examiner=DeterministicFixtureExaminer(),
        )
        assert scored.quality == "incomplete"
        assert scored.overall_estimate is None
        ta = next(c for c in scored.criteria if c.code == "TA")
        assert ta.band is None
        assert all(item.criterion != "TA" for item in scored.evidence)
