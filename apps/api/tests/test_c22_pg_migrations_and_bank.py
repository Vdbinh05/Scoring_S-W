"""Campaign 22 PostgreSQL 16 migration (`0006_c22_custom_practice`), rollback refusal,
and owner-scoped Custom Question Bank + Speaking audio binding + privacy erasure tests.

Uses strictly disposable `c22_pg_test_*` PostgreSQL 16 databases via `SW_TEST_POSTGRES_DSN`
and standard Alembic CLI (`python -B -m alembic -c apps/api/alembic.ini ...`).
NEVER probes TCP port 5432 without an explicit `SW_TEST_POSTGRES_DSN`.
"""
from __future__ import annotations

import hashlib
import os
import struct
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.main import create_app
from sqlalchemy.engine import make_url

REV_0005 = "0005_sw_api_v2_verticals"
REV_0006 = "0006_c22_custom_practice"
REV_0007 = "0007_c22_speaking_binding"

STAMP = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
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
    return make_url(url_str).set(drivername="postgresql").render_as_string(hide_password=False)


def _asyncpg_dsn(url_str: str) -> str:
    return make_url(url_str).set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)


@pytest.fixture
def disposable_c22_pg_db() -> Iterator[tuple[str, str]]:
    """Create a fresh empty `c22_pg_test_*` PostgreSQL 16 DB and force-drop it on teardown."""
    base_url = _validate_base_pg_dsn()
    parsed = make_url(base_url)
    db_name = f"c22_pg_test_{uuid4().hex[:10]}"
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
        (user_id, email, "Synthetic C22 User", "unused-synthetic-hash", STAMP),
    )


def _minimal_wav_bytes() -> bytes:
    num_frames = 16000
    pcm = b"\x01\x00" * num_frames
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(pcm),
        )
        + pcm
    )


async def _login_v2(client: httpx.AsyncClient, email: str, password: str) -> str:
    csrf_pre = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    r = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf_pre},
        json={"email": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


@pytest.mark.postgres
def test_c22_pg_0006_empty_roundtrip_upgrade_downgrade_upgrade(
    disposable_c22_pg_db: tuple[str, str],
) -> None:
    """Empty PG16 DB must round-trip between 0006 and 0005."""
    asyncpg_url, pg_url = disposable_c22_pg_db

    up1 = _run_alembic(asyncpg_url, "upgrade", REV_0006)
    assert up1.returncode == 0, up1.stderr
    assert _alembic_rev(pg_url) == REV_0006

    with psycopg.connect(pg_url) as conn:
        tbl = conn.execute("SELECT to_regclass('public.user_questions')").fetchone()
        assert tbl is not None and tbl[0] == "user_questions"

    down = _run_alembic(asyncpg_url, "downgrade", REV_0005)
    assert down.returncode == 0, down.stderr
    assert _alembic_rev(pg_url) == REV_0005

    with psycopg.connect(pg_url) as conn:
        tbl_after = conn.execute("SELECT to_regclass('public.user_questions')").fetchone()
        assert tbl_after is not None and tbl_after[0] is None

    up2 = _run_alembic(asyncpg_url, "upgrade", REV_0006)
    assert up2.returncode == 0, up2.stderr
    assert _alembic_rev(pg_url) == REV_0006


@pytest.mark.postgres
def test_c22_pg_populated_0005_upgrades_cleanly_to_0006_and_downgrades_if_no_c22_data(
    disposable_c22_pg_db: tuple[str, str],
) -> None:
    """Populated `0005` C21 DB (users, v2 submissions, quota overage ledger) upgrades to `0006`
    preserving 100% of rows and can cleanly roll back to `0005` while no C22 data is written.
    """
    asyncpg_url, pg_url = disposable_c22_pg_db
    assert _run_alembic(asyncpg_url, "upgrade", REV_0005).returncode == 0
    assert _alembic_rev(pg_url) == REV_0005

    uid = "00000000-0000-7000-8000-000000000901"
    sub_id = "00000000-0000-7000-8000-000000000902"
    ans = f"[{SYNTH}] Existing C21 Writing essay."
    sha = hashlib.sha256(ans.encode("utf-8")).hexdigest()

    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "c22-mig@example.invalid")
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at) "
            "VALUES (%s, %s, 'writing', 'task2', 'daily', %s, %s, %s, %s, false, 'en', %s)",
            (sub_id, uid, f"[{SYNTH}] C21 Prompt", ans, sha, len(ans), STAMP),
        )
        conn.execute(
            "INSERT INTO quota_ledgers (stable_resource_key, modality_meter, period_bucket, user_id, "
            "budget_limit, app_observed_usage, reserved_usage, unknown_reconcile_usage, active_in_flight, "
            "max_concurrent, updated_at) "
            "VALUES ('provider:groq-c22', 'writing_text', '2026-12-09', %s, 100, 125, 0, 0, 0, 2, %s)",
            (uid, STAMP),
        )
        conn.commit()

    up_0006 = _run_alembic(asyncpg_url, "upgrade", REV_0006)
    assert up_0006.returncode == 0, up_0006.stderr
    assert _alembic_rev(pg_url) == REV_0006

    with psycopg.connect(pg_url) as conn:
        sub_row = conn.execute(
            "SELECT prompt, assessment_scope, question_source, custom_question_id, prompt_snapshot_json "
            "FROM submissions WHERE id = %s",
            (sub_id,),
        ).fetchone()
        assert sub_row == (f"[{SYNTH}] C21 Prompt", None, None, None, None)
        q_row = conn.execute(
            "SELECT budget_limit, app_observed_usage FROM quota_ledgers WHERE user_id = %s",
            (uid,),
        ).fetchone()
        assert q_row == (100, 125)

    # Zero C22 data written yet -> 0006 -> 0005 -> 0006 roundtrip succeeds cleanly
    down_0005 = _run_alembic(asyncpg_url, "downgrade", REV_0005)
    assert down_0005.returncode == 0, down_0005.stderr
    assert _alembic_rev(pg_url) == REV_0005
    reup_0006 = _run_alembic(asyncpg_url, "upgrade", REV_0006)
    assert reup_0006.returncode == 0, reup_0006.stderr
    assert _alembic_rev(pg_url) == REV_0006


