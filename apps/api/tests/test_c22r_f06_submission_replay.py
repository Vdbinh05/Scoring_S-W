"""Accepted submission replay. synthetic_input; not an accuracy measurement."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.models import (
    Assessment,
    AssessmentJob,
    IdempotencyRecord,
    OutboxEvent,
    QuotaLedger,
    QuotaReservation,
    Submission,
    UsageEvent,
)
from app.main import create_app
from app.routers import v2_writing
from conftest import authenticate_client
from sqlalchemy import func, select, text
from test_c22_pg_migrations_and_bank import (
    _minimal_wav_bytes,
    _run_alembic,
)
from test_c22_pg_migrations_and_bank import (
    disposable_c22_pg_db as disposable_c22_pg_db,
)
from test_remediation_ledger_worker import _FakeCloudExaminer, _valid_eval

from services.quota.manager import QuotaManager
from services.worker.runner import AssessmentWorker

PROFILE = {"X-SW-API-Profile": "custom-practice-v1"}
SYNTH = "synthetic_input; not an accuracy measurement"
WRITING_PROMPT = f"{SYNTH}. Discuss investment in public transit and urban parks."
SPEAKING_PROMPT = f"{SYNTH}. What do you enjoy about public transit?"
EDITED_SPEAKING_PROMPT = f"{SYNTH}. What do you enjoy about urban parks?"


async def _sign_in(client: httpx.AsyncClient, account: dict[str, Any]) -> None:
    csrf = await authenticate_client(client, account["email"], account["password"])
    client.headers.update({**PROFILE, "X-CSRF-Token": csrf})


async def _write_intent(client: httpx.AsyncClient) -> tuple[str, dict[str, Any]]:
    question = await client.post(
        "/api/v2/questions",
        headers={"Idempotency-Key": "question-write"},
        json={
            "skill": "writing",
            "task": "task2",
            "module": "academic",
            "task_subtype": "academic_essay",
            "title": "Synthetic transit question",
            "prompt": WRITING_PROMPT,
        },
    )
    assert question.status_code == 201, question.text
    qid = question.json()["question_id"]
    return qid, {
        "task": "task2",
        "module": "academic",
        "task_subtype": "academic_essay",
        "custom_question_id": qid,
        "answer": f"{SYNTH}. Frequent trains serve commuters and reduce traffic near the city centre.",
        "mode": "daily",
        "consent": {"cloud_text": False, "cloud_image": False},
    }


def _speaking_context(prompt: str) -> dict[str, Any]:
    return {"questions": [{"question_item_id": "q1", "position": 1, "text": prompt}]}


async def _speaking_intent(client: httpx.AsyncClient) -> tuple[str, dict[str, Any]]:
    question = await client.post(
        "/api/v2/questions",
        headers={"Idempotency-Key": "question-speak"},
        json={
            "skill": "speaking",
            "task": "part1",
            "prompt": SPEAKING_PROMPT,
            "speaking_context": _speaking_context(SPEAKING_PROMPT),
        },
    )
    assert question.status_code == 201, question.text
    qid = question.json()["question_id"]
    audio = await client.post(
        "/api/v2/speaking/audio-artifacts",
        headers={"Idempotency-Key": "upload-recording"},
        files={"file": ("synthetic.wav", _minimal_wav_bytes(), "audio/wav")},
        data={"part": "part1", "custom_question_id": qid, "question_item_id": "q1", "question_text": SPEAKING_PROMPT},
    )
    assert audio.status_code == 201, audio.text
    return qid, {
        "task": "part1",
        "assessment_scope": "single_question",
        "custom_question_id": qid,
        "mode": "daily",
        "parts": [{"part": "part1", "question_item_id": "q1", "audio_artifact_id": audio.json()["audio_artifact_id"]}],
        "consent": {"cloud_text": False, "cloud_audio": False},
    }


async def _submit(client: httpx.AsyncClient, skill: str, key: str, body: dict[str, Any]) -> httpx.Response:
    return await client.post(f"/api/v2/{skill}/submissions", headers={"Idempotency-Key": key}, json=body)


def _assert_error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code, response.text


@pytest.mark.parametrize("skill", ["writing", "speaking"])
async def test_saved_submission_replays_after_question_changes(test_env: dict[str, Any], skill: str) -> None:
    transport = httpx.ASGITransport(app=test_env["app"])
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test.local") as owner,
        httpx.AsyncClient(transport=transport, base_url="http://test.local") as other,
    ):
        await _sign_in(owner, test_env["accounts"]["learner1@example.invalid"])
        await _sign_in(other, test_env["accounts"]["learner2@example.invalid"])
        qid, body = await (_write_intent(owner) if skill == "writing" else _speaking_intent(owner))
        first = await _submit(owner, skill, "accepted-intent", body)
        assert first.status_code == 201, first.text
        receipt = first.json()
        submission_path = f"/api/v2/submissions/{receipt['submission_id']}"
        saved_prompt = WRITING_PROMPT if skill == "writing" else SPEAKING_PROMPT
        before_edit = await _submit(owner, skill, "accepted-intent", body)
        _assert_error(await _submit(other, skill, "accepted-intent", body), 404, "not_found")
        _assert_error(await other.get(submission_path), 404, "not_found")

        replayed = [before_edit]
        if skill == "speaking":
            updated = await owner.patch(
                f"/api/v2/questions/{qid}",
                headers={"Idempotency-Key": "edit-saved-question"},
                json={"speaking_context": _speaking_context(EDITED_SPEAKING_PROMPT)},
            )
            assert updated.status_code == 200, updated.text
            replayed.append(await _submit(owner, skill, "accepted-intent", body))
            _assert_error(await _submit(owner, skill, "new-stale-audio", body), 422, "stale_question_audio_mismatch")

        deleted = await owner.delete(f"/api/v2/questions/{qid}")
        assert deleted.status_code == 200, deleted.text
        replayed.append(await _submit(owner, skill, "accepted-intent", body))
        changed = await _submit(owner, skill, "accepted-intent", {**body, "custom_question_id": str(uuid4())})
        _assert_error(await _submit(owner, skill, "new-missing-question", body), 404, "not_found")
        _assert_error(await _submit(other, skill, "accepted-intent", body), 404, "not_found")

        historical = await owner.get(submission_path)
        assert historical.status_code == 200, historical.text
        snapshot = historical.json()["prompt_snapshot"]
        assert snapshot["prompt"] == saved_prompt
        if skill == "speaking":
            assert snapshot["speaking_parts"][0]["questions"] == _speaking_context(saved_prompt)["questions"]
            assert snapshot["speaking_parts"][0]["audio_artifact_id"] == body["parts"][0]["audio_artifact_id"]

        assert [(r.status_code, r.json()) for r in replayed] == [(201, receipt)] * len(replayed)
        _assert_error(changed, 409, "idempotency_conflict")

        csrf = owner.headers.pop("X-CSRF-Token")
        _assert_error(await _submit(owner, skill, "accepted-intent", body), 403, "csrf_invalid")
        owner.headers["X-CSRF-Token"] = csrf
        prior_cookies = httpx.Cookies(owner.cookies)
        assert (await owner.post("/api/v1/auth/logout")).status_code == 200
        owner.cookies.update(prior_cookies)
        _assert_error(await _submit(owner, skill, "accepted-intent", body), 401, "unauthenticated")


async def test_writing_receipt_conflicts_across_profiles(test_env: dict[str, Any]) -> None:
    transport = httpx.ASGITransport(app=test_env["app"])
    async with httpx.AsyncClient(transport=transport, base_url="http://test.local") as client:
        await _sign_in(client, test_env["accounts"]["learner1@example.invalid"])
        _, body = await _write_intent(client)
        body.pop("custom_question_id")
        body["prompt"] = WRITING_PROMPT
        client.headers.pop("X-SW-API-Profile")
        original = await _submit(client, "writing", "legacy-body", body)
        assert original.status_code == 201, original.text
        legacy_replay = await _submit(client, "writing", "legacy-body", body)
        assert legacy_replay.status_code == 201 and legacy_replay.json() == original.json()
        client.headers.update(PROFILE)
        _assert_error(await _submit(client, "writing", "legacy-body", body), 409, "idempotency_conflict")


@pytest.mark.postgres
async def test_concurrent_writing_replay_waits_for_receipt_and_assesses_once(
    disposable_c22_pg_db: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dsn, _ = disposable_c22_pg_db
    migration = _run_alembic(dsn, "upgrade", "head")
    assert migration.returncode == 0, migration.stderr
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=dsn,
        COOKIE_SECURE=False,
        PRIVATE_STORAGE_DIR=tmp_path,
        ENABLE_PRIVACY_SELF_SERVICE=True,
    )
    app = create_app(settings)
    accounts = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
    factory = app.state.session_factory
    original = v2_writing.execute_idempotent
    first_action_done = asyncio.Event()
    finish_receipt = asyncio.Event()

    async def hold_first_receipt(**kwargs: Any) -> dict[str, Any]:
        action = kwargs.pop("action")

        async def finish_action() -> dict[str, Any]:
            result = await action()
            first_action_done.set()
            await finish_receipt.wait()
            return result

        return await original(**kwargs, action=finish_action)

    monkeypatch.setattr(v2_writing, "execute_idempotent", hold_first_receipt)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test.local") as client:
            await _sign_in(client, accounts[0])
            qid, body = await _write_intent(client)
            body["consent"]["cloud_text"] = True  # The worker uses an in-process examiner double.
            async with asyncio.TaskGroup() as tasks:
                winner = tasks.create_task(_submit(client, "writing", "concurrent-submission", body))
                try:
                    await asyncio.wait_for(first_action_done.wait(), timeout=10)
                    retry = tasks.create_task(_submit(client, "writing", "concurrent-submission", body))
                    # Observe the retry's PostgreSQL unique-key wait before releasing the first commit.
                    async with asyncio.timeout(10):
                        while True:
                            async with factory() as db:
                                waiting = await db.scalar(
                                    text(
                                        "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                                        "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                                        "AND query LIKE 'INSERT INTO idempotency_records%')"
                                    )
                                )
                            if waiting:
                                break
                            assert not retry.done(), retry.result().text
                            await asyncio.sleep(0.01)
                finally:
                    finish_receipt.set()

            first, duplicate = winner.result(), retry.result()
            assert first.status_code == duplicate.status_code == 201, [first.text, duplicate.text]
            receipt = first.json()
            assert duplicate.json() == receipt

            path = "/api/v2/assessments"
            headers = {"Idempotency-Key": "enqueue-once"}
            payload = {"submission_id": receipt["submission_id"]}
            queued = await client.post(path, headers=headers, json=payload)
            repeated = await client.post(path, headers=headers, json=payload)
            assert queued.status_code == repeated.status_code == 202, [queued.text, repeated.text]
            job = queued.json()
            assert repeated.json() == job

            prompts = []

            async def evaluate(scoring_input, _call):
                prompts.append(scoring_input.prompt)
                return _valid_eval(scoring_input.answer)

            worker = AssessmentWorker(
                session_factory=factory,
                examiner_resolver=lambda *_args, **_kwargs: _FakeCloudExaminer("groq", evaluate),
                quota_manager=QuotaManager(factory),
                quota_budget_limit=1,
            )
            processed = await worker.process_one(target_job_id=job["job_id"])
            assert processed.final_state == "succeeded", processed
            deleted = await client.delete(f"/api/v2/questions/{qid}")
            assert deleted.status_code == 200, deleted.text
            replayed = await _submit(client, "writing", "concurrent-submission", body)
            assert replayed.status_code == 201, replayed.text
            assert replayed.json() == receipt
            assert (await client.post(path, headers=headers, json=payload)).json() == job
            assert not (await worker.process_one(target_job_id=job["job_id"])).processed
            assert len(prompts) == 1 and WRITING_PROMPT in prompts[0]

            async with factory() as db:
                submission = (await db.scalars(select(Submission))).one()
                assert submission.id == receipt["submission_id"]
                assert json.loads(submission.prompt_snapshot_json)["prompt"] == WRITING_PROMPT
                stored = (
                    await db.scalars(
                        select(IdempotencyRecord).where(
                            IdempotencyRecord.route_key == "POST:/api/v2/writing/submissions",
                        )
                    )
                ).one()
                assert stored.status_code == 201 and json.loads(stored.response_json) == receipt
                for model in (Assessment, AssessmentJob, OutboxEvent, QuotaReservation, UsageEvent):
                    assert (await db.scalar(select(func.count()).select_from(model))) == 1, model.__name__
                ledger = (await db.scalars(select(QuotaLedger))).one()
                assert (ledger.app_observed_usage, ledger.reserved_usage, ledger.active_in_flight) == (1, 0, 0)

            prior_cookies = httpx.Cookies(client.cookies)
            erased = await client.post(
                "/api/v2/privacy/delete",
                headers={"Idempotency-Key": "erase-account"},
                json={"current_password": accounts[0]["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert erased.status_code == 200, erased.text
            client.cookies.update(prior_cookies)
            _assert_error(await _submit(client, "writing", "concurrent-submission", body), 401, "unauthenticated")
            async with factory() as db:
                assert (await db.scalar(select(func.count()).select_from(IdempotencyRecord))) == 0
    finally:
        await app.state.engine.dispose()
