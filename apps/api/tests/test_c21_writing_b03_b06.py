"""Campaign 21-LQ T02 (`C20-BE-B03`) & T03 (`C20-BE-B06`) tests for Full Writing 1:2 composite.

T02 (`C20-BE-B03`):
- Task 1 raw criterion mean 6.0 + Task 2 raw criterion mean 6.25 -> weighted exact rational/Decimal
  `(6.0 + 2 * 6.25) / 3 = 6.1666...` rounds ONCE to `6.0` (never double-rounded to `6.5`).
- Exact rounding boundaries (`6.125 -> 6.0`, `6.25 -> 6.5`, `6.625 -> 6.5`, `6.75 -> 7.0`).
- Missing/null criterion yields `writing_band_estimate=None` (non-strict) and 422 (API strict).
- Persisted `POST /api/v2/writing/composites` and `GET /api/v2/writing/composites/{id}` match,
  and v1 `/api/v1/assessments/{id}` behavior remains unchanged.
"""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest
import rfc3339_validator
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentCriterion, Submission, WritingComposite
from app.ids import utc_now, uuid7_str
from app.main import create_app
from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from services.scoring.invariants import compute_task_overall_band
from services.scoring.rubric import PROTOCOL_VERSION, RUBRIC_VERSION
from services.scoring.writing_composite import (
    WritingCompositeEligibilityError,
    compute_full_writing_composite_from_assessments,
)

SYNTH = "synthetic_input; not an accuracy measurement"


def _make_assessment_dict(
    *,
    task: str,
    criteria_bands: dict[str, Decimal | None],
    quality: str = "provisional",
) -> dict[str, Any]:
    overall = compute_task_overall_band(task, criteria_bands)
    return {
        "quality": quality,
        "versions": {"rubric": RUBRIC_VERSION, "protocol": PROTOCOL_VERSION},
        "overall_estimate": overall,
        "criteria": [{"code": code, "band": band} for code, band in criteria_bands.items()],
    }


@pytest.mark.unit
def test_c21_b03_unrounded_weighting_rounds_once_at_6_0_and_6_25() -> None:
    # Task 1 raw mean = (6.0 + 6.0 + 6.0 + 6.0) / 4 = 6.0 (display 6.0)
    t1 = _make_assessment_dict(
        task="task1",
        criteria_bands={
            "TA": Decimal("6.0"),
            "CC": Decimal("6.0"),
            "LR": Decimal("6.0"),
            "GRA": Decimal("6.0"),
        },
    )
    # Task 2 raw mean = (6.0 + 6.0 + 6.5 + 6.5) / 4 = 6.25 (display 6.5)
    t2 = _make_assessment_dict(
        task="task2",
        criteria_bands={
            "TR": Decimal("6.0"),
            "CC": Decimal("6.0"),
            "LR": Decimal("6.5"),
            "GRA": Decimal("6.5"),
        },
    )
    assert t1["overall_estimate"] == Decimal("6.0")
    assert t2["overall_estimate"] == Decimal("6.5")

    res = compute_full_writing_composite_from_assessments(
        task1_assessment=t1,
        task2_assessment=t2,
        strict=True,
    )
    assert res.task1_band == Decimal("6.0")
    assert res.task2_band == Decimal("6.5")
    # Weighted raw mean = (6.0 + 2 * 6.25) / 3 = 18.5 / 3 = 6.1666... -> rounds ONCE to 6.0 (not 6.5)
    assert res.writing_band_estimate == Decimal("6.0")
    assert res.is_four_skill_ielts_overall is False
    assert res.ineligible_reason is None


@pytest.mark.unit
@pytest.mark.parametrize(
    ("t1_bands", "t2_bands", "expected_composite"),
    [
        # (6.375 + 2 * 6.0) / 3 = 18.375 / 3 = 6.125 -> 6.0
        (
            {"TA": Decimal("6.0"), "CC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5")},
            {"TR": Decimal("6.0"), "CC": Decimal("6.0"), "LR": Decimal("6.0"), "GRA": Decimal("6.0")},
            Decimal("6.0"),
        ),
        # (6.0 + 2 * 6.375) / 3 = 18.75 / 3 = 6.25 -> 6.5
        (
            {"TA": Decimal("6.0"), "CC": Decimal("6.0"), "LR": Decimal("6.0"), "GRA": Decimal("6.0")},
            {"TR": Decimal("6.0"), "CC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5")},
            Decimal("6.5"),
        ),
        # (6.875 + 2 * 6.5) / 3 = 19.875 / 3 = 6.625 -> 6.5
        (
            {"TA": Decimal("6.5"), "CC": Decimal("7.0"), "LR": Decimal("7.0"), "GRA": Decimal("7.0")},
            {"TR": Decimal("6.5"), "CC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5")},
            Decimal("6.5"),
        ),
        # (6.5 + 2 * 6.875) / 3 = 20.25 / 3 = 6.75 -> 7.0
        (
            {"TA": Decimal("6.5"), "CC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5")},
            {"TR": Decimal("6.5"), "CC": Decimal("7.0"), "LR": Decimal("7.0"), "GRA": Decimal("7.0")},
            Decimal("7.0"),
        ),
    ],
)
def test_c21_b03_rounding_boundaries_exact_unrounded(
    t1_bands: dict[str, Decimal | None],
    t2_bands: dict[str, Decimal | None],
    expected_composite: Decimal,
) -> None:
    t1 = _make_assessment_dict(task="task1", criteria_bands=t1_bands)
    t2 = _make_assessment_dict(task="task2", criteria_bands=t2_bands)
    res = compute_full_writing_composite_from_assessments(
        task1_assessment=t1,
        task2_assessment=t2,
        strict=True,
    )
    assert res.writing_band_estimate == expected_composite


