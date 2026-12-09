"""C22R-F07 isolated regressions using synthetic input only."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import AssessmentJob, PrivacyReceipt, WritingVisualAsset
from app.main import create_app
from app.worker import create_worker_from_settings
from sqlalchemy import event, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.util.concurrency import await_only
from test_c22_pg_migrations_and_bank import _run_alembic
from test_c22_pg_migrations_and_bank import disposable_c22_pg_db as disposable_c22_pg_db

from services.storage.image_guards import synthesize_minimal_png

SYNTH = "synthetic_input; not an accuracy measurement"
PROFILE = {"X-SW-API-Profile": "custom-practice-v1"}
WRITING = {
    "module": "academic",
    "task": "task1",
    "task_subtype": "academic_visual_report",
    "mode": "daily",
    "answer": f"[{SYNTH}] Overall, traffic rose in the first period and fell in the second.",
    "consent": {"cloud_text": False, "cloud_image": False},
}
QUESTION = {
    "skill": "writing",
    "module": "academic",
    "task": "task1",
    "prompt": f"[{SYNTH}] Describe the traffic chart.",
}
HTTP_ACTOR: ContextVar[str | None] = ContextVar("visual_race_actor", default=None)


class Learner:
    def __init__(self, client: httpx.AsyncClient, csrf: str, account: dict[str, str]) -> None:
        self.client = client
        self.csrf = csrf
        self.account = account

    async def request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        *,
        actor: str | None = None,
        **kwargs,
    ) -> httpx.Response:
        token = HTTP_ACTOR.set(actor)
        try:
            return await self.client.request(
                method,
                path if path.startswith("/api/") else f"/api/v2/{path}",
                headers={**PROFILE, "X-CSRF-Token": self.csrf, "Idempotency-Key": uuid4().hex},
                json=payload,
                **kwargs,
            )
        finally:
            HTTP_ACTOR.reset(token)

    async def checked(self, method: str, path: str, status: int, payload: dict | None = None, **kwargs) -> dict:
        result = await self.request(method, path, payload, **kwargs)
        assert result.status_code == status, result.text
        return result.json()

    async def upload(self) -> str:
        result = await self.checked(
            "POST", "writing/visual-assets", 201,
            files={"file": ("synthetic_chart.png", synthesize_minimal_png(48, 36), "image/png")},
            data={"metadata_json": json.dumps({"stimulus_kind": "line_graph"})},
        )
        return result["visual_asset_id"]


async def login(client: httpx.AsyncClient, account: dict[str, str]) -> Learner:
    csrf = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
    response = await client.post(
        "/api/v2/auth/login",
        headers={"X-CSRF-Token": csrf},
        json={"email": account["email"], "password": account["password"]},
    )
    assert response.status_code == 200, response.text
    return Learner(client, response.json()["csrf_token"], account)


@pytest_asyncio.fixture
async def visual_app(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator:
    if request.node.get_closest_marker("postgres"):
        dsn = os.environ.get("SW_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("SW_TEST_POSTGRES_DSN unset")
        url = make_url(dsn)
        assert url.drivername.startswith("postgresql")
        assert url.host == "127.0.0.1" and url.port
        assert url.database and any(label in url.database.lower() for label in ("test", "disposable"))
        dsn, _ = request.getfixturevalue("disposable_c22_pg_db")
        migration = _run_alembic(dsn, "upgrade", "head")
        assert migration.returncode == 0, migration.stderr
    else:
        dsn = f"sqlite+aiosqlite:///{(tmp_path / 'visual-test.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        COOKIE_SECURE=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_WRITING_TASK1_LOCAL_VERTICAL=True,
        PRIVATE_STORAGE_DIR=tmp_path / "private",
    )
    app = create_app(settings)
    try:
        async with app.state.engine.begin() as conn:
            if dsn.startswith("sqlite"):
                await conn.run_sync(Base.metadata.create_all)
            else:
                assert (await conn.scalar(text("SHOW server_version"))).startswith("16.")
        accounts = await seed_ephemeral_dev_users(database_url=dsn, app_env="test")
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_a,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_b,
        ):
            yield app, settings, await login(client_a, accounts[0]), await login(client_b, accounts[1])
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_shared_visual_lifecycle(visual_app, monkeypatch: pytest.MonkeyPatch) -> None:
    app, settings, owner, other = visual_app
    asset, other_asset = await owner.upload(), await other.upload()
    questions = [
        await owner.checked("POST", "questions", 201, {**QUESTION, "title": title, "visual_asset_id": asset})
        for title in ("Shared chart 1", "Shared chart 2")
    ]
    other_question = await other.checked("POST", "questions", 201, {**QUESTION, "visual_asset_id": other_asset})
    question_ids = [question["question_id"] for question in questions]
    historical = await owner.checked("POST", "writing/submissions", 201, {**WRITING, "custom_question_id": question_ids[0]})
    enqueue = await owner.checked("POST", "assessments", 202, {"submission_id": historical["submission_id"]})
    media_path = f"writing/visual-assets/{asset}"
    assert (await owner.checked("DELETE", media_path, 409))["error"]["code"] == "visual_asset_in_use"
    assert (await other.checked("DELETE", media_path, 404))["error"]["code"] == "not_found"
    for question in questions:
        assert await owner.checked("GET", f"questions/{question['question_id']}", 200) == question
    worker, worker_engine = create_worker_from_settings(settings)
    try:
        assert (await worker.process_one()).final_state == "succeeded"
        submission_path = f"submissions/{historical['submission_id']}"
        assessment_path = f"assessments/{enqueue['assessment_id']}"
        snapshot_before = await owner.checked("GET", submission_path, 200)
        evidence_before = await owner.checked("GET", assessment_path, 200)

        async with app.state.session_factory() as db:
            deleted_row = await db.get(WritingVisualAsset, asset)
            object_path = settings.private_storage_dir / "visual" / deleted_row.object_key
        assert object_path.is_file()

        def fail_target(path, *args, **kwargs):
            if Path(path) == object_path:
                raise PermissionError("synthetic explicit visual unlink failure")
            return original_os_unlink(path, *args, **kwargs)

        original_os_unlink = os.unlink
        original_path_unlink = Path.unlink

        def fail_target_path(path, *args, **kwargs):
            if path == object_path:
                raise PermissionError("synthetic explicit visual unlink failure")
            return original_path_unlink(path, *args, **kwargs)

        with monkeypatch.context() as blocked:
            blocked.setattr(os, "unlink", fail_target)
            blocked.setattr(Path, "unlink", fail_target_path)
            receipt = await owner.checked("DELETE", media_path, 200)
        assert receipt["storage_cleanup_state"] == "pending_compensation_retry"
        assert object_path.is_file()
        await owner.checked("GET", media_path, 404)
        async with app.state.session_factory() as db:
            pending = await db.scalar(select(PrivacyReceipt).where(
                PrivacyReceipt.receipt_kind == "media_delete_compensation",
                PrivacyReceipt.status == "pending_compensation_retry",
            ))
            assert json.loads(pending.details_json)["asset_id"] == asset
        assert (await worker.reconcile_pending_privacy_deletions()).unlinked_files == 1
        assert not object_path.exists()
        after = await owner.checked("GET", submission_path, 200)
        assert after == {**snapshot_before, "visual_asset_id": None}
        assert await owner.checked("GET", assessment_path, 200) == evidence_before
        assert await other.checked("GET", f"questions/{other_question['question_id']}", 200) == other_question
        await other.checked("GET", f"writing/visual-assets/{other_asset}", 200)
        await owner.checked("GET", f"writing/visual-assets/{other_asset}", 404)

        followups = []
        for qid in question_ids:
            entry = await owner.checked("GET", f"questions/{qid}", 200)
            edited = await owner.request("PATCH", f"questions/{qid}", {"title": "Rename existing question"})
            created = await owner.request("POST", "writing/submissions", {**WRITING, "custom_question_id": qid})
            followups.append((entry, edited, created))
        evidence = [
            {
                "source": entry["stimulus_source"], "asset": entry["visual_asset_id"],
                "patch": edited.status_code, "patch_code": edited.json().get("error", {}).get("code"),
                "submit": created.status_code, "submit_code": created.json().get("error", {}).get("code"),
            }
            for entry, edited, created in followups
        ]
        print("bank.shared_visual_delete_followup", json.dumps(evidence))
        for question, (entry, edited, created) in zip(questions, followups, strict=True):
            assert entry["stimulus_source"] == "none" and entry["visual_asset_id"] is None, evidence
            assert entry["stimulus_kind"] is None
            assert entry["approved_stimulus_id"] is None and entry["structured_visual_context"] is None
            assert entry["version_num"] == question["version_num"] + 1
            assert edited.status_code == 200 and created.status_code == 201, evidence
        followup_id = followups[0][2].json()["submission_id"]
        attempt = await owner.checked("GET", f"submissions/{followup_id}", 200)
        assert attempt["prompt_snapshot"]["stimulus_source"] == "none"
        assert attempt["prompt_snapshot"]["visual_asset_sha256"] is None
        result = await owner.checked("POST", "assessments", 202, {"submission_id": followup_id})
        assert (await worker.process_one()).final_state == "succeeded"
        assessment = await owner.checked("GET", f"assessments/{result['assessment_id']}", 200)
        assert assessment["visual_grounding"]["grounding_status"] == "missing_visual_incomplete"
        assert assessment["quality"] == "incomplete" and assessment["overall_estimate"] is None
        assert next(item["band"] for item in assessment["criteria"] if item["code"] == "TA") is None

        replacement = await owner.upload()
        patched = await owner.checked("PATCH", f"questions/{question_ids[0]}", 200, {
            "stimulus_source": "private_upload", "visual_asset_id": replacement,
        })
        assert patched["visual_asset_id"] == replacement and patched["stimulus_kind"] == "line_graph"
        await owner.checked("DELETE", f"questions/{question_ids[0]}", 200)
        await owner.checked("GET", f"writing/visual-assets/{replacement}", 200)
        assert await owner.checked("GET", assessment_path, 200) == {**evidence_before, "custom_question_id": None}

        erasure = await owner.checked("POST", "privacy/delete", 200, {
            "current_password": owner.account["password"], "confirm_phrase": "DELETE MY ACCOUNT",
        })
        assert erasure["status"] == "erased"
        await owner.checked("GET", submission_path, 401)
        assert await other.checked("GET", f"questions/{other_question['question_id']}", 200) == other_question
        await other.checked("GET", f"writing/visual-assets/{other_asset}", 200)
    finally:
        await worker_engine.dispose()


@pytest.mark.postgres
@pytest.mark.parametrize("writer", ["bank_create", "bank_patch", "submission", "assess_v2", "assess_v1"])
async def test_lifecycle_writer_and_delete_serialize(visual_app, writer: str) -> None:
    app, _, owner, _ = visual_app
    asset = await owner.upload()
    question = await owner.checked("POST", "questions", 201, QUESTION if writer == "bank_patch" else {
        **QUESTION, "visual_asset_id": asset,
    })
    qid = question["question_id"]
    sub_id = None
    if writer.startswith("assess"):
        sub = await owner.checked("POST", "writing/submissions", 201, {**WRITING, "custom_question_id": qid})
        sub_id = sub["submission_id"]

    match writer:
        case "bank_create":
            method, path, payload = "POST", "questions", {**QUESTION, "visual_asset_id": asset}
            statement_start = "INSERT INTO user_questions"
        case "bank_patch":
            method, path, payload = "PATCH", f"questions/{qid}", {
                "stimulus_source": "private_upload", "visual_asset_id": asset,
            }
            statement_start = "UPDATE user_questions"
        case "submission":
            method, path, payload = "POST", "writing/submissions", {**WRITING, "custom_question_id": qid}
            statement_start = "INSERT INTO submissions"
        case _:
            api_version = "v1" if writer == "assess_v1" else "v2"
            method, path, payload = "POST", f"/api/{api_version}/assessments", {"submission_id": sub_id}
            statement_start = "INSERT INTO assessment_jobs"

    delete_waited, write_response, delete_response = await race_requests(
        app,
        statement_start,
        lambda: owner.request(method, path, payload, actor="leader"),
        lambda: owner.request("DELETE", f"writing/visual-assets/{asset}", actor="contender"),
    )
    evidence = {
        "writer": writer,
        "delete_waited_for_writer": delete_waited,
        "writer_status": write_response.status_code,
        "delete_status": delete_response.status_code,
    }
    print("media.writer_delete_race", json.dumps(evidence))
    assert delete_waited, evidence
    if writer.startswith("assess"):
        assert write_response.status_code == 202, write_response.text
        assert delete_response.status_code == 409, delete_response.text
        assert delete_response.json()["error"]["code"] == "visual_asset_in_use"
    else:
        assert write_response.status_code == (200 if writer == "bank_patch" else 201), write_response.text
        assert delete_response.status_code == 200, delete_response.text
        if writer.startswith("bank"):
            qid = write_response.json()["question_id"]
            entry = await owner.checked("GET", f"questions/{qid}", 200)
            assert entry["stimulus_source"] == "none" and entry["visual_asset_id"] is None, entry
        else:
            sub_id = write_response.json()["submission_id"]
            snap = await owner.checked("GET", f"submissions/{sub_id}", 200)
            assert snap["visual_asset_id"] is None, snap
            assert snap["prompt_snapshot"]["visual_asset_id"] == asset, snap





async def race_requests(
    app,
    leader_statement: str,
    begin_leader: Callable[[], Awaitable[httpx.Response]],
    begin_contender: Callable[[], Awaitable[httpx.Response]],
) -> tuple[bool, httpx.Response, httpx.Response]:
    leader_ready = asyncio.Event()
    contender_ready = asyncio.Event()
    release_leader = asyncio.Event()
    leader_pid = contender_pid = None

    def schedule(connection, _cursor, statement, _params, _context, _executemany):
        nonlocal leader_pid, contender_pid
        actor = HTTP_ACTOR.get()
        if actor == "contender" and contender_pid is None:
            contender_pid = connection.connection.driver_connection.get_server_pid()
            contender_ready.set()
        if actor == "leader" and statement.startswith(leader_statement):
            leader_pid = connection.connection.driver_connection.get_server_pid()
            leader_ready.set()
            await_only(asyncio.wait_for(release_leader.wait(), 15))

    engine = app.state.engine
    event.listen(engine.sync_engine, "before_cursor_execute", schedule)
    leader = asyncio.ensure_future(begin_leader())
    contender = None
    blocked = False
    try:
        await asyncio.wait_for(leader_ready.wait(), timeout=10)
        contender = asyncio.ensure_future(begin_contender())
        await asyncio.wait_for(contender_ready.wait(), timeout=10)
        async with engine.connect() as observer:
            for _ in range(200):
                if contender.done():
                    break
                blocked = await observer.scalar(
                    text("SELECT :leader = ANY(pg_blocking_pids(:contender))"),
                    {"leader": leader_pid, "contender": contender_pid},
                )
                if blocked:
                    break
                await asyncio.sleep(0.01)
            else:
                pytest.fail("Contender neither returned nor reached a PostgreSQL lock wait")
    finally:
        release_leader.set()
        tasks = (leader, contender) if contender is not None else (leader,)
        try:
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=10)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", schedule)

    assert contender is not None
    return blocked, leader.result(), contender.result()


@pytest.mark.postgres
@pytest.mark.parametrize("contender", ["bank_create", "title_patch", "saved_submission"])
async def test_delete_winner_detaches_before_new_use(visual_app, contender: str) -> None:
    app, _, owner, _ = visual_app
    asset = await owner.upload()
    question = await owner.checked("POST", "questions", 201, {**QUESTION, "visual_asset_id": asset})
    qid = question["question_id"]
    if contender == "bank_create":
        method, path, payload = "POST", "questions", {**QUESTION, "visual_asset_id": asset}
    elif contender == "title_patch":
        method, path, payload = "PATCH", f"questions/{qid}", {"title": "Renamed after deletion"}
    else:
        method, path, payload = "POST", "writing/submissions", {**WRITING, "custom_question_id": qid}

    waited, deleted, attempted = await race_requests(
        app,
        "UPDATE user_questions",
        lambda: owner.request("DELETE", f"writing/visual-assets/{asset}", actor="leader"),
        lambda: owner.request(method, path, payload, actor="contender"),
    )
    evidence = {
        "contender": contender, "waited": waited, "delete": deleted.status_code, "attempt": attempted.status_code,
    }
    print("media.delete_winner", json.dumps(evidence))
    assert waited, evidence
    assert deleted.status_code == 200, deleted.text
    if contender == "bank_create":
        assert attempted.status_code == 404, attempted.text
        assert attempted.json()["error"]["code"] == "not_found"
    elif contender == "title_patch":
        assert attempted.status_code == 200, attempted.text
        assert attempted.json()["stimulus_source"] == "none" and attempted.json()["visual_asset_id"] is None
    else:
        assert attempted.status_code == 201, attempted.text
        attempt = await owner.checked("GET", f"submissions/{attempted.json()['submission_id']}", 200)
        assert attempt["visual_asset_id"] is None, attempt
        assert attempt["prompt_snapshot"]["stimulus_source"] == "none", attempt
        assert attempt["prompt_snapshot"]["visual_asset_id"] is None, attempt


@pytest.mark.postgres
async def test_erasure_sees_inflight_uploaded_visual(visual_app) -> None:
    app, settings, owner, other = visual_app
    victim_bytes = synthesize_minimal_png(48, 36)
    other_asset = await other.upload()
    victim_upload = {"file": ("synthetic_chart.png", victim_bytes, "image/png")}
    erasure_intent = {"current_password": owner.account["password"], "confirm_phrase": "DELETE MY ACCOUNT"}
    waited, upload, erasure = await race_requests(
        app,
        "INSERT INTO writing_visual_assets",
        lambda: owner.request("POST", "writing/visual-assets", files=victim_upload, actor="leader"),
        lambda: owner.request("POST", "privacy/delete", erasure_intent, actor="contender"),
    )
    assert waited
    assert upload.status_code == 201, upload.text
    assert erasure.status_code == 200, erasure.text
    assert erasure.json()["status"] == "erased", erasure.text
    async with app.state.session_factory() as db:
        other_row = await db.get(WritingVisualAsset, other_asset)
    await other.checked("GET", f"writing/visual-assets/{other_asset}", 200)
    actual_files = sorted(p.name for p in (settings.private_storage_dir / "visual").iterdir() if p.is_file())
    evidence = {"purged": erasure.json()["purged_private_artifacts"], "remaining_files": len(actual_files)}
    print("media.upload_erasure_race", json.dumps(evidence))
    assert evidence == {"purged": 1, "remaining_files": 1}, evidence
    assert actual_files == [other_row.object_key], evidence



@pytest.mark.postgres
async def test_visual_delete_waits_for_job_reactivation(visual_app) -> None:
    app, _, owner, _ = visual_app
    asset = await owner.upload()
    question = await owner.checked("POST", "questions", 201, {**QUESTION, "visual_asset_id": asset})
    submission = await owner.checked("POST", "writing/submissions", 201, {
        **WRITING, "custom_question_id": question["question_id"],
    })
    job = await owner.checked("POST", "assessments", 202, {"submission_id": submission["submission_id"]})
    async with app.state.session_factory() as db:
        await db.execute(
            update(AssessmentJob)
            .where(AssessmentJob.id == job["job_id"])
            .values(state="deferred", reason_code="quota_exhausted"),
        )
        await db.commit()
    waited, retry, deleted = await race_requests(
        app,
        "INSERT INTO outbox_events",
        lambda: owner.request("POST", f"jobs/{job['job_id']}/retry", actor="leader"),
        lambda: owner.request("DELETE", f"writing/visual-assets/{asset}", actor="contender"),
    )
    assert waited and retry.status_code == 200 and deleted.status_code == 409
    assert deleted.json()["error"]["code"] == "visual_asset_in_use"
    await owner.checked("GET", f"writing/visual-assets/{asset}", 200)


@pytest.mark.integration
async def test_visual_cleanup_only_after_metadata_commit(visual_app, monkeypatch: pytest.MonkeyPatch) -> None:
    app, settings, owner, _ = visual_app
    asset = await owner.upload()
    question = await owner.checked("POST", "questions", 201, {**QUESTION, "visual_asset_id": asset})
    async with app.state.session_factory() as db:
        row = await db.get(WritingVisualAsset, asset)
        path = settings.private_storage_dir / "visual" / row.object_key

    async def fail_delete_commit(db: AsyncSession) -> None:
        if HTTP_ACTOR.get() == "delete":
            # Flush pending metadata/receipt so the exception proves a full rollback.
            await db.flush()
            raise SQLAlchemyError("synthetic metadata commit failure")
        await original_commit(db)

    original_commit = AsyncSession.commit
    media_path = f"writing/visual-assets/{asset}"
    with monkeypatch.context() as failed:
        failed.setattr(AsyncSession, "commit", fail_delete_commit)
        response = await owner.request("DELETE", media_path, actor="delete")
    assert response.status_code == 503
    assert path.is_file()
    await owner.checked("GET", media_path, 200)
    assert await owner.checked("GET", f"questions/{question['question_id']}", 200) == question
    async with app.state.session_factory() as db:
        assert await db.scalar(select(PrivacyReceipt.id)) is None
    assert (await owner.checked("DELETE", media_path, 200))["storage_cleanup_state"] == "deleted"
    assert not path.exists()