@pytest.mark.postgres
def test_c22_pg_0006_downgrade_refuses_populated_c22_data_before_ddl(
    disposable_c22_pg_db: tuple[str, str],
) -> None:
    """Populated C22 DB (`user_questions`, C22 `submissions` columns, C22 `speaking_audio_artifacts`
    columns) MUST fail closed on `downgrade 0005_sw_api_v2_verticals` BEFORE any DDL/DML and
    preserve 100% of rows at revision `0006_c22_custom_practice`.
    """
    asyncpg_url, pg_url = disposable_c22_pg_db
    assert _run_alembic(asyncpg_url, "upgrade", REV_0006).returncode == 0
    assert _alembic_rev(pg_url) == REV_0006

    uid = "00000000-0000-7000-8000-000000000911"
    qid = "00000000-0000-7000-8000-000000000912"
    sub_id = "00000000-0000-7000-8000-000000000913"
    aud_id = "00000000-0000-7000-8000-000000000914"
    ans = f"[{SYNTH}] C22 custom speaking answer."
    sha = hashlib.sha256(ans.encode("utf-8")).hexdigest()

    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, uid, "c22-refuse@example.invalid")
        conn.execute(
            "INSERT INTO user_questions (id, user_id, skill, task, title, prompt, tags_json, "
            "is_archived, created_at, updated_at) "
            "VALUES (%s, %s, 'speaking', 'part1', 'C22 Q', %s, '[\"c22\"]', false, %s, %s)",
            (qid, uid, f"[{SYNTH}] Tell me about reading.", STAMP, STAMP),
        )
        conn.execute(
            "INSERT INTO speaking_audio_artifacts (id, user_id, object_key, part, question_version, "
            "source_recording, media_type, byte_length, sha256, duration_ms, duration_verified, "
            "pa_short_audio_eligible, pa_mode_supported, created_at, custom_question_id, "
            "question_item_id, question_text_sha256) "
            "VALUES (%s, %s, 'audio/c22.wav', 'part1', 'v1', 'synthetic_fixture', 'audio/wav', "
            "1024, %s, 5000, true, true, 'short_rest', %s, %s, 'q1', %s)",
            (aud_id, uid, sha, STAMP, qid, sha),
        )
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at, assessment_scope, "
            "question_source, custom_question_id, question_item_id, prompt_snapshot_json) "
            "VALUES (%s, %s, 'speaking', 'part1', 'daily', %s, %s, %s, %s, false, 'en', %s, "
            "'single_question', 'custom_saved', %s, 'q1', '{\"question_source\":\"custom_saved\"}')",
            (sub_id, uid, f"[{SYNTH}] Part 1 Q1", ans, sha, len(ans), STAMP, qid),
        )
        conn.commit()

    tables = ("users", "user_questions", "speaking_audio_artifacts", "submissions")
    before = _table_counts(pg_url, tables)
    assert before == {"users": 1, "user_questions": 1, "speaking_audio_artifacts": 1, "submissions": 1}

    down = _run_alembic(asyncpg_url, "downgrade", REV_0005)
    combined = f"{down.stdout}\n{down.stderr}"
    assert down.returncode != 0, f"Expected 0006->0005 downgrade to refuse populated C22 DB, got rc=0!\n{combined}"
    assert "user_questions=1" in combined
    assert "submissions.c22_columns=1" in combined
    assert "speaking_audio_artifacts.c22_columns=1" in combined
    assert _alembic_rev(pg_url) == REV_0006
    assert _table_counts(pg_url, tables) == before


