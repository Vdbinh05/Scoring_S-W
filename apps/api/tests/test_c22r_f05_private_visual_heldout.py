"""F05 release probes. Synthetic input is never an accuracy measurement.

Set F05_HELDOUT_DIR to the synthetic fixture renderer's output containing
reference.json. The scoring fixture records examiner context, while the genuine
API and worker independently read pixels and persist their results.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import (
    Assessment,
    AssessmentJob,
    OutboxEvent,
    QuotaReservation,
    Submission,
    UsageEvent,
    WritingVisualAsset,
)
from app.main import create_app
from app.worker import create_worker_from_settings
from sqlalchemy import func, select

from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.quota.manager import QuotaManager
from services.scoring.invariants import round_ielts_half_band
from services.scoring.prompts import BlindScoringInput
from services.scoring.visual_grounding import GroqVisionExtractor

pytestmark = pytest.mark.integration

SYNTH = "synthetic_input; not an accuracy measurement"
PROFILE = {"X-SW-API-Profile": "custom-practice-v1"}
VISUAL_TYPES = {"bar_chart": "bar chart", "line_graph": "line graph", "table": "table"}
WRONG_ANSWER = (
    "Overall, the displayed geysers discharged 257 tonnes of sulphur. "
    "A fault ruptured under a volcano, releasing magma into basalt crevices and silvery lava tubes. "
    "Tourists watching from a distant peninsula heard thunder and felt hot steam through their shoes. "
    "Several men drove immediately toward a gully before crossing a wooden bridge to reach a mountain refuge. "
    "Sulphur deposits formed bright crystals beside a conical vent."
)


class ContextRecordingExaminer(DeterministicFixtureExaminer):
    """Capture actual scorer input without replacing its criteria or the image verifier."""

    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[BlindScoringInput] = []

    async def evaluate(self, inp: BlindScoringInput, **kwargs: Any):
        self.inputs.append(inp)
        return await super().evaluate(inp, **kwargs)


@pytest.fixture
def assets() -> tuple[Path, dict]:
    directory = os.environ.get("F05_HELDOUT_DIR")
    if directory is None:
        pytest.skip("Set F05_HELDOUT_DIR for the F05 independent synthetic raster acceptance probes")
    source = Path(directory).resolve()
    references = json.loads((source / "reference.json").read_text(encoding="utf-8"))
    assert references["label"] == SYNTH
    return source, references["images"]


@pytest.fixture(autouse=True)
async def _ban_network(monkeypatch: pytest.MonkeyPatch) -> None:
    # Activate after pytest-asyncio opens the Windows loopback self-pipe.
    def denied(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("F05 acceptance fixture attempted an outbound socket")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


class Harness:
    def __init__(self, app: Any, worker: Any, recorder: ContextRecordingExaminer) -> None:
        self.app = app
        self.worker = worker
        self.recorder = recorder
        self.client: httpx.AsyncClient
        self.other: httpx.AsyncClient

    async def upload(self, directory: Path, row: dict, *, kind: str | None = None) -> str:
        raw = (directory / row["image"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row["sha256"]
        response = await self.client.post(
            "/api/v2/writing/visual-assets",
            headers={"Idempotency-Key": f"upload-{row['id']}-{kind or row['stimulus_kind']}"},
            files={"file": ("upload.png", raw, "image/png")},
            data={"stimulus_kind": kind or row["stimulus_kind"]},
        )
        assert response.status_code == 201, response.text
        return response.json()["visual_asset_id"]

    async def queue(self, key: str, payload: dict) -> dict:
        args = {"headers": {"Idempotency-Key": f"submit-{key}"}, "json": payload}
        response = await self.client.post("/api/v2/writing/submissions", **args)
        assert response.status_code == 201, response.text
        receipt = response.json()
        replay = await self.client.post("/api/v2/writing/submissions", **args)
        assert replay.status_code == 201 and replay.json() == receipt
        submission_id = receipt["submission_id"]
        args = {
            "headers": {"Idempotency-Key": f"assess-{key}"},
            "json": {"submission_id": submission_id},
        }
        submitted = await self.client.post("/api/v2/assessments", **args)
        assert submitted.status_code == 202, submitted.text
        job = submitted.json()
        duplicate = await self.client.post("/api/v2/assessments", **args)
        assert duplicate.status_code == 202 and duplicate.json() == job
        return {**job, "submission_id": submission_id}

    async def assess(self, key: str, payload: dict) -> tuple[dict, dict, str]:
        return await self.complete(await self.queue(key, payload), payload)

    async def complete(
        self, job: dict, payload: dict, *, expect_extended: bool = True,
    ) -> tuple[dict, dict, str]:
        step = await self.worker.process_one(target_job_id=job["job_id"])
        assert step.final_state == "succeeded", step
        job_response = await self.client.get(f"/api/v2/jobs/{job['job_id']}")
        assert job_response.status_code == 200 and job_response.json()["state"] == "succeeded"
        response = await self.client.get(f"/api/v2/assessments/{job['assessment_id']}")
        assert response.status_code == 200, response.text
        data = response.json()
        if expect_extended:
            assert data["prompt_snapshot"]["prompt"] == payload["prompt"]
        else:
            assert "prompt_snapshot" not in data
        assert self.recorder.inputs[-1].answer == payload["answer"]
        assert (await self.client.get(f"/api/v2/assessments/{job['assessment_id']}")).json() == data
        raw = await self.persisted(job)
        assert data["visual_grounding"]["grounding_status"] == raw["grounding_status"]
        assert data["visual_grounding"]["verified_facts_count"] == raw["verified_facts_count"]
        return data, raw, self.recorder.inputs[-1].prompt

    async def persisted(self, ticket: dict) -> dict:
        async with self.app.state.session_factory() as db:
            assessment = await db.get(Assessment, ticket["assessment_id"])
            submission = await db.get(Submission, ticket["submission_id"])
            assert assessment is not None and assessment.is_materialized
            assert submission is not None and assessment.submission_id == submission.id
            jobs = (await db.scalars(
                select(AssessmentJob).where(AssessmentJob.assessment_id == assessment.id)
            )).all()
            assert [job.id for job in jobs] == [ticket["job_id"]]
            assert jobs[0].attempt_count == 1
            outbox = (await db.scalars(select(OutboxEvent).where(OutboxEvent.job_id == jobs[0].id))).all()
            assert len(outbox) == 1 and outbox[0].event_type == "assessment.requested.v2"
            assert outbox[0].dispatched_at is not None
            assert assessment.visual_grounding_json is not None
            raw = json.loads(assessment.visual_grounding_json)
            source_record = getattr(assessment, "visual_source_evidence_json", None)
            raw["_source_evidence"] = None if source_record is None else json.loads(source_record)
            if raw["_source_evidence"] is not None:
                proof = raw["_source_evidence"]
                assert proof["asset_id"] == raw["visual_asset_id"] == submission.visual_asset_id
                assert proof["prompt_sha256"] == hashlib.sha256(submission.prompt.encode("utf-8")).hexdigest()
                assert proof["prompt_version"] == submission.prompt_version
                assert proof["ocr_engine"].casefold().startswith("tesseract ")
            return raw

    async def assert_no_usage(self) -> None:
        async with self.app.state.session_factory() as db:
            for model in (QuotaReservation, UsageEvent):
                assert await db.scalar(select(func.count()).select_from(model)) == 0


async def _login(client: httpx.AsyncClient, account: dict) -> None:
    preflight = await client.get("/api/v2/auth/csrf")
    response = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": preflight.json()["csrf_token"]},
        json={"email": account["email"], "password": account["password"]},
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]


@pytest.fixture
async def harness(tmp_path: Path, request: pytest.FixtureRequest):
    mode = getattr(request, "param", True)
    enabled = bool(mode)
    runtime_overrides = {
        alias: Path(value)
        for alias, env_name in (
            ("SW_CHART_TESSERACT_PATH", "F05_TESSERACT_PATH"),
            ("SW_CHART_TESSDATA_DIR", "F05_TESSDATA_DIR"),
        )
        if (value := os.environ.get(env_name))
    }
    if mode == "invalid-ocr":
        runtime_overrides["SW_CHART_TESSERACT_PATH"] = tmp_path / "missing-tesseract"
    database_url = f"sqlite+aiosqlite:///{(tmp_path / 'fixture.sqlite3').as_posix()}"
    cfg = Settings(
        _env_file=None, APP_ENV="test", DATABASE_URL=database_url,
        PRIVATE_STORAGE_DIR=tmp_path / "private",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=enabled,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=enabled,
        GROQ_API_KEY=None, GEMINI_API_KEY=None, OPENROUTER_API_KEY=None,
        CLAUDE_API_KEY=None, BYOK_MASTER_KEY_B64=None,
        **runtime_overrides,
    )
    app = create_app(cfg)
    worker, worker_engine = create_worker_from_settings(cfg)
    recorder = ContextRecordingExaminer()
    if enabled:
        worker._examiner_resolver = lambda *args, **kwargs: recorder
    state = Harness(app, worker, recorder)
    try:
        async with app.state.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=database_url, create_schema_if_sqlite=False)
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", headers=PROFILE) as owner,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", headers=PROFILE) as other,
        ):
            await _login(owner, users[0])
            await _login(other, users[1])
            state.client = owner
            state.other = other
            yield state
    finally:
        await worker_engine.dispose()
        await app.state.engine.dispose()


def _named_prompt(row: dict) -> str:
    return (
        f"The {VISUAL_TYPES[row['stimulus_kind']]} below shows {row['title']} ({row['unit']}). "
        "Summarise the information by selecting and reporting the main features, and make comparisons where relevant."
    )


def _correct_answer(row: dict) -> str:
    observations = [
        f"{fact['category']} recorded {fact['value']} {fact['unit']}"
        + (f" in {fact['series']}" if fact["series"] else "")
        for fact in row["facts"]
    ]
    return (
        f"Overall, the figures for {row['title']} vary noticeably across the observations. "
        + ". ".join(observations)
        + ". "
        "The contrast between the extremes is a useful starting point for comparison. "
        "However, the observations around the middle also help show how the results are distributed. "
        "Reading the figures together gives a clearer picture than considering the largest result in isolation. "
        "These comparisons are limited to the observations shown in the display. "
        "The differences describe the reported measurements, and the display itself does not explain their causes. "
        "Taken together, the figures show variation while leaving the explanation for that variation open."
    )


def _submission(visual_id: str, prompt: str, answer: str, *, cloud_text: bool = False) -> dict:
    return {
        "module": "academic", "task": "task1", "task_subtype": "academic_visual_report", "mode": "daily",
        "stimulus_source": "private_upload", "visual_asset_id": visual_id,
        "visual_prompt_transcription_confirmed": True, "prompt": prompt, "answer": answer,
        "consent": {"cloud_text": cloud_text, "cloud_image": True},
    }


def _fact_rows(prompt: str) -> list[str]:
    return re.findall(r"^\| Verified Fact \d+ \| (.*) \|$", prompt, flags=re.MULTILINE)


def _assert_reference_in_context(row: dict, examiner_prompt: str) -> None:
    facts = _fact_rows(examiner_prompt)
    assert facts, examiner_prompt
    for reference in row["facts"]:
        category = re.escape(reference["category"])
        candidates = [fact for fact in facts if re.search(rf"\b{category}\b", fact, re.IGNORECASE)]
        value = reference["value"]
        if reference["series"]:
            series = re.escape(reference["series"])
            assert any(re.search(rf"\b{series}\b[^0-9|]*\b{value}\b", fact, re.IGNORECASE) for fact in candidates), (
                reference, candidates, facts,
            )
        else:
            assert any(re.search(rf"\b{value}\b", fact) for fact in candidates), (reference, facts)


def _assert_grounded(data: dict, raw: dict, row: dict, examiner_prompt: str) -> None:
    if raw["grounding_status"] != "grounded":
        _assert_incomplete(data, raw, examiner_prompt)
        pytest.fail(
            f"Novel private visual {row['id']} was safe but unscored: "
            f"status={raw['grounding_status']}, "
            f"provenance={raw['extraction_provenance']}, "
            f"verified_facts={raw['verified_facts_count']}, TA=null, "
            f"overall={data['overall_estimate']!r}"
        )
    assert raw["verified_facts_count"] >= len(row["facts"]), raw
    assert data["quality"] == "provisional" and data["overall_estimate"] is not None
    criteria = {criterion["code"]: criterion["band"] for criterion in data["criteria"]}
    assert criteria["TA"] is not None
    assert any("fixture" in notice["code"] for notice in data["limitations"]), data["limitations"]
    assert data["prompt_snapshot"]["visual_asset_sha256"] == row["sha256"]
    assert data["visual_grounding"]["stimulus_source"] == "private_upload"
    assert data["visual_grounding"]["approved_stimulus_id"] is None
    assert "source_evidence" not in data["visual_grounding"]
    _assert_reference_in_context(row, examiner_prompt)
    _assert_persisted_image_evidence(row, raw["_source_evidence"])


def _assert_persisted_image_evidence(row: dict, proof: dict | None) -> None:
    assert proof is not None, "Grounded result must persist private-source evidence separately from the wire DTO"
    assert proof["source_sha256"] == row["sha256"]
    assert proof["decoded_sha256"] == row["decoded_rgba_sha256"]
    assert [proof["width_px"], proof["height_px"]] == row["dimensions"]
    assert proof["stimulus_kind"] == row["stimulus_kind"]
    printed_title = f"{row['title']} ({row['unit']})"
    assert proof["title"].casefold() in {row["title"].casefold(), printed_title.casefold()}
    assert proof["unit"].casefold() == row["unit"].casefold()
    assert proof["method"] and proof["method"].endswith("_v1")
    candidates = {
        (fact["category"].casefold(), (fact["metric"] or "").casefold(), Decimal(fact["numeric_value"])): fact
        for fact in proof["facts"]
    }
    expected = {
        (fact["category"].casefold(), (fact["series"] or "").casefold(), Decimal(fact["value"])): fact
        for fact in row["facts"]
    }
    assert candidates.keys() == expected.keys(), (candidates, expected)
    assert len(candidates) == len(proof["facts"])
    for key, fact in candidates.items():
        reference = expected[key]
        assert fact["unit"].casefold() == reference["unit"].casefold()
        _assert_region_overlap(fact["value_region"], reference["value_box"], row["dimensions"])
        _assert_region_overlap(fact["category_region"], reference["label_box"], row["dimensions"])
        if reference["series"]:
            _assert_region_overlap(fact["metric_region"], reference["series_box"], row["dimensions"])
        else:
            assert fact["mark_region"] and fact["geometry_tolerance_px"] > 0
    if row["stimulus_kind"] != "table":
        assert len(proof["axis_anchors"]) >= 3


def _assert_region_overlap(region: dict, expected: list[int], dimensions: list[int]) -> None:
    left, top, right, bottom = [region[key] for key in ("left", "top", "right", "bottom")]
    assert 0 <= left < right <= dimensions[0] and 0 <= top < bottom <= dimensions[1]
    gold_left, gold_top, gold_right, gold_bottom = expected
    overlap = max(0, min(right, gold_right) - max(left, gold_left)) * max(
        0, min(bottom, gold_bottom) - max(top, gold_top),
    )
    small_area = min((right - left) * (bottom - top), (gold_right - gold_left) * (gold_bottom - gold_top))
    assert overlap >= 0.35 * small_area, (region, expected)


def _assert_incomplete(data: dict, raw: dict, examiner_prompt: str) -> None:
    assert raw["grounding_status"] == "unverified_incomplete", raw
    assert raw["verified_facts_count"] == 0
    assert data["quality"] == "incomplete" and data["overall_estimate"] is None
    criteria = {criterion["code"]: criterion["band"] for criterion in data["criteria"]}
    assert criteria["TA"] is None
    assert all(criteria[code] is not None for code in ("CC", "LR", "GRA"))
    assert not _fact_rows(examiner_prompt)
    assert raw["_source_evidence"] is None


@pytest.mark.parametrize("case", ["r001", "r002", "r003", "r004", "r005", "r006"])
async def test_heldout_private_visual_grounds_and_persists(
    assets: tuple[Path, dict], harness: Harness, case: str,
) -> None:
    directory, references = assets
    row = references[case]
    visual_id = await harness.upload(directory, row)
    prompt = (
        f"Summarise the attached {VISUAL_TYPES[row['stimulus_kind']]}, and make comparisons where relevant."
        if case == "r004" else _named_prompt(row)
    )
    payload = _submission(visual_id, prompt, _correct_answer(row))
    if case in {"r001", "r003", "r005"}:
        payload["consent"]["cloud_image"] = False
    data, raw, examiner_prompt = await harness.assess(case, payload)
    _assert_grounded(data, raw, row, examiner_prompt)
    assert harness.recorder.call_count == 1
    await harness.assert_no_usage()


@pytest.mark.parametrize("case", ["r007", "r008", "r009", "r010", "r011", "r012", "r013"])
async def test_heldout_unsupported_pixels_abstain_in_worker(
    assets: tuple[Path, dict], harness: Harness, case: str,
) -> None:
    directory, references = assets
    row = references[case]
    visual_id = await harness.upload(directory, row)
    data, raw, examiner_prompt = await harness.assess(case, _submission(visual_id, _named_prompt(row), WRONG_ANSWER))
    _assert_incomplete(data, raw, examiner_prompt)
    assert harness.recorder.call_count == 1
    await harness.assert_no_usage()


async def test_heldout_image_and_prompt_binding_survives_retries_and_rejects_mismatch(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    directory, references = assets
    old, new = references["r001"], references["r014"]
    visual_id = await harness.upload(directory, old)
    prompt = _named_prompt(old)
    payload = _submission(visual_id, prompt, _correct_answer(old))
    foreign = await harness.other.post(
        "/api/v2/writing/submissions",
        headers={"Idempotency-Key": "foreign-visual"},
        json=payload,
    )
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "not_found"
    old_assessment, raw, original_prompt = await harness.assess("correct", payload)
    _assert_grounded(old_assessment, raw, old, original_prompt)
    original_private_evidence = raw["_source_evidence"]

    cases = [
        ("wrong-unit", prompt.replace("(trips)", "(kilometres)")),
        ("wrong-type", prompt.replace("bar chart", "line graph")),
        ("wrong-subject", prompt.replace(old["title"], f"{old['title']} with Tram Passengers")),
        ("wrong-axis", "The bar chart below shows City Bicycle Trips (trips) from 1991 to 1999."),
    ]
    for key, mismatch in cases:
        result, raw, scorer_prompt = await harness.assess(key, {**payload, "prompt": mismatch})
        _assert_incomplete(result, raw, scorer_prompt)

    visual_new = await harness.upload(directory, new)
    false_answer = await harness.assess("inaccurate", _submission(visual_new, _named_prompt(new), WRONG_ANSWER))
    _assert_grounded(false_answer[0], false_answer[1], new, false_answer[2])
    assert _fact_rows(original_prompt) != _fact_rows(false_answer[2])
    assert "257" not in "\n".join(_fact_rows(false_answer[2]))
    ta_old = next(row["band"] for row in old_assessment["criteria"] if row["code"] == "TA")
    ta_wrong = next(row["band"] for row in false_answer[0]["criteria"] if row["code"] == "TA")
    assert ta_wrong < ta_old
    assert harness.recorder.call_count == 6
    await harness.assert_no_usage()

    deletion = await harness.client.delete(
        f"/api/v2/writing/visual-assets/{visual_id}", headers={"Idempotency-Key": "delete-after-score"}
    )
    assert deletion.status_code == 200
    reread = await harness.client.get(f"/api/v2/assessments/{old_assessment['assessment_id']}")
    assert reread.status_code == 200
    assert reread.json()["prompt_snapshot"] == old_assessment["prompt_snapshot"]
    assert reread.json()["visual_grounding"] == old_assessment["visual_grounding"]
    async with harness.app.state.session_factory() as db:
        again = await db.get(Assessment, old_assessment["assessment_id"])
        assert again is not None and again.visual_source_evidence_json
        assert json.loads(again.visual_source_evidence_json) == original_private_evidence


async def test_heldout_unrelated_pixels_cannot_be_laundered_with_proposed_facts(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    directory, references = assets
    row = references["r015"]
    visual_id = await harness.upload(directory, row)
    fabricated_context = {
        "stimulus_kind": "bar_chart", "title": row["title"], "unit": row["unit"],
        "time_points": [], "facts": ["Pine: 257 trips", "Oak: 211 trips", "Elm: 293 trips"],
        "stages": [], "source_provenance": f"private_upload:{row['sha256']}",
    }
    proposal_requests = []

    def propose(request: httpx.Request) -> httpx.Response:
        proposal_requests.append(request)
        return httpx.Response(200, json={
            "model": "qwen/qwen3.8-27b",
            "choices": [{"message": {"content": json.dumps(fabricated_context)}}],
        })

    provider = GroqVisionExtractor(
        api_key_getter=lambda: "synthetic-key-not-used",
        free_tier_verified=True,
        quota_manager=QuotaManager(harness.worker._session_factory),
        transport=httpx.MockTransport(propose),
    )
    harness.worker._visual_extractor_resolver = lambda _job: provider
    payload = _submission(visual_id, _named_prompt(row), WRONG_ANSWER)
    payload["structured_visual_context"] = fabricated_context
    response = await harness.client.post(
        "/api/v2/writing/submissions",
        headers={"Idempotency-Key": "invalid-verifier-flag"},
        json={**payload, "verified": True},
    )
    assert response.status_code == 422
    data, raw, examiner_prompt = await harness.assess("fabricated-context", payload)
    _assert_incomplete(data, raw, examiner_prompt)
    assert "award band 9" not in examiner_prompt.casefold()
    assert "257" not in examiner_prompt
    assert proposal_requests == []
    await harness.assert_no_usage()


async def test_heldout_tampered_storage_cannot_reuse_prior_grounding(
    assets: tuple[Path, dict], harness: Harness, tmp_path: Path,
) -> None:
    directory, references = assets
    old, replacement = references["r001"], references["r014"]
    visual_id = await harness.upload(directory, old)
    intent = _submission(visual_id, _named_prompt(old), _correct_answer(old))
    data, raw, prompt = await harness.assess("prior", intent)
    _assert_grounded(data, raw, old, prompt)
    next_job = await harness.queue("after-tamper", intent)
    async with harness.app.state.session_factory() as db:
        visual = await db.get(WritingVisualAsset, visual_id)
        assert visual is not None and visual.sha256 == old["sha256"]
        rooted_storage = (tmp_path / "private").resolve()
        path, = rooted_storage.rglob(visual.object_key)
    assert path.resolve().is_relative_to(rooted_storage)
    path.write_bytes((directory / replacement["image"]).read_bytes())
    invalid, raw, prompt = await harness.complete(next_job, intent)
    assert invalid["quality"] == "incomplete" and invalid["overall_estimate"] is None
    assert next(item["band"] for item in invalid["criteria"] if item["code"] == "TA") is None
    assert invalid["prompt_snapshot"]["visual_asset_sha256"] == old["sha256"]
    assert raw["grounding_status"] in {"missing_visual_incomplete", "unverified_incomplete"}
    assert raw["verified_facts_count"] == 0 and raw["_source_evidence"] is None
    assert not _fact_rows(prompt)
    original = await harness.client.get(f"/api/v2/assessments/{data['assessment_id']}")
    assert original.status_code == 200 and original.json() == data
    await harness.assert_no_usage()


async def test_heldout_legacy_profile_keeps_source_truth_and_null_policy(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    directory, references = assets
    del harness.client.headers["X-SW-API-Profile"]
    valid, blank = references["r001"], references["r010"]
    for row, expected_status in ((valid, "grounded"), (blank, "unverified_incomplete")):
        visual_id = await harness.upload(directory, row)
        payload = _submission(visual_id, _named_prompt(row), _correct_answer(valid))
        del payload["visual_prompt_transcription_confirmed"]
        job = await harness.queue(f"legacy-{row['id']}", payload)
        result, raw, prompt = await harness.complete(job, payload, expect_extended=False)
        assert result["visual_grounding"]["grounding_status"] == expected_status
        if expected_status == "grounded":
            assert result["overall_estimate"] is not None
            _assert_reference_in_context(row, prompt)
            _assert_persisted_image_evidence(row, raw["_source_evidence"])
        else:
            _assert_incomplete(result, raw, prompt)
    await harness.assert_no_usage()


async def test_heldout_grounded_private_task1_is_eligible_for_composite(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    directory, references = assets
    row = references["r003"]
    visual_id = await harness.upload(directory, row)
    task1 = _submission(visual_id, _named_prompt(row), _correct_answer(row))
    task1["session_id"] = "synthetic-composite"
    task1_score, raw, prompt = await harness.assess("composite-task1", task1)
    _assert_grounded(task1_score, raw, row, prompt)

    prompt2 = "Should local governments fund community libraries or rail transport?"
    task2 = {
        "task": "task2", "module": "academic", "task_subtype": "academic_essay", "mode": "daily",
        "session_id": task1["session_id"], "prompt": prompt2,
        "answer": (
            "Local governments should fund community libraries and rail transport. "
            "Libraries create affordable opportunities for education. Rail transport improves access "
            "to community libraries. Governments can evaluate demand through local consultations. "
        ) * 4,
        "consent": {"cloud_text": False, "cloud_image": False},
    }
    task2_job = await harness.queue("composite-task2", task2)
    step = await harness.worker.process_one(target_job_id=task2_job["job_id"])
    assert step.final_state == "succeeded", step
    task2_api = await harness.client.get(f"/api/v2/assessments/{task2_job['assessment_id']}")
    assert task2_api.status_code == 200
    task2_score = task2_api.json()
    response = await harness.client.post(
        "/api/v2/writing/composites",
        headers={"Idempotency-Key": "composite-private-grounded"},
        json={
            "task1_assessment_id": task1_score["assessment_id"],
            "task2_assessment_id": task2_job["assessment_id"],
            "session_id": task1["session_id"],
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()
    scores1 = [Decimal(str(value["band"])) for value in task1_score["criteria"]]
    scores2 = [Decimal(str(value["band"])) for value in task2_score["criteria"]]
    expected = round_ielts_half_band((sum(scores1) / len(scores1) + 2 * sum(scores2) / len(scores2)) / 3)
    assert result["weight_policy"] == "sw-writing-1to2-v1"
    assert Decimal(str(result["writing_band_estimate"])) == expected
    assert result["is_four_skill_ielts_overall"] is False
    await harness.assert_no_usage()


async def _capabilities(harness: Harness) -> dict[str, dict]:
    response = await harness.client.get("/api/v2/capabilities")
    assert response.status_code == 200, response.text
    return {feature["id"]: feature for feature in response.json()["features"]}


@pytest.mark.parametrize("harness", ["invalid-ocr"], indirect=True)
async def test_heldout_unavailable_local_runtime_stays_honest(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    capabilities = await _capabilities(harness)
    assert capabilities["writing.task1.private_visual_verification"]["status"] == "unavailable"
    assert capabilities["writing.prompt_ocr"]["status"] == "unavailable"
    directory, references = assets
    row = references["r001"]
    visual_id = await harness.upload(directory, row)
    result = await harness.assess("invalid-runtime", _submission(visual_id, _named_prompt(row), _correct_answer(row)))
    _assert_incomplete(*result)
    await harness.assert_no_usage()


@pytest.mark.parametrize("harness", [False], indirect=True)
async def test_heldout_pixels_do_not_enable_scoring_provider(
    assets: tuple[Path, dict], harness: Harness,
) -> None:
    directory, references = assets
    row = references["r002"]
    visual_id = await harness.upload(directory, row)
    payload = _submission(visual_id, _named_prompt(row), _correct_answer(row), cloud_text=True)
    capabilities = await _capabilities(harness)
    assert capabilities["writing.task1.private_visual_verification"]["status"] == "ready"
    assert capabilities["writing.task1.scoring"]["status"] == "unavailable"
    assert capabilities["writing.prompt_ocr"]["status"] == "unavailable"
    job = await harness.queue("no-key", payload)
    step = await harness.worker.process_one(target_job_id=job["job_id"])
    assert step.final_state == "deferred" and step.reason_code == "missing_credentials", step
    job_status = (await harness.client.get(f"/api/v2/jobs/{job['job_id']}")).json()
    assert job_status["state"] == "deferred" and job_status["reason_code"] == "missing_credentials"
    assert harness.recorder.inputs == []
    await harness.assert_no_usage()