@pytest.mark.unit
def test_c21_b03_missing_criterion_returns_null_composite() -> None:
    t1_missing = {
        "quality": "provisional",
        "versions": {"rubric": RUBRIC_VERSION, "protocol": PROTOCOL_VERSION},
        "overall_estimate": None,
        "criteria": [
            {"code": "TA", "band": None},
            {"code": "CC", "band": Decimal("6.0")},
            {"code": "LR", "band": Decimal("6.0")},
            {"code": "GRA", "band": Decimal("6.0")},
        ],
    }
    t2_ok = _make_assessment_dict(
        task="task2",
        criteria_bands={
            "TR": Decimal("6.0"),
            "CC": Decimal("6.0"),
            "LR": Decimal("6.5"),
            "GRA": Decimal("6.5"),
        },
    )
    res = compute_full_writing_composite_from_assessments(
        task1_assessment=t1_missing,
        task2_assessment=t2_ok,
        strict=False,
    )
    assert res.writing_band_estimate is None
    assert res.ineligible_reason == "null_criterion_band"

    with pytest.raises(WritingCompositeEligibilityError) as exc_info:
        compute_full_writing_composite_from_assessments(
            task1_assessment=t1_missing,
            task2_assessment=t2_ok,
            strict=True,
        )
    assert exc_info.value.reason_code == "null_criterion_band"


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


async def _seed_writing_pair(
    app: Any,
    *,
    user_id: str,
    t1_criteria: list[tuple[str, Decimal]],
    t2_criteria: list[tuple[str, Decimal]],
    session_id: str = "sess-c21-b03",
) -> tuple[str, str]:
    now = utc_now()
    sub1_id = uuid7_str()
    sub2_id = uuid7_str()
    ass1_id = uuid7_str()
    ass2_id = uuid7_str()
    t1_overall = compute_task_overall_band("task1", dict(t1_criteria))
    t2_overall = compute_task_overall_band("task2", dict(t2_criteria))
    assert t1_overall is not None and t2_overall is not None

    ans1 = f"[{SYNTH}] Overall, solar output rose steadily from 2018 to 2024 across all three regions."
    ans2 = f"[{SYNTH}] Investing in metropolitan rail transit lowers emissions and reduces peak traffic delays."

    async with app.state.session_factory() as db:
        async with db.begin():
            db.add_all(
                [
                    Submission(
                        id=sub1_id,
                        user_id=user_id,
                        skill="writing",
                        task="task1",
                        mode="daily",
                        module="academic",
                        task_subtype="academic_visual_report",
                        stimulus_source="approved_dataset",
                        approved_stimulus_id="acad-solar-bar-2018-2024-v1",
                        session_id=session_id,
                        prompt=f"[{SYNTH}] Summarize the bar chart.",
                        answer=ans1,
                        answer_sha256="1" * 64,
                        answer_code_points=len(ans1),
                        consent_cloud_text=False,
                        created_at=now,
                    ),
                    Submission(
                        id=sub2_id,
                        user_id=user_id,
                        skill="writing",
                        task="task2",
                        mode="daily",
                        module="academic",
                        task_subtype="academic_essay",
                        session_id=session_id,
                        prompt=f"[{SYNTH}] Discuss rail transit investment.",
                        answer=ans2,
                        answer_sha256="2" * 64,
                        answer_code_points=len(ans2),
                        consent_cloud_text=False,
                        created_at=now,
                    ),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    Assessment(
                        id=ass1_id,
                        user_id=user_id,
                        submission_id=sub1_id,
                        is_materialized=True,
                        quality="provisional",
                        overall_estimate=t1_overall,
                        version_rubric=RUBRIC_VERSION,
                        version_protocol=PROTOCOL_VERSION,
                        version_model="deterministic-synthetic-stub-v1",
                        version_calibration=None,
                        limitations_json=json.dumps(
                            [
                                {
                                    "code": "single_task_scope_only",
                                    "message": "Single Task 1 scope only.",
                                    "message_vi": "Chỉ Task 1.",
                                }
                            ]
                        ),
                        created_at=now,
                    ),
                    Assessment(
                        id=ass2_id,
                        user_id=user_id,
                        submission_id=sub2_id,
                        is_materialized=True,
                        quality="provisional",
                        overall_estimate=t2_overall,
                        version_rubric=RUBRIC_VERSION,
                        version_protocol=PROTOCOL_VERSION,
                        version_model="deterministic-synthetic-stub-v1",
                        version_calibration=None,
                        limitations_json=json.dumps(
                            [
                                {
                                    "code": "single_task_scope_only",
                                    "message": "Single Task 2 scope only.",
                                    "message_vi": "Chỉ Task 2.",
                                }
                            ]
                        ),
                        created_at=now,
                    ),
                ]
            )
            await db.flush()
            for idx, (code, band) in enumerate(t1_criteria):
                db.add(AssessmentCriterion(assessment_id=ass1_id, position=idx, code=code, band=band, rationale=f"{code} ok."))
            for idx, (code, band) in enumerate(t2_criteria):
                db.add(AssessmentCriterion(assessment_id=ass2_id, position=idx, code=code, band=band, rationale=f"{code} ok."))
    return ass1_id, ass2_id