@pytest.mark.postgres
def test_c22_pg_0007_keeps_legacy_upload_and_guards_populated_downgrade(
    disposable_c22_pg_db: tuple[str, str],
) -> None:
    asyncpg_url, pg_url = disposable_c22_pg_db
    old = _run_alembic(asyncpg_url, "upgrade", REV_0006)
    assert old.returncode == 0, old.stderr

    user_id = str(uuid4())
    artifact_id = str(uuid4())
    sha = hashlib.sha256(_minimal_wav_bytes()).hexdigest()
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, user_id, "c22-binding@example.invalid")
        conn.execute(
            "INSERT INTO speaking_audio_artifacts (id, user_id, object_key, part, question_version, "
            "source_recording, media_type, byte_length, sha256, duration_ms, duration_verified, "
            "pa_short_audio_eligible, pa_mode_supported, created_at) "
            "VALUES (%s, %s, 'legacy.wav', 'part1', 'v1', 'synthetic_fixture', 'audio/wav', "
            "32044, %s, 1000, true, true, 'short_rest', %s)",
            (artifact_id, user_id, sha, STAMP),
        )

    up = _run_alembic(asyncpg_url, "upgrade", REV_0007)
    assert up.returncode == 0, up.stderr
    assert _alembic_rev(pg_url) == REV_0007
    with psycopg.connect(pg_url) as conn:
        row = conn.execute(
            "SELECT id, sha256, single_question_binding_json FROM speaking_audio_artifacts"
        ).fetchone()
        assert row == (artifact_id, sha, None)

    clean_down = _run_alembic(asyncpg_url, "downgrade", REV_0006)
    assert clean_down.returncode == 0, clean_down.stderr
    assert _alembic_rev(pg_url) == REV_0006
    with psycopg.connect(pg_url) as conn:
        assert conn.execute("SELECT id, sha256 FROM speaking_audio_artifacts").fetchone() == (artifact_id, sha)

    reup = _run_alembic(asyncpg_url, "upgrade", REV_0007)
    assert reup.returncode == 0, reup.stderr
    with psycopg.connect(pg_url) as conn:
        conn.execute("UPDATE speaking_audio_artifacts SET single_question_binding_json = '{}'")

    guarded_down = _run_alembic(asyncpg_url, "downgrade", REV_0006)
    assert guarded_down.returncode != 0
    assert "verified single-question audio bindings exist" in guarded_down.stderr
    assert _alembic_rev(pg_url) == REV_0007
    with psycopg.connect(pg_url) as conn:
        row = conn.execute(
            "SELECT id, sha256, single_question_binding_json FROM speaking_audio_artifacts"
        ).fetchone()
        assert row == (artifact_id, sha, "{}")


