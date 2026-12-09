"""Campaign 21-LQ T05 (`C20-A-02` P1) & T06 (`C20-A-03` P2) PostgreSQL 16 rollback regression tests.

Uses strictly disposable `c21_ch_test_*` PostgreSQL databases via `SW_TEST_POSTGRES_DSN`
and standard Alembic CLI (`python -B -m alembic -c apps/api/alembic.ini ...`).
NEVER probes TCP port 5432 without explicit `SW_TEST_POSTGRES_DSN`.

Invariants verified:
- C20-A-02 (`0005_sw_api_v2_verticals` -> `0004_campaign12_integrity_and_speech_meters`):
  * Populated DB at `0005` containing v1 Task 2 + v2 Speaking Part 1 submission with
    cascaded assessment/criteria/evidence/job/outbox and v2 table rows
    (`speaking_audio_artifacts`, `writing_visual_assets`, `user_preferences`,
    `privacy_receipts`, `writing_composites`) MUST refuse `downgrade 0004` BEFORE
    destructive DDL/DML and preserve 100% of rows and Alembic revision `0005`.
  * Populated DB with v2-only table rows or non-default v2 columns on v1 tables
    (even without `part1/part2/part3` submissions) MUST refuse `downgrade 0004`
    BEFORE destructive DDL/DML and preserve 100% of rows at `0005`.
  * Compatible empty DB and v1-only DB (`0004` rows upgraded to `0005`, zero v2 data)
    MUST pass `0005 -> 0004 -> 0005` cleanly with 100% v1 row preservation.
- C20-A-03 (`0004 -> 0003` & `0003 -> 0002` quota overage rollback):
  * Writing quota ledger created at `0003` with `budget_limit=100`, `app_observed_usage=125`
    (overage `25`), upgraded to `0005`, then `0005 -> 0003 -> 0005` MUST preserve
    `budget_limit=100`, `app_observed_usage=125`, overage `25`, ledger row count, and
    Alembic revision cleanly.
  * Crossing `0003 -> 0002` when incompatible overage (`actual + reserved + unknown > budget`)
    exists MUST fail explicitly BEFORE mutating data or schema (pre-flight guard, not raw
    post-DDL `CheckViolation`), keeping `budget_limit=100`, `actual=125`, `0003` revision,
    and `ck_quota_ledgers_quota_reserved_within_budget` intact.
  * Compatible `0003 -> 0002 -> 0003` (`actual + reserved + unknown <= budget`) MUST pass.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from app._paths import REPO_ROOT
from sqlalchemy.engine import make_url

REV_0002 = "0002_b4_byok_and_quota_tables"
REV_0003 = "0003_quota_overage_decouple"
REV_0004 = "0004_campaign12_integrity_and_speech_meters"
REV_0005 = "0005_sw_api_v2_verticals"

STAMP = datetime(2026, 12, 9, 6, 0, 0, tzinfo=UTC)
SYNTH = "synthetic_input; not an accuracy measurement"


def _resolve_repo_root() -> Path:
    if (REPO_ROOT / "apps" / "api" / "alembic.ini").is_file():
        return REPO_ROOT
    for parent in Path(__file__).resolve().parents:
        if (parent / "apps" / "api" / "alembic.ini").is_file():
            return parent
    raise RuntimeError("Could not locate repo root containing apps/api/alembic.ini.")


def _validate_base_pg_dsn() -> str:
    raw = (os.environ.get("SW_TEST_POSTGRES_DSN") or "").strip()
    if not raw:
        pytest.skip(
            "PG_RUNTIME_BLOCKED: SW_TEST_POSTGRES_DSN is unset; "
            "never probing port 5432 without an explicit disposable PostgreSQL DSN."
        )
    parsed = make_url(raw)
    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(f"SW_TEST_POSTGRES_DSN must use postgresql driver, got {parsed.drivername!r}")
    db_name = (parsed.database or "").lower()
    if not db_name or db_name == "scoring_sw" or ("test" not in db_name and "disposable" not in db_name):
        raise RuntimeError(
            f"Refusing non-disposable PostgreSQL database {parsed.database!r}; must include 'test' or 'disposable'."
        )
    return raw


def _psycopg_dsn(url_str: str) -> str:
    parsed = make_url(url_str)
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)


def _asyncpg_dsn(url_str: str) -> str:
    parsed = make_url(url_str)
    return parsed.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)


@pytest.fixture
def disposable_c21_pg_db() -> Iterator[tuple[str, str]]:
    """Create a fresh empty `c21_ch_test_*` PostgreSQL 16 DB and force-drop it on teardown."""
    base_url = _validate_base_pg_dsn()
    parsed = make_url(base_url)
    db_name = f"c21_ch_test_{uuid4().hex[:10]}"
    admin_pg = _psycopg_dsn(base_url)
    target_asyncpg = _asyncpg_dsn(parsed.set(database=db_name).render_as_string(hide_password=False))
    target_psycopg = _psycopg_dsn(parsed.set(database=db_name).render_as_string(hide_password=False))

    with psycopg.connect(admin_pg, autocommit=True) as conn:
        ver = conn.execute("SELECT version()").fetchone()
        assert ver is not None and ver[0].startswith("PostgreSQL 16."), f"Unexpected PG version: {ver}"
        conn.execute(f'CREATE DATABASE "{db_name}"')
    try:
        yield target_asyncpg, target_psycopg
    finally:
        with psycopg.connect(admin_pg, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def _run_alembic(asyncpg_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    repo_root = _resolve_repo_root()
    env = os.environ.copy()
    env["DATABASE_URL"] = asyncpg_url
    env["SW_TEST_POSTGRES_DSN"] = asyncpg_url
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join([str(repo_root / "apps" / "api"), str(repo_root)])
    return subprocess.run(
        [sys.executable, "-B", "-m", "alembic", "-c", "apps/api/alembic.ini", *args],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def _alembic_rev(psycopg_url: str) -> str | None:
    with psycopg.connect(psycopg_url) as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return str(row[0]) if row else None


def _table_counts(psycopg_url: str, tables: tuple[str, ...]) -> dict[str, int]:
    with psycopg.connect(psycopg_url) as conn:
        return {t: int(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]) for t in tables}


def _insert_user(conn: psycopg.Connection, user_id: str, email: str) -> None:
    conn.execute(
        "INSERT INTO users (id, email, display_name, password_hash, role, locale, is_active, created_at) "
        "VALUES (%s, %s, %s, %s, 'user', 'en', true, %s)",
        (user_id, email, "Synthetic C21 User", "unused-synthetic-hash", STAMP),
    )


@pytest.mark.postgres
def test_c21_a02_pg_0005_downgrade_refuses_populated_v2_speaking_and_preserves_all_rows(
    disposable_c21_pg_db: tuple[str, str],
) -> None:
    """C20-A-02 P1: populated 0005 DB with v1 Task 2 + v2 Speaking Part 1
    and cascaded rows + v2 tables MUST refuse `downgrade 0004` BEFORE destructive DDL/DML
    and preserve 100% of rows at revision `0005_sw_api_v2_verticals`.
    """
    asyncpg_url, pg_url = disposable_c21_pg_db
    up = _run_alembic(asyncpg_url, "upgrade", REV_0005)
    assert up.returncode == 0, up.stderr
    assert _alembic_rev(pg_url) == REV_0005

    uid = "00000000-0000-7000-8000-000000000101"
    sub_v1 = "00000000-0000-7000-8000-000000000102"
    sub_p1 = "00000000-0000-7000-8000-000000000103"
    sub_t1 = "00000000-0000-7000-8000-000000000104"
    ass_v1 = "00000000-0000-7000-8000-000000000105"
    ass_p1 = "00000000-0000-7000-8000-000000000106"
    ass_t1 = "00000000-0000-7000-8000-000000000107"
    job_p1 = "00000000-0000-7000-8000-000000000108"
    audio_id = "00000000-0000-7000-8000-000000000109"
    visual_id = "00000000-0000-7000-8000-000000000110"
    comp_id = "00000000-0000-7000-8000-000000000111"
    receipt_id = "00000000-0000-7000-8000-000000000112"

    ans = f"[{SYNTH}] Synthetic response text."
    sha = "a" * 64

    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "a02-pop@example.invalid")
        conn.execute(
            "INSERT INTO user_preferences (user_id, default_cloud_text_consent, default_cloud_image_consent, "
            "default_cloud_audio_consent, preferred_locale, updated_at) "
            "VALUES (%s, false, false, false, 'en', %s)",
            (uid, STAMP),
        )
        conn.execute(
            "INSERT INTO writing_visual_assets (id, user_id, object_key, media_type, byte_length, sha256, "
            "width_px, height_px, stimulus_kind, created_at) "
            "VALUES (%s, %s, 'visuals/c21-a02.png', 'image/png', 128, %s, 32, 32, 'bar_chart', %s)",
            (visual_id, uid, sha, STAMP),
        )
        conn.execute(
            "INSERT INTO speaking_audio_artifacts (id, user_id, object_key, part, question_version, "
            "source_recording, media_type, byte_length, sha256, duration_ms, duration_verified, "
            "pa_short_audio_eligible, pa_mode_supported, created_at) "
            "VALUES (%s, %s, 'audio/c21-a02.wav', 'part1', 'v1', 'synthetic_fixture', 'audio/wav', "
            "1024, %s, 5000, true, true, 'short_rest', %s)",
            (audio_id, uid, sha, STAMP),
        )
        # v1 Task 2 submission
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at) "
            "VALUES (%s, %s, 'writing', 'task2', 'daily', %s, %s, %s, %s, false, 'en', %s)",
            (sub_v1, uid, f"[{SYNTH}] Task 2", ans, sha, len(ans), STAMP),
        )
        # v2 Academic Task 1 submission with visual asset
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at, module, task_subtype, "
            "stimulus_source, visual_asset_id) "
            "VALUES (%s, %s, 'writing', 'task1', 'daily', %s, %s, %s, %s, false, 'en', %s, "
            "'academic', 'academic_visual_report', 'private_upload', %s)",
            (sub_t1, uid, f"[{SYNTH}] Task 1", ans, sha, len(ans), STAMP, visual_id),
        )
        # v2 Speaking Part 1 submission
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at, speaking_parts_json) "
            "VALUES (%s, %s, 'speaking', 'part1', 'daily', %s, %s, %s, %s, false, 'en', %s, %s)",
            (sub_p1, uid, f"[{SYNTH}] Part 1", ans, sha, len(ans), STAMP, '[{"part":"part1"}]'),
        )
        # Assessments
        conn.execute(
            "INSERT INTO assessments (id, user_id, submission_id, is_materialized, quality, overall_estimate, "
            "limitations_json, created_at) VALUES (%s, %s, %s, true, 'provisional', 6.5, '[]', %s)",
            (ass_v1, uid, sub_v1, STAMP),
        )
        conn.execute(
            "INSERT INTO assessments (id, user_id, submission_id, is_materialized, quality, overall_estimate, "
            "limitations_json, created_at, visual_grounding_json) "
            "VALUES (%s, %s, %s, true, 'provisional', 6.0, '[]', %s, '{\"grounding_status\":\"grounded\"}')",
            (ass_t1, uid, sub_t1, STAMP),
        )
        conn.execute(
            "INSERT INTO assessments (id, user_id, submission_id, is_materialized, limitations_json, created_at, "
            "speaking_transcript_json, model_runs_json) "
            "VALUES (%s, %s, %s, false, '[]', %s, '{\"text\":\"synthetic\"}', '[]')",
            (ass_p1, uid, sub_p1, STAMP),
        )
        conn.execute(
            "INSERT INTO assessment_criteria (assessment_id, position, code, band, rationale) "
            "VALUES (%s, 0, 'FC', 6.0, %s)",
            (ass_p1, f"[{SYNTH}] FC rationale"),
        )
        conn.execute(
            "INSERT INTO assessment_evidence (assessment_id, position, evidence_key, kind, criterion, "
            "start_ms, end_ms, transcript_quote, audio_artifact_id, part, evidence_source, source_model_version) "
            "VALUES (%s, 0, 'ev-p1-1', 'audio', 'FC', 0, 1000, 'synthetic', %s, 'part1', 'asr', 'fixture-v1')",
            (ass_p1, audio_id),
        )
        conn.execute(
            "INSERT INTO assessment_jobs (id, user_id, assessment_id, state, attempt_count, max_attempts, "
            "reconciled_count, created_at, updated_at, pipeline_stage, asr_status, pa_status) "
            "VALUES (%s, %s, %s, 'queued', 0, 3, 0, %s, %s, 'queued', 'not_applicable', 'not_applicable')",
            (job_p1, uid, ass_p1, STAMP, STAMP),
        )
        conn.execute(
            "INSERT INTO outbox_events (event_type, job_id, payload_json, created_at) "
            "VALUES ('assessment.requested', %s, '{}', %s)",
            (job_p1, STAMP),
        )
        conn.execute(
            "INSERT INTO writing_composites (id, user_id, module, task1_assessment_id, task2_assessment_id, "
            "task1_band, task2_band, writing_band_estimate, quality, limitations_json, created_at) "
            "VALUES (%s, %s, 'academic', %s, %s, 6.0, 6.5, 6.5, 'provisional', '[]', %s)",
            (comp_id, uid, ass_t1, ass_v1, STAMP),
        )
        conn.execute(
            "INSERT INTO privacy_receipts (id, user_id_sha256, receipt_kind, status, details_json, created_at) "
            "VALUES (%s, %s, 'export', 'completed', '{}', %s)",
            (receipt_id, sha, STAMP),
        )
        conn.commit()

    tables = (
        "users",
        "submissions",
        "assessments",
        "assessment_criteria",
        "assessment_evidence",
        "assessment_jobs",
        "outbox_events",
        "user_preferences",
        "writing_visual_assets",
        "speaking_audio_artifacts",
        "writing_composites",
        "privacy_receipts",
    )
    before_counts = _table_counts(pg_url, tables)
    assert before_counts == {
        "users": 1,
        "submissions": 3,
        "assessments": 3,
        "assessment_criteria": 1,
        "assessment_evidence": 1,
        "assessment_jobs": 1,
        "outbox_events": 1,
        "user_preferences": 1,
        "writing_visual_assets": 1,
        "speaking_audio_artifacts": 1,
        "writing_composites": 1,
        "privacy_receipts": 1,
    }

    down = _run_alembic(asyncpg_url, "downgrade", REV_0004)
    combined = f"{down.stdout}\n{down.stderr}"
    assert down.returncode != 0, (
        f"Expected 0005->0004 downgrade to REFUSE populated v2 DB before destructive DDL/DML, "
        f"but got rc=0! stdout={down.stdout} stderr={down.stderr}"
    )
    assert "docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md" in combined
    assert "submissions.v2_speaking_tasks=1" in combined
    assert _alembic_rev(pg_url) == REV_0005
    after_counts = _table_counts(pg_url, tables)
    assert after_counts == before_counts, f"Data mutated on refused downgrade: {before_counts} -> {after_counts}"


@pytest.mark.postgres
def test_c21_a02_pg_0005_downgrade_refuses_v2_table_data_even_without_part1_submissions(
    disposable_c21_pg_db: tuple[str, str],
) -> None:
    """C20-A-02 P1: even with zero `part1/part2/part3` submissions, non-empty v2 tables
    (`privacy_receipts` / `user_preferences` / `writing_visual_assets` / `speaking_audio_artifacts` /
    `writing_composites`) or populated v2 columns MUST refuse `0005 -> 0004` without data loss.
    """
    asyncpg_url, pg_url = disposable_c21_pg_db
    up = _run_alembic(asyncpg_url, "upgrade", REV_0005)
    assert up.returncode == 0, up.stderr

    uid = "00000000-0000-7000-8000-000000000201"
    receipt_id = "00000000-0000-7000-8000-000000000202"
    sub_id = "00000000-0000-7000-8000-000000000203"
    ans = f"[{SYNTH}] Task 2 with non-default v2 column."
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "a02-v2tbl@example.invalid")
        conn.execute(
            "INSERT INTO privacy_receipts (id, user_id_sha256, receipt_kind, status, details_json, created_at) "
            "VALUES (%s, %s, 'delete', 'completed', '{}', %s)",
            (receipt_id, "b" * 64, STAMP),
        )
        conn.commit()

    down = _run_alembic(asyncpg_url, "downgrade", REV_0004)
    assert down.returncode != 0, (
        "Expected 0005->0004 downgrade to REFUSE when v2 table `privacy_receipts` has rows, but got rc=0!"
    )
    assert "privacy_receipts=1" in f"{down.stdout}\n{down.stderr}"
    assert _alembic_rev(pg_url) == REV_0005
    assert _table_counts(pg_url, ("users", "privacy_receipts")) == {"users": 1, "privacy_receipts": 1}

    # Also verify populated v2 column on a v1 `task2` submission refuses when all 5 v2 tables are empty
    with psycopg.connect(pg_url) as conn:
        conn.execute("DELETE FROM privacy_receipts")
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, consent_cloud_image, locale, created_at) "
            "VALUES (%s, %s, 'writing', 'task2', 'daily', %s, %s, %s, %s, false, true, 'en', %s)",
            (sub_id, uid, f"[{SYNTH}] Prompt", ans, "d" * 64, len(ans), STAMP),
        )
        conn.commit()

    down_col = _run_alembic(asyncpg_url, "downgrade", REV_0004)
    assert down_col.returncode != 0, (
        "Expected 0005->0004 downgrade to REFUSE when v1 submission carries non-default v2 column!"
    )
    assert "submissions.v2_columns=1" in f"{down_col.stdout}\n{down_col.stderr}"
    assert _alembic_rev(pg_url) == REV_0005
    assert _table_counts(pg_url, ("users", "submissions")) == {"users": 1, "submissions": 1}


@pytest.mark.postgres
def test_c21_a02_pg_0005_downgrade_0004_compatible_empty_and_v1_only_passes(
    disposable_c21_pg_db: tuple[str, str],
) -> None:
    """C20-A-02 positive control: empty DB and compatible v1-only DB (`task2`, no v2 rows/columns)
    MUST pass `0005 -> 0004 -> 0005` cleanly and preserve 100% of v1 rows.
    """
    asyncpg_url, pg_url = disposable_c21_pg_db

    # 1. Empty DB roundtrip 0005 -> 0004 -> 0005
    assert _run_alembic(asyncpg_url, "upgrade", REV_0005).returncode == 0
    assert _run_alembic(asyncpg_url, "downgrade", REV_0004).returncode == 0
    assert _alembic_rev(pg_url) == REV_0004

    # 2. Seed v1-only rows at 0004
    uid = "00000000-0000-7000-8000-000000000301"
    sub_id = "00000000-0000-7000-8000-000000000302"
    ass_id = "00000000-0000-7000-8000-000000000303"
    job_id = "00000000-0000-7000-8000-000000000304"
    ans = f"[{SYNTH}] v1 Task 2 essay preserved across 0005->0004->0005."
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "a02-v1only@example.invalid")
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at) "
            "VALUES (%s, %s, 'writing', 'task2', 'daily', %s, %s, %s, %s, false, 'en', %s)",
            (sub_id, uid, f"[{SYNTH}] v1 Prompt", ans, "c" * 64, len(ans), STAMP),
        )
        conn.execute(
            "INSERT INTO assessments (id, user_id, submission_id, is_materialized, limitations_json, created_at) "
            "VALUES (%s, %s, %s, false, '[]', %s)",
            (ass_id, uid, sub_id, STAMP),
        )
        conn.execute(
            "INSERT INTO assessment_jobs (id, user_id, assessment_id, state, attempt_count, max_attempts, "
            "reconciled_count, created_at, updated_at) VALUES (%s, %s, %s, 'queued', 0, 3, 0, %s, %s)",
            (job_id, uid, ass_id, STAMP, STAMP),
        )
        conn.execute(
            "INSERT INTO outbox_events (event_type, job_id, payload_json, created_at) "
            "VALUES ('assessment.requested', %s, '{}', %s)",
            (job_id, STAMP),
        )
        conn.commit()

    # 3. Upgrade 0004 -> 0005 -> downgrade 0004 -> upgrade 0005
    assert _run_alembic(asyncpg_url, "upgrade", REV_0005).returncode == 0
    assert _alembic_rev(pg_url) == REV_0005
    down_v1 = _run_alembic(asyncpg_url, "downgrade", REV_0004)
    assert down_v1.returncode == 0, down_v1.stderr
    assert _alembic_rev(pg_url) == REV_0004
    reup_v1 = _run_alembic(asyncpg_url, "upgrade", REV_0005)
    assert reup_v1.returncode == 0, reup_v1.stderr
    assert _alembic_rev(pg_url) == REV_0005

    v1_tables = ("users", "submissions", "assessments", "assessment_jobs", "outbox_events")
    assert _table_counts(pg_url, v1_tables) == dict.fromkeys(v1_tables, 1)


@pytest.mark.postgres
def test_c21_a03_pg_0005_to_0003_to_0005_preserves_overage_budget_limit(
    disposable_c21_pg_db: tuple[str, str],
) -> None:
    """C20-A-03 P2: writing ledger created at `0003` with `budget_limit=100`,
    `app_observed_usage=125` (overage `25`), upgraded to `0005`, then `0005 -> 0003 -> 0005`
    MUST preserve `budget_limit=100`, `actual=125`, `overage=25`, ledger row count, and revision.
    """
    asyncpg_url, pg_url = disposable_c21_pg_db
    assert _run_alembic(asyncpg_url, "upgrade", REV_0003).returncode == 0
    assert _alembic_rev(pg_url) == REV_0003

    uid = "00000000-0000-7000-8000-000000000401"
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "a03-overage@example.invalid")
        conn.execute(
            "INSERT INTO quota_ledgers (stable_resource_key, modality_meter, period_bucket, user_id, "
            "budget_limit, app_observed_usage, reserved_usage, unknown_reconcile_usage, active_in_flight, "
            "max_concurrent, updated_at) "
            "VALUES ('provider:groq-c21', 'writing_text', '2026-12-09', %s, 100, 125, 0, 0, 0, 2, %s)",
            (uid, STAMP),
        )
        conn.commit()

    def _read_ledgers() -> list[tuple[int, int, int, int, int]]:
        with psycopg.connect(pg_url) as conn:
            return [
                tuple(int(x) for x in r)
                for r in conn.execute(
                    "SELECT budget_limit, app_observed_usage, reserved_usage, "
                    "unknown_reconcile_usage, active_in_flight FROM quota_ledgers ORDER BY id"
                ).fetchall()
            ]

    up_head = _run_alembic(asyncpg_url, "upgrade", REV_0005)
    assert up_head.returncode == 0, up_head.stderr
    assert _alembic_rev(pg_url) == REV_0005
    assert _read_ledgers() == [(100, 125, 0, 0, 0)]

    down_0003 = _run_alembic(asyncpg_url, "downgrade", REV_0003)
    assert down_0003.returncode == 0, down_0003.stderr
    assert _alembic_rev(pg_url) == REV_0003
    at_0003 = _read_ledgers()
    assert at_0003 == [(100, 125, 0, 0, 0)], (
        f"0005->0003 mutated writing quota budget_limit! Expected [(100, 125, 0, 0, 0)], got {at_0003}"
    )
    assert at_0003[0][1] - at_0003[0][0] == 25

    reup_head = _run_alembic(asyncpg_url, "upgrade", REV_0005)
    assert reup_head.returncode == 0, reup_head.stderr
    assert _alembic_rev(pg_url) == REV_0005
    at_head_again = _read_ledgers()
    assert at_head_again == [(100, 125, 0, 0, 0)], (
        f"0003->0005 re-upgrade lost original budget_limit! Got {at_head_again}"
    )


@pytest.mark.postgres
def test_c21_a03_pg_0003_to_0002_refuses_incompatible_overage_before_ddl_and_allows_compatible(
    disposable_c21_pg_db: tuple[str, str],
) -> None:
    """C20-A-03 P2:
    1. Crossing `0003 -> 0002` (or `0005 -> 0002`) with incompatible decoupled overage
       (`actual + reserved + unknown > budget_limit`) MUST fail via explicit pre-flight guard
       BEFORE mutating data or running constraint DDL, preserving `(100, 125)` and schema.
    2. Compatible `0003 -> 0002 -> 0003` (`actual + reserved + unknown <= budget_limit`) MUST pass.
    """
    asyncpg_url, pg_url = disposable_c21_pg_db
    assert _run_alembic(asyncpg_url, "upgrade", REV_0003).returncode == 0

    uid = "00000000-0000-7000-8000-000000000501"
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "a03-cross0002@example.invalid")
        conn.execute(
            "INSERT INTO quota_ledgers (stable_resource_key, modality_meter, period_bucket, user_id, "
            "budget_limit, app_observed_usage, reserved_usage, unknown_reconcile_usage, active_in_flight, "
            "max_concurrent, updated_at) "
            "VALUES ('provider:groq-cross', 'writing_text', '2026-12-09', %s, 100, 125, 0, 0, 0, 2, %s)",
            (uid, STAMP),
        )
        conn.commit()

    # 1. Incompatible 0003 -> 0002 must fail BEFORE DDL (not via raw PG CheckViolation after DROP CONSTRAINT)
    down_0002 = _run_alembic(asyncpg_url, "downgrade", REV_0002)
    combined = f"{down_0002.stdout}\n{down_0002.stderr}"
    assert down_0002.returncode != 0, "Expected 0003->0002 with overage (125 > 100) to fail"
    assert "CheckViolation" not in combined and "violated by some row" not in combined, (
        f"0003->0002 failed only after attempting constraint DDL instead of explicit pre-flight check:\n{combined}"
    )
    assert "quota_ledgers.decoupled_overage=1" in combined
    assert "docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md" in combined
    assert _alembic_rev(pg_url) == REV_0003
    with psycopg.connect(pg_url) as conn:
        row = conn.execute(
            "SELECT budget_limit, app_observed_usage FROM quota_ledgers"
        ).fetchone()
        assert row == (100, 125)
        constraints = {
            r[0]
            for r in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid = 'quota_ledgers'::regclass AND contype = 'c'"
            ).fetchall()
        }
        assert "ck_quota_ledgers_quota_reserved_within_budget" in constraints

    # 2. Compatible state (actual=80, reserved=10 <= budget=100) passes 0003 -> 0002 -> 0003 cleanly
    with psycopg.connect(pg_url) as conn:
        conn.execute(
            "UPDATE quota_ledgers SET app_observed_usage = 80, reserved_usage = 10 WHERE user_id = %s",
            (uid,),
        )
        conn.commit()

    ok_0002 = _run_alembic(asyncpg_url, "downgrade", REV_0002)
    assert ok_0002.returncode == 0, ok_0002.stderr
    assert _alembic_rev(pg_url) == REV_0002
    ok_0003 = _run_alembic(asyncpg_url, "upgrade", REV_0003)
    assert ok_0003.returncode == 0, ok_0003.stderr
    assert _alembic_rev(pg_url) == REV_0003
    with psycopg.connect(pg_url) as conn:
        row2 = conn.execute(
            "SELECT budget_limit, app_observed_usage, reserved_usage FROM quota_ledgers"
        ).fetchone()
        assert row2 == (100, 80, 10)