@pytest.mark.integration
async def test_c21_b03_persisted_post_get_match_and_v1_unchanged(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c21_b03.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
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
        ass1_id, ass2_id = await _seed_writing_pair(
            app,
            user_id=u1["user_id"],
            t1_criteria=[
                ("TA", Decimal("6.0")),
                ("CC", Decimal("6.0")),
                ("LR", Decimal("6.0")),
                ("GRA", Decimal("6.0")),
            ],
            t2_criteria=[
                ("TR", Decimal("6.0")),
                ("CC", Decimal("6.0")),
                ("LR", Decimal("6.5")),
                ("GRA", Decimal("6.5")),
            ],
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf = await _login_v2(client, u1["email"], u1["password"])

            post_resp = await client.post(
                "/api/v2/writing/composites",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "c21-b03-post-1"},
                json={
                    "task1_assessment_id": ass1_id,
                    "task2_assessment_id": ass2_id,
                    "session_id": "sess-c21-b03",
                },
            )
            assert post_resp.status_code == 201, post_resp.text
            created = post_resp.json()
            assert created["task1_band"] == 6.0
            assert created["task2_band"] == 6.5
            assert created["writing_band_estimate"] == 6.0
            assert created["is_four_skill_ielts_overall"] is False

            get_resp = await client.get(f"/api/v2/writing/composites/{created['composite_id']}")
            assert get_resp.status_code == 200, get_resp.text
            fetched = get_resp.json()
            assert fetched["task1_band"] == created["task1_band"] == 6.0
            assert fetched["task2_band"] == created["task2_band"] == 6.5
            assert fetched["writing_band_estimate"] == created["writing_band_estimate"] == 6.0

            # v1 single-task assessment readback remains unchanged (Task 2 overall_estimate == 6.5)
            v1_resp = await client.get(f"/api/v1/assessments/{ass2_id}")
            assert v1_resp.status_code == 200, v1_resp.text
            v1_body = v1_resp.json()
            assert v1_body["overall_estimate"] == 6.5
            assert v1_body["quality"] == "provisional"
    finally:
        await app.state.engine.dispose()


def _validate_v2_composite_against_frozen_openapi(body: dict[str, Any]) -> datetime:
    repo_root = Path(__file__).resolve().parents[3]
    spec = json.loads((repo_root / "packages" / "contracts" / "v2" / "openapi.json").read_text(encoding="utf-8"))
    schema = {
        "$ref": "#/components/schemas/WritingCompositeV2Response",
        "components": spec["components"],
    }
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(validator.iter_errors(body), key=lambda e: list(e.path))
    assert not errors, f"Frozen v2 OpenAPI schema errors: {[e.message for e in errors]}"

    raw_ts = body["created_at"]
    assert isinstance(raw_ts, str)
    assert rfc3339_validator.validate_rfc3339(raw_ts), f"created_at is not RFC3339 date-time: {raw_ts!r}"
    parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None, f"created_at lacks tzinfo: {raw_ts!r}"
    assert parsed.utcoffset() == timedelta(0), f"created_at is not UTC: {raw_ts!r}"
    return parsed


@pytest.mark.unit
def test_c21_b06_utc_datetime_type_normalizes_aware_and_rejects_unknown_strings() -> None:
    from app.db.models import UTCDateTime

    col_type = UTCDateTime()
    sqlite_dialect = sqlite.dialect()
    pg_dialect = postgresql.dialect()

    # Aware non-UTC (+07:00) converts to canonical UTC instant across dialects
    bangkok = timezone(timedelta(hours=7))
    sample = datetime(2026, 12, 9, 14, 30, 15, 123456, tzinfo=bangkok)
    expected_utc = sample.astimezone(UTC)

    bound_sqlite = col_type.process_bind_param(sample, sqlite_dialect)
    assert isinstance(bound_sqlite, datetime)
    loaded_sqlite = col_type.process_result_value(bound_sqlite, sqlite_dialect)
    assert loaded_sqlite == expected_utc
    assert loaded_sqlite is not None and loaded_sqlite.utcoffset() == timedelta(0)

    bound_pg = col_type.process_bind_param(sample, pg_dialect)
    assert bound_pg == expected_utc
    loaded_pg = col_type.process_result_value(bound_pg, pg_dialect)
    assert loaded_pg == expected_utc
    assert loaded_pg is not None and loaded_pg.utcoffset() == timedelta(0)

    # Never blindly append timezone strings to unknown/arbitrary string values
    for bad_val in ("2026-12-08T16:26:43", "not-a-timestamp", 12345):
        with pytest.raises(TypeError):
            col_type.process_bind_param(bad_val, sqlite_dialect)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            col_type.process_result_value(bad_val, sqlite_dialect)  # type: ignore[arg-type]


async def _run_b06_composite_post_reload_get(db_url: str, tmp_path: Path, *, create_all: bool) -> None:
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv_b06",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
    )
    app = create_app(cfg)
    try:
        if create_all:
            async with app.state.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]
        ass1_id, ass2_id = await _seed_writing_pair(
            app,
            user_id=u1["user_id"],
            t1_criteria=[
                ("TA", Decimal("6.0")),
                ("CC", Decimal("6.0")),
                ("LR", Decimal("6.0")),
                ("GRA", Decimal("6.0")),
            ],
            t2_criteria=[
                ("TR", Decimal("6.0")),
                ("CC", Decimal("6.0")),
                ("LR", Decimal("6.5")),
                ("GRA", Decimal("6.5")),
            ],
            session_id="sess-c21-b06",
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            csrf = await _login_v2(client, u1["email"], u1["password"])

            post_resp = await client.post(
                "/api/v2/writing/composites",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"c21-b06-post-{uuid7_str()}"},
                json={
                    "task1_assessment_id": ass1_id,
                    "task2_assessment_id": ass2_id,
                    "session_id": "sess-c21-b06",
                },
            )
            assert post_resp.status_code == 201, post_resp.text
            created = post_resp.json()
            created_dt = _validate_v2_composite_against_frozen_openapi(created)

            # Force session expire & reload from DB
            async with app.state.session_factory() as db:
                row = (
                    await db.execute(
                        select(WritingComposite).where(WritingComposite.id == created["composite_id"])
                    )
                ).scalar_one()
                assert row.id == created["composite_id"]
                db.expire_all()
                reloaded = (
                    await db.execute(
                        select(WritingComposite).where(WritingComposite.id == created["composite_id"])
                    )
                ).scalar_one()
                assert reloaded.created_at.tzinfo is not None, f"Reloaded created_at is naive: {reloaded.created_at!r}"
                assert reloaded.created_at.utcoffset() == timedelta(0)
                assert reloaded.created_at == created_dt

            get_resp = await client.get(f"/api/v2/writing/composites/{created['composite_id']}")
            assert get_resp.status_code == 200, get_resp.text
            fetched = get_resp.json()
            fetched_dt = _validate_v2_composite_against_frozen_openapi(fetched)
            assert fetched_dt == created_dt
            assert fetched["writing_band_estimate"] == 6.0
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_b06_composite_post_and_get_rfc3339_utc_sqlite(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c21_b06.db').as_posix()}"
    await _run_b06_composite_post_reload_get(db_url, tmp_path, create_all=True)


@pytest.mark.integration
async def test_c21_b06_composite_post_and_get_rfc3339_utc_postgres(tmp_path: Path) -> None:
    pg_url = os.environ.get("C21_PG16_TEST_URL", "").strip()
    if not pg_url:
        if os.environ.get("C21_REQUIRE_PG16") == "1":
            pytest.fail("C21_REQUIRE_PG16=1 but C21_PG16_TEST_URL is unset.")
        pytest.skip("Set C21_PG16_TEST_URL to run PostgreSQL 16 timestamp parity check.")
    await _run_b06_composite_post_reload_get(pg_url, tmp_path, create_all=False)