@pytest.mark.postgres
async def test_c22_pg_end_to_end_question_bank_submission_audio_binding_and_privacy_erasure(
    disposable_c22_pg_db: tuple[str, str],
    tmp_path: Path,
) -> None:
    """Real PG16 + asyncpg FastAPI walkthrough:
    1. Owner-scoped My Question Bank CRUD + anti-BOLA (`404`) + catalog read-only (`403`).
    2. Speaking single-question audio binding (`custom_question_id`, `question_item_id`, `question_text_sha256`).
    3. Deleting the custom question preserves the historical submission's immutable `prompt_snapshot`.
    4. `POST /api/v2/privacy/export` includes `custom_questions` (`metadata_only`).
    5. `POST /api/v2/privacy/delete` durably deletes remaining `user_questions` rows on PG16.
    """
    asyncpg_url, pg_url = disposable_c22_pg_db
    up = _run_alembic(asyncpg_url, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=asyncpg_url, create_schema_if_sqlite=False)
    }
    u1 = accounts["learner1@example.invalid"]
    u2 = accounts["learner2@example.invalid"]

    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=asyncpg_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_PRIVACY_SELF_SERVICE=True,
    )
    app = create_app(cfg)
    try:
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as c1,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", headers={"X-SW-API-Profile": "custom-practice-v1"}) as c2,
        ):
            csrf1 = await _login_v2(c1, u1["email"], u1["password"])
            csrf2 = await _login_v2(c2, u2["email"], u2["password"])

            q1_text = f"[{SYNTH}] What kind of music do you enjoy listening to?"
            # 1. Create custom Part 1 Speaking question set
            r_create = await c1.post(
                "/api/v2/questions",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-q-create-1"},
                json={
                    "skill": "speaking",
                    "task": "part1",
                    "title": "PG16 Music Set",
                    "prompt": f"[{SYNTH}] Part 1 custom set about music.",
                    "speaking_context": {
                        "questions": [{"question_item_id": "q1", "position": 1, "text": q1_text}],
                    },
                    "tags": ["music", "pg16"],
                },
            )
            assert r_create.status_code == 201, r_create.text
            qid = r_create.json()["question_id"]

            # Also create a second custom question to verify privacy/export + privacy/delete
            r_create2 = await c1.post(
                "/api/v2/questions",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-q-create-2"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "module": "academic",
                    "task_subtype": "academic_essay",
                    "title": "PG16 Writing Custom",
                    "prompt": f"[{SYNTH}] Discuss remote learning trade-offs.",
                    "tags": ["education"],
                },
            )
            assert r_create2.status_code == 201, r_create2.text
            qid2 = r_create2.json()["question_id"]

            # Anti-BOLA: User 2 cannot read/patch/delete User 1's custom question
            assert (await c2.get(f"/api/v2/questions/{qid}")).status_code == 404
            assert (
                await c2.patch(
                    f"/api/v2/questions/{qid}",
                    headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "pg-c22-bola-patch"},
                    json={"title": "Hijacked"},
                )
            ).status_code == 404
            assert (await c2.delete(f"/api/v2/questions/{qid}", headers={"X-CSRF-Token": csrf2})).status_code == 404

            # Catalog question is read-only -> 403
            r_cat = await c1.get("/api/v2/questions?source=catalog")
            assert r_cat.status_code == 200
            cat_id = r_cat.json()["items"][0]["question_id"]
            r_cat_del = await c1.delete(f"/api/v2/questions/{cat_id}", headers={"X-CSRF-Token": csrf1})
            assert r_cat_del.status_code == 403
            assert r_cat_del.json()["error"]["code"] == "catalog_question_read_only"

            # 2. Upload Speaking audio bound to qid + q1 + q1_text
            r_aud = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-aud-1"},
                files={"file": ("p1_q1.wav", _minimal_wav_bytes(), "audio/wav")},
                data={
                    "part": "part1",
                    "source_recording": "synthetic_fixture",
                    "custom_question_id": qid,
                    "question_item_id": "q1",
                    "question_text": q1_text,
                },
            )
            assert r_aud.status_code == 201, r_aud.text
            aud_body = r_aud.json()
            assert aud_body["custom_question_id"] == qid
            assert aud_body["question_item_id"] == "q1"
            assert aud_body["question_text_sha256"] == hashlib.sha256(q1_text.encode("utf-8")).hexdigest()

            # Create single_question Speaking submission
            r_sub = await c1.post(
                "/api/v2/speaking/submissions",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-sub-1"},
                json={
                    "task": "part1",
                    "mode": "daily",
                    "assessment_scope": "single_question",
                    "custom_question_id": qid,
                    "parts": [
                        {
                            "part": "part1",
                            "prompt": q1_text,
                            "audio_artifact_id": aud_body["audio_artifact_id"],
                            "question_item_id": "q1",
                        }
                    ],
                    "consent": {"cloud_text": False, "cloud_audio": False},
                },
            )
            assert r_sub.status_code == 201, r_sub.text
            sub_id = r_sub.json()["submission_id"]

            # 3. Delete qid -> historical submission keeps immutable prompt_snapshot & assessment_scope
            r_del_q = await c1.delete(f"/api/v2/questions/{qid}", headers={"X-CSRF-Token": csrf1})
            assert r_del_q.status_code == 200, r_del_q.text
            r_sub_after = await c1.get(f"/api/v2/submissions/{sub_id}")
            assert r_sub_after.status_code == 200, r_sub_after.text
            sub_snap = r_sub_after.json()
            assert sub_snap["assessment_scope"] == "single_question"
            snap = sub_snap["prompt_snapshot"]
            assert snap is not None and snap["question_source"] == "custom_saved"

            # 4. Privacy export includes remaining custom question qid2
            r_exp = await c1.post(
                "/api/v2/privacy/export",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-exp-1"},
            )
            assert r_exp.status_code == 200, r_exp.text
            exp_body = r_exp.json()
            assert exp_body["custom_questions_count"] == 1
            assert [q["question_id"] for q in exp_body["custom_questions"]] == [qid2]

            # 5. Privacy delete durably deletes user_questions for u1 on PG16
            r_erase = await c1.post(
                "/api/v2/privacy/delete",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "pg-c22-del-1"},
                json={"current_password": u1["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert r_erase.status_code == 200, r_erase.text
            assert r_erase.json()["status"] == "erased"

        with psycopg.connect(pg_url) as conn:
            rem = conn.execute("SELECT count(*) FROM user_questions").fetchone()
            assert rem is not None and int(rem[0]) == 0
    finally:
        await app.state.engine.dispose()


@pytest.mark.postgres
def test_f05_pg_0008_preserves_old_assessment_and_guards_populated_evidence(
    disposable_c22_pg_db: tuple[str, str],
) -> None:
    asyncpg_url, pg_url = disposable_c22_pg_db
    revision = "0008_c22_visual_evidence"
    previous = _run_alembic(asyncpg_url, "upgrade", REV_0007)
    assert previous.returncode == 0, previous.stderr

    user_id, submission_id, assessment_id = (str(uuid4()) for _ in range(3))
    answer = f"[{SYNTH}] Compare the existing data."
    digest = hashlib.sha256(answer.encode()).hexdigest()
    summary = '{"stimulus_source":"none","grounding_status":"missing_visual_incomplete","verified_facts_count":0}'
    with psycopg.connect(pg_url) as conn:
        _insert_user(conn, user_id, "f05-migration@example.invalid")
        conn.execute(
            "INSERT INTO submissions (id, user_id, skill, task, mode, prompt, answer, answer_sha256, "
            "answer_code_points, consent_cloud_text, locale, created_at) "
            "VALUES (%s, %s, 'writing', 'task1', 'daily', %s, %s, %s, %s, false, 'en', %s)",
            (submission_id, user_id, f"[{SYNTH}] Summarise the data.", answer, digest, len(answer), STAMP),
        )
        conn.execute(
            "INSERT INTO assessments (id, user_id, submission_id, is_materialized, quality, "
            "limitations_json, visual_grounding_json, created_at) "
            "VALUES (%s, %s, %s, true, 'incomplete', '[]', %s, %s)",
            (assessment_id, user_id, submission_id, summary, STAMP),
        )

    upgrade = _run_alembic(asyncpg_url, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr
    assert _alembic_rev(pg_url) == revision
    with psycopg.connect(pg_url) as conn:
        assert conn.execute(
            "SELECT visual_grounding_json, visual_source_evidence_json FROM assessments WHERE id=%s",
            (assessment_id,),
        ).fetchone() == (summary, None)

    clean = _run_alembic(asyncpg_url, "downgrade", REV_0007)
    assert clean.returncode == 0, clean.stderr
    assert _alembic_rev(pg_url) == REV_0007
    with psycopg.connect(pg_url) as conn:
        assert conn.execute(
            "SELECT visual_grounding_json FROM assessments WHERE id=%s", (assessment_id,),
        ).fetchone() == (summary,)

    reup = _run_alembic(asyncpg_url, "upgrade", revision)
    assert reup.returncode == 0, reup.stderr
    evidence = '{"fixture":"synthetic_input; not an accuracy measurement"}'
    with psycopg.connect(pg_url) as conn:
        conn.execute("UPDATE assessments SET visual_source_evidence_json=%s WHERE id=%s", (evidence, assessment_id))

    blocked = _run_alembic(asyncpg_url, "downgrade", REV_0007)
    assert blocked.returncode != 0
    assert "verified private visual evidence exists" in blocked.stderr
    assert _alembic_rev(pg_url) == revision
    with psycopg.connect(pg_url) as conn:
        assert conn.execute(
            "SELECT visual_grounding_json, visual_source_evidence_json FROM assessments WHERE id=%s",
            (assessment_id,),
        ).fetchone() == (summary, evidence)
