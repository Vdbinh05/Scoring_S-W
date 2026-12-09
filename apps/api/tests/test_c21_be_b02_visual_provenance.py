"""Campaign 21-LQ T07 (`C20-BE-B02` P1) regression tests for Academic Task 1 stimulus provenance.

Verifies:
1. Blank PNG + unrelated caller-supplied `structured_visual_context` (unbound to the uploaded asset
   SHA-256 or mismatched hash/kind) MUST NOT become `grounded`, MUST report `verified_facts_count == 0`,
   and MUST withhold `TA=None` and `overall_estimate=None` (`quality="incomplete"`).
2. Hash-derived / synthetic `DeterministicVisualFixtureExtractor` facts MUST remain explicitly labeled
   synthetic/unverified (`grounding_status="unverified_incomplete"`, `verified_facts_count == 0`,
   `TA=None`, `overall_estimate=None`) and NEVER counted as verified facts yielding provisional TA.
3. Positive controls:
   - Registered authorized stimulus (`approved_dataset`) yields `grounded`, `verified_facts_count >= 1`,
     and non-null provisional `TA` / `overall_estimate`.
   - `private_upload` with `structured_visual_context` cryptographically bound to the exact verified
     uploaded asset SHA-256 + matching `stimulus_kind` yields `grounded`, `verified_facts_count >= 1`,
     and non-null provisional `TA` / `overall_estimate`.
   - Real (non-fixture) cloud multimodal vision extractor (`MockTransport`, `consent_cloud_image=True`)
     yields `grounded`, `verified_facts_count >= 1`, and non-null provisional `TA` / `overall_estimate`.
4. Legacy v1 entrypoint (`execute_blind_task1_scoring`) remains unchanged.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import WritingVisualAsset
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.schemas_v2 import StructuredVisualContextDTO
from app.worker import create_worker_from_settings

from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.engine import execute_blind_task1_scoring
from services.scoring.visual_grounding import (
    APPROVED_VISUAL_STIMULI,
    FIXTURE_VISION_PROVENANCE,
    DeterministicVisualFixtureExtractor,
    GroqVisionExtractor,
    resolve_writing_visual_grounding,
)
from services.storage.image_guards import (
    inspect_and_validate_image_bytes,
    store_private_visual_bytes,
    synthesize_minimal_png,
)

SYNTH = "synthetic_input; not an accuracy measurement"
ORIGIN = "http://127.0.0.1:3000"


def _csrf_headers(csrf: str) -> dict[str, str]:
    return {
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(uuid.uuid4()),
        "Origin": ORIGIN,
    }


async def _submit_and_score_v2(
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


@pytest.mark.integration
async def test_c21_be_b02_blank_png_unrelated_structured_context_and_fixture_extractor_not_verified(
    tmp_path: Path,
) -> None:
    """C20-BE-B02 P1:
    - Blank PNG + unrelated caller-supplied `structured_visual_context` MUST NOT become grounded
      or produce verified facts / non-null TA / overall.
    - Blank PNG + `DeterministicVisualFixtureExtractor` hash-derived synthetic facts MUST stay
      unverified (`verified_facts_count == 0`, `TA=None`, `overall_estimate=None`) with synthetic
      provenance preserved.
    - Positive controls: registered `approved_dataset` AND exact-hash-bound `structured_visual_context`
      DO yield grounded provisional TA/overall.
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_be_b02.sqlite3').as_posix()}"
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
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        learner = next(u for u in users if u["email"] == "learner1@example.invalid")

        approved_id, approved_ctx = next(iter(APPROVED_VISUAL_STIMULI.items()))
        sample_answer = (
            f"[{SYNTH}] Overall, the chart shows clear trends across regions. "
            f"{approved_ctx.facts[0]} "
            "Clear paragraph cohesion and grammatical accuracy are demonstrated throughout."
        )
        blank_png = synthesize_minimal_png(32, 32)
        png_meta = inspect_and_validate_image_bytes(blank_png, "image/png")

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

            up = await client.post(
                "/api/v2/writing/visual-assets",
                files={"file": ("blank-synthetic.png", blank_png, "image/png")},
                data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
                headers=_csrf_headers(csrf),
            )
            assert up.status_code == 201, up.text
            visual_id = up.json()["visual_asset_id"]
            assert up.json()["sha256"] == png_meta.sha256

            # 1. Blank PNG + unrelated caller-supplied structured_visual_context -> unverified_incomplete, TA=None, overall=None
            unrelated_ctx = {
                "stimulus_kind": "bar_chart",
                "title": "Unrelated source table not bound to uploaded image",
                "facts": ["Transit Alpha counted 20 commuters in 2020 and 80 commuters in 2024."],
                "source_provenance": SYNTH,
            }
            res_unrelated = await _submit_and_score_v2(
                client,
                worker,
                csrf,
                {
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": visual_id,
                    "structured_visual_context": unrelated_ctx,
                    "prompt": f"[{SYNTH}] Summarise the uploaded bar chart.",
                    "answer": sample_answer,
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            vg_unrel = res_unrelated["visual_grounding"]
            assert vg_unrel["grounding_status"] == "unverified_incomplete", vg_unrel
            assert vg_unrel["verified_facts_count"] == 0, vg_unrel
            crit_unrel = {c["code"]: c["band"] for c in res_unrelated["criteria"]}
            assert res_unrelated["quality"] == "incomplete", res_unrelated
            assert res_unrelated["overall_estimate"] is None, res_unrelated
            assert crit_unrel["TA"] is None, crit_unrel
            assert crit_unrel["CC"] is not None
            assert crit_unrel["LR"] is not None
            assert crit_unrel["GRA"] is not None

            # 2. Blank PNG + DeterministicVisualFixtureExtractor -> synthetic/unverified, 0 verified facts, TA=None, overall=None
            res_fixture = await _submit_and_score_v2(
                client,
                worker,
                csrf,
                {
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": visual_id,
                    "prompt": f"[{SYNTH}] Summarise the uploaded bar chart.",
                    "answer": sample_answer,
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            vg_fix = res_fixture["visual_grounding"]
            assert vg_fix["grounding_status"] == "unverified_incomplete", vg_fix
            assert vg_fix["verified_facts_count"] == 0, vg_fix
            assert vg_fix["extraction_provenance"] == FIXTURE_VISION_PROVENANCE
            crit_fix = {c["code"]: c["band"] for c in res_fixture["criteria"]}
            assert res_fixture["quality"] == "incomplete", res_fixture
            assert res_fixture["overall_estimate"] is None, res_fixture
            assert crit_fix["TA"] is None, crit_fix
            assert crit_fix["CC"] is not None
            assert crit_fix["LR"] is not None
            assert crit_fix["GRA"] is not None

            # 3a. Positive control: exact uploaded asset SHA-256 bound structured context -> grounded provisional TA/overall
            bound_ctx = {
                "stimulus_kind": "bar_chart",
                "title": "Verified Asset-Bound Bar Chart",
                "facts": ["Region X rose from 20% in 2020 to 45% in 2024."],
                "source_provenance": f"asset_sha256:{png_meta.sha256}; {SYNTH}",
            }
            res_bound = await _submit_and_score_v2(
                client,
                worker,
                csrf,
                {
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": visual_id,
                    "structured_visual_context": bound_ctx,
                    "prompt": f"[{SYNTH}] Summarise the uploaded bar chart.",
                    "answer": sample_answer,
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            vg_bound = res_bound["visual_grounding"]
            assert vg_bound["grounding_status"] == "grounded", vg_bound
            assert vg_bound["verified_facts_count"] == 1, vg_bound
            crit_bound = {c["code"]: c["band"] for c in res_bound["criteria"]}
            assert res_bound["quality"] == "provisional"
            assert res_bound["overall_estimate"] is not None
            assert crit_bound["TA"] is not None

            # 3b. Positive control: registered authorized approved_dataset -> grounded provisional TA/overall
            res_approved = await _submit_and_score_v2(
                client,
                worker,
                csrf,
                {
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "stimulus_source": "approved_dataset",
                    "approved_stimulus_id": approved_id,
                    "prompt": f"[{SYNTH}] Summarise the registered bar chart.",
                    "answer": sample_answer,
                    "consent": {"cloud_text": False, "cloud_image": False},
                },
            )
            vg_app = res_approved["visual_grounding"]
            assert vg_app["grounding_status"] == "grounded"
            assert vg_app["verified_facts_count"] == len(approved_ctx.facts)
            crit_app = {c["code"]: c["band"] for c in res_approved["criteria"]}
            assert res_approved["quality"] == "provisional"
            assert res_approved["overall_estimate"] is not None
            assert crit_app["TA"] is not None
    finally:
        await worker_engine.dispose()
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_c21_be_b02_domain_provenance_binding_fixture_cloud_and_v1_preserved(tmp_path: Path) -> None:
    """Domain-level verification of provenance binding, fixture labeling, real cloud extractor
    positive control (MockTransport), and legacy v1 preservation.
    """
    png_bytes = synthesize_minimal_png(64, 48)
    png_meta = inspect_and_validate_image_bytes(png_bytes, "image/png")
    vis_id = uuid7_str()
    obj_key, _ = store_private_visual_bytes(tmp_path, vis_id, "image/png", png_bytes)
    asset_row = WritingVisualAsset(
        id=vis_id,
        user_id=uuid7_str(),
        object_key=obj_key,
        media_type="image/png",
        byte_length=png_meta.byte_length,
        sha256=png_meta.sha256,
        width_px=png_meta.width_px,
        height_px=png_meta.height_px,
        stimulus_kind="bar_chart",
        created_at=utc_now(),
    )

    # Mismatched sha256 binding must stay unverified_incomplete
    wrong_hash_ctx = StructuredVisualContextDTO(
        stimulus_kind="bar_chart",
        title="Wrong Hash Context",
        facts=["Region Z: 99%"],
        source_provenance=f"asset_sha256:{'0' * 64}; {SYNTH}",
    )
    res_wrong_hash = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=asset_row,
        private_storage_dir=tmp_path,
        structured_visual_context=wrong_hash_ctx,
        consent_cloud_image=False,
        extractor=None,
    )
    assert res_wrong_hash.grounding_status == "unverified_incomplete"
    assert res_wrong_hash.verified_facts_count == 0

    # Freeform structured_inline without registered authorized provenance -> unverified_incomplete
    freeform_inline = StructuredVisualContextDTO(
        stimulus_kind="bar_chart",
        title="Freeform Caller Data",
        facts=["Arbitrary caller claim: 50%"],
        source_provenance=SYNTH,
    )
    res_freeform = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="structured_inline",
        structured_visual_context=freeform_inline,
    )
    assert res_freeform.grounding_status == "unverified_incomplete"
    assert res_freeform.verified_facts_count == 0

    # Fixture extractor -> unverified_incomplete, 0 verified facts, synthetic provenance preserved
    fix_ext = DeterministicVisualFixtureExtractor(enable_deterministic_fixture_examiner=True)
    res_fix = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=asset_row,
        private_storage_dir=tmp_path,
        consent_cloud_image=False,
        extractor=fix_ext,
    )
    assert res_fix.grounding_status == "unverified_incomplete"
    assert res_fix.verified_facts_count == 0
    assert res_fix.extraction_provenance == FIXTURE_VISION_PROVENANCE
    assert res_fix.model_run is not None and res_fix.model_run.role == "visual_extractor"

    # Real (non-fixture) cloud multimodal vision extractor with MockTransport & consent_cloud_image=True -> grounded
    def _mock_vision(req: httpx.Request) -> httpx.Response:
        del req
        content = json.dumps(
            {
                "stimulus_kind": "bar_chart",
                "title": "Cloud Extracted Chart",
                "unit": "percent",
                "time_points": ["2020", "2024"],
                "facts": ["Region Alpha rose from 15% to 42%.", "Region Beta remained at 28%."],
                "stages": [],
                "source_provenance": f"cloud_vision_mock; {SYNTH}",
            }
        )
        return httpx.Response(
            200,
            json={"model": "qwen/qwen3.8-27b", "choices": [{"message": {"content": content}}]},
        )

    cloud_ext = GroqVisionExtractor(
        api_key_getter=lambda: "gsk_synthetic_vision_test_key",
        free_tier_verified=True,
        transport=httpx.MockTransport(_mock_vision),
    )
    res_cloud = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=asset_row,
        private_storage_dir=tmp_path,
        consent_cloud_image=True,
        extractor=cloud_ext,
    )
    assert res_cloud.grounding_status == "grounded"
    assert res_cloud.verified_facts_count == 2
    assert res_cloud.model_run is not None and res_cloud.model_run.role == "visual_extractor"

    # Legacy v1 entrypoint unchanged
    v1_res = await execute_blind_task1_scoring(
        prompt=(
            f"[{SYNTH}] Summarise the chart below.\n"
            "| Region | 2020 | 2024 |\n| North | 15% | 42% |"
        ),
        answer=f"[{SYNTH}] Overall, North rose from 15% in 2020 to 42% in 2024 with steady growth.",
        mode="daily",
        locale="en",
        consent_cloud_text=False,
        primary_examiner=DeterministicFixtureExaminer(),
    )
    assert v1_res.quality == "provisional"
    assert v1_res.overall_estimate is not None
    assert next(c for c in v1_res.criteria if c.code == "TA").band is not None
