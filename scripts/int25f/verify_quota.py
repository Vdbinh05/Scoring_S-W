"""Check no duplicate metering and exact retry outcome against real PostgreSQL quota."""
import argparse
import asyncio
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

import httpx

# The launch wrapper uses the pinned backend and denies non-loopback sockets.
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.models import Assessment, AssessmentJob, OutboxEvent, QuotaLedger, QuotaReservation, UsageEvent
from app.main import create_app
from sqlalchemy import select
from sqlalchemy.engine import make_url

from services.quota.manager import QuotaManager
from services.worker.runner import AssessmentWorker

PROFILE = {"X-SW-API-Profile": "custom-practice-v1"}
PREFIX = "/api/v2"
SYNTH = "synthetic_input; not an accuracy measurement"


def key():
    return str(uuid.uuid4())


async def test_quota(args):
    sys.path.insert(0, str(args.backend / "apps/api/tests"))
    from test_remediation_ledger_worker import _FakeCloudExaminer, _valid_eval

    with tempfile.TemporaryDirectory(prefix="fe24f_quota_", dir=args.runtime) as private:
        dsn = os.environ["DATABASE_URL"]
        target = make_url(dsn)
        assert target.host == "127.0.0.1" and target.database == "int25f_quota_test"
        cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL=dsn, PRIVATE_STORAGE_DIR=Path(private),
                       ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False, GROQ_API_KEY=None,
                       OPENROUTER_API_KEY=None, GEMINI_API_KEY=None)
        api = create_app(cfg)
        probes = []
        calls = []

        async def evaluate(inp, _dispatch):
            calls.append(inp.answer)
            return _valid_eval(inp.answer)

        worker = AssessmentWorker(
            session_factory=api.state.session_factory,
            examiner_resolver=lambda *_a, **_k: _FakeCloudExaminer("groq", evaluate),
            quota_manager=QuotaManager(api.state.session_factory),
            quota_budget_limit=1,
        )
        try:
            accounts = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
            transport = httpx.ASGITransport(app=api)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000", headers=PROFILE) as c:
                csrf = (await c.get(PREFIX + "/auth/csrf")).json()["csrf_token"]
                owner = accounts[0]
                login = await c.post(PREFIX + "/auth/login", headers={"X-CSRF-Token": csrf},
                                     json={"email": owner["email"], "password": owner["password"]})
                assert login.status_code == 200
                c.headers["X-CSRF-Token"] = login.json()["csrf_token"]

                async def post(path, body, op_key, status):
                    response = await c.post(PREFIX + path, headers={"Idempotency-Key": op_key}, json=body)
                    probes.append({"path": path, "status": response.status_code})
                    assert response.status_code == status, probes[-1]
                    return response.json()

                first = json.loads((args.backend / "packages/contracts/examples/submissions_create_request.json").read_bytes())
                body = {
                    "task": "task2", "module": "academic", "task_subtype": "academic_essay",
                    "mode": "daily", "prompt": first["prompt"], "answer": first["answer"],
                    "consent": {"cloud_text": True, "cloud_image": False},
                }
                original_key = key()
                # Simulate losing a successful response by testing replay against the durable acceptance.
                first_submission = await post("/writing/submissions", body, original_key, 201)
                replay = await post("/writing/submissions", body, original_key, 201)
                assert first_submission == replay
                enqueue_key = key()
                enqueue_body = {"submission_id": first_submission["submission_id"]}
                ticket = await post("/assessments", enqueue_body, enqueue_key, 202)
                assert await post("/assessments", enqueue_body, enqueue_key, 202) == ticket
                one = await worker.process_one(target_job_id=ticket["job_id"])
                assert one.final_state == "succeeded" and len(calls) == 1
                duplicate = await post("/writing/submissions", body, original_key, 201)
                assert duplicate == first_submission
                assert await post("/assessments", enqueue_body, enqueue_key, 202) == ticket
                assert not (await worker.process_one(target_job_id=ticket["job_id"])).processed

                second = await post("/writing/submissions", {**body, "answer": body["answer"] +
                                    "\nA later synthetic attempt requests the remaining quota."}, key(), 201)
                next_ticket = await post("/assessments", {"submission_id": second["submission_id"]}, key(), 202)
                failed = await worker.process_one(target_job_id=next_ticket["job_id"])
                assert (failed.final_state, failed.reason_code) == ("failed", "quota_exhausted"), failed
                assert len(calls) == 1
                retry_key = key()
                retry_path = "/jobs/" + next_ticket["job_id"] + "/retry"
                assert (await post(retry_path, None, retry_key, 200))["state"] == "queued"
                assert (await post(retry_path, None, retry_key, 200))["state"] == "queued"
                failed_again = await worker.process_one(target_job_id=next_ticket["job_id"])
                assert (failed_again.final_state, failed_again.reason_code) == ("failed", "quota_exhausted")
                assert len(calls) == 1
                result = await c.get(PREFIX + "/assessments/" + next_ticket["assessment_id"])
                assert result.status_code == 409 and result.json()["error"]["code"] == "result_not_ready"
                probes.append({"path": "/assessments/{failed}", "status": 409, "code": "result_not_ready"})

            async with api.state.session_factory() as conn:
                ledger = (await conn.scalars(select(QuotaLedger))).one()
                reservation = (await conn.scalars(select(QuotaReservation))).one()
                event = (await conn.scalars(select(UsageEvent))).one()
                assert ledger.app_observed_usage == 1 and ledger.reserved_usage == 0 and ledger.active_in_flight == 0
                assert reservation.job_id == ticket["job_id"] and reservation.state == "committed"
                assert event.reservation_id == reservation.id and event.app_observed_units == 1
                jobs = (await conn.scalars(select(AssessmentJob))).all()
                assert len(jobs) == 2
                failed_job = next(job for job in jobs if job.id == next_ticket["job_id"])
                assert failed_job.attempt_count == 2 and failed_job.reason_code == "quota_exhausted"
                ass = (await conn.scalars(select(Assessment).where(Assessment.id == next_ticket["assessment_id"]))).one()
                assert not ass.is_materialized and ass.overall_estimate is None
                outbox = (await conn.scalars(select(OutboxEvent).where(OutboxEvent.job_id == failed_job.id))).all()
                assert sorted(event.event_type for event in outbox) == ["assessment.requested.v2", "assessment.retried.v2"]
            return {
                "label": SYNTH, "status": "PASS", "transport": "FastAPI ASGITransport with injected examiner double",
                "database": "PostgreSQL / int25f_quota_test",
                "requests": probes, "provider_calls": len(calls), "committed_reservations": 1,
                "observed_units": 1, "active_in_flight": 0, "over_quota_attempts": 2,
                "over_quota_reason": "quota_exhausted", "failed_result": "not_materialized",
                "unknown_acceptance_replay": "same submission and assessment job",
            }
        finally:
            await api.state.engine.dispose()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend", required=True, type=Path)
    p.add_argument("--runtime", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    rows = asyncio.run(test_quota(args))
    args.output.write_text(json.dumps(rows, indent=2), encoding="utf8")
    print("PASS quota exhausted before dispatch, retry remained exhausted, repeated accepted operation charged once")


if __name__ == "__main__":
    main()
