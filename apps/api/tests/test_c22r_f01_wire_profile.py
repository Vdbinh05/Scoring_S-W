"""F01 live ASGI wire checks using the unmodified C21 Git contract."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.db.models import IdempotencyRecord
from app.ids import utc_now
from app.worker import create_worker_from_settings
from jsonschema import Draft202012Validator

C21_BASE = "c5a763738a28e991667352f194f907ff43bdd1be"
C21_SHA256 = "5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8"
V2_CONTRACT = "packages/contracts/v2/openapi.json"
ROOT = Path(__file__).resolve().parents[3]
PROFILE = {"X-SW-API-Profile": "custom-practice-v1"}
SYNTHETIC = "synthetic_input; not an accuracy measurement"


@pytest.fixture(scope="module")
def c21_spec() -> dict[str, Any]:
    raw = subprocess.check_output(["git", "show", f"{C21_BASE}:{V2_CONTRACT}"], cwd=ROOT)
    assert hashlib.sha256(raw).hexdigest() == C21_SHA256
    return json.loads(raw)


@pytest.fixture(scope="module")
def candidate_spec() -> dict[str, Any]:
    return json.loads((ROOT / V2_CONTRACT).read_bytes())


def _wire(
    spec: dict[str, Any],
    response: httpx.Response,
    path: str,
    status: int,
    *,
    custom: bool = False,
) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "no-store"
    operation = spec["paths"]["/api/v2" + path][response.request.method.lower()]
    definition = operation["responses"][str(status)]
    if "$ref" in definition:
        definition = spec["components"]["responses"][definition["$ref"].split("/")[-1]]
    schema = definition["content"]["application/json"]["schema"]
    if custom and "anyOf" in schema:
        schema = schema["anyOf"][1]
    body = response.json()
    Draft202012Validator({**schema, "components": spec["components"]}).validate(body)
    return body


async def _login(client: httpx.AsyncClient, account: dict[str, str]) -> tuple[str, str]:
    pre_csrf = (await client.get("auth/csrf")).json()["csrf_token"]
    signed_in = await client.post(
        "auth/login",
        headers={"X-CSRF-Token": pre_csrf},
        json={"email": account["email"], "password": account["password"]},
    )
    assert signed_in.status_code == 200, signed_in.text
    body = signed_in.json()
    return body["csrf_token"], body["user"]["user_id"]


def _headers(csrf: str, key: str, *, custom: bool = False) -> dict[str, str]:
    headers = {"X-CSRF-Token": csrf, "Idempotency-Key": key}
    if custom:
        headers.update(PROFILE)
    return headers


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16_000)
        file.writeframes(b"\x00\x00" * 16_000)
    return buffer.getvalue()


def _audio_files() -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("synthetic.wav", _wav(), "audio/wav")}


@pytest.mark.integration
async def test_f01_default_wire_and_profile_visibility(
    test_env: dict[str, Any],
    c21_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
) -> None:
    app = test_env["app"]
    settings = test_env["settings"]
    settings.enable_learning_features = True
    worker, worker_engine = create_worker_from_settings(settings)
    transport = httpx.ASGITransport(app=app)
    try:
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000/api/v2/") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000/api/v2/") as other,
        ):
            anonymous = await owner.get("questions", headers=PROFILE)
            _wire(c21_spec, anonymous, "/questions", 401)
            csrf, _ = await _login(owner, test_env["accounts"]["learner1@example.invalid"])
            await _login(other, test_env["accounts"]["learner2@example.invalid"])

            catalog = _wire(c21_spec, await owner.get("questions"), "/questions", 200)
            assert len(catalog["items"]) == 4
            _wire(c21_spec, await owner.get("vocabulary"), "/vocabulary", 200)
            _wire(candidate_spec, await owner.get("vocabulary", headers=PROFILE), "/vocabulary", 200, custom=True)

            private_question = await owner.post(
                "questions",
                headers=_headers(csrf, "private-question"),
                json={"skill": "writing", "task": "task2", "module": "academic", "prompt": f"{SYNTHETIC}. Private prompt."},
            )
            bank = _wire(candidate_spec, private_question, "/questions", 201, custom=True)
            assert bank["source"] == "custom"
            private_path = f"questions/{bank['question_id']}"
            assert (await other.get(private_path, headers=PROFILE)).status_code == 404
            assert (await owner.get(private_path)).json() == bank
            assert (await owner.get("questions")).json() == catalog

            page = _wire(
                candidate_spec,
                await owner.get("questions", params={"source": "all", "limit": 4}, headers=PROFILE),
                "/questions",
                200,
                custom=True,
            )
            assert page["has_more"] and page["next_cursor"]
            saved_page = _wire(
                candidate_spec,
                await owner.get("questions", params={"limit": 4, "cursor": page["next_cursor"]}, headers=PROFILE),
                "/questions",
                200,
                custom=True,
            )
            assert [item["question_id"] for item in saved_page["items"]] == [bank["question_id"]]

            legacy_audio = _wire(
                c21_spec,
                await owner.post("speaking/audio-artifacts", files=_audio_files(), data={"part": "part1"},
                                 headers=_headers(csrf, "legacy-audio")),
                "/speaking/audio-artifacts",
                201,
            )
            legacy_recording = legacy_audio["audio_artifact_id"]
            _wire(c21_spec, await owner.get(f"speaking/audio-artifacts/{legacy_recording}"),
                  "/speaking/audio-artifacts/{audio_artifact_id}", 200)
            legacy_part = {"part": "part1", "prompt": f"{SYNTHETIC}. Legacy prompt.", "audio_artifact_id": legacy_recording}
            legacy_speaking = {
                "task": "part1",
                "mode": "daily",
                "parts": [legacy_part],
                "consent": {"cloud_text": False, "cloud_audio": True},
            }
            legacy_speaking_created = _wire(
                c21_spec,
                await owner.post("speaking/submissions", json=legacy_speaking, headers=_headers(csrf, "legacy-speaking")),
                "/speaking/submissions",
                201,
            )
            legacy_speaking_id = legacy_speaking_created["submission_id"]
            speaking_snapshot = _wire(
                c21_spec, await owner.get(f"submissions/{legacy_speaking_id}"), "/submissions/{submission_id}", 200,
            )
            assert speaking_snapshot["speaking_parts"] == [{**legacy_part, "question_id": None, "question_version": "v1"}]
            assert speaking_snapshot["prompt_id"] is None and speaking_snapshot["prompt_version"] is None

            legacy_writing = {
                "task": "task2", "task_subtype": "academic_essay", "module": "academic", "mode": "daily",
                "prompt": f"{SYNTHETIC}. Discuss local transit.", "answer": f"{SYNTHETIC}. Transit can help people.",
                "consent": {"cloud_text": False, "cloud_image": False},
            }
            writers = [
                await owner.post("writing/submissions", json=legacy_writing, headers=_headers(csrf, "legacy-writing")),
                await owner.post("writing/submissions", json={**legacy_writing, "custom_question_id": bank["question_id"]},
                                 headers=_headers(csrf, "custom-writing", custom=True)),
            ]
            legacy_writing_id = _wire(c21_spec, writers[0], "/writing/submissions", 201)["submission_id"]
            custom_writing_id = _wire(
                candidate_spec, writers[1], "/writing/submissions", 201, custom=True
            )["submission_id"]
            custom_snapshot = _wire(
                candidate_spec, await owner.get(f"submissions/{custom_writing_id}", headers=PROFILE),
                "/submissions/{submission_id}", 200, custom=True,
            )
            assert custom_snapshot["prompt_snapshot"]["custom_question_id"] == bank["question_id"]
            _wire(c21_spec, await owner.get(f"submissions/{custom_writing_id}"), "/submissions/{submission_id}", 200)

            question_text = f"{SYNTHETIC}. How often do you use local transit?"
            custom_audio = _wire(
                candidate_spec,
                await owner.post("speaking/audio-artifacts", files=_audio_files(),
                                 data={"part": "part1", "question_item_id": "q1", "question_text": question_text},
                                 headers=_headers(csrf, "custom-audio", custom=True)),
                "/speaking/audio-artifacts",
                201,
                custom=True,
            )
            assert custom_audio["question_item_id"] == "q1"
            single_body = {
                **legacy_speaking, "assessment_scope": "single_question",
                "parts": [{"part": "part1", "prompt": question_text, "question_item_id": "q1",
                           "audio_artifact_id": custom_audio["audio_artifact_id"]}],
            }
            single_id = _wire(
                candidate_spec,
                await owner.post("speaking/submissions", json=single_body, headers=_headers(csrf, "single", custom=True)),
                "/speaking/submissions",
                201,
                custom=True,
            )["submission_id"]
            _wire(c21_spec, await owner.get(f"submissions/{single_id}"), "/submissions/{submission_id}", 404)
            single_snapshot = _wire(
                candidate_spec, await owner.get(f"submissions/{single_id}", headers=PROFILE),
                "/submissions/{submission_id}", 200, custom=True,
            )
            assert single_snapshot["prompt_snapshot"]["question_item_id"] == "q1"
            assert (await other.get(f"submissions/{single_id}", headers=PROFILE)).status_code == 404

            visible_page = _wire(c21_spec, await owner.get("submissions?limit=1"), "/submissions", 200)
            assert visible_page["has_more"]
            assert visible_page["items"][0]["submission_id"] == custom_writing_id
            extended_page = _wire(candidate_spec, await owner.get("submissions?limit=1", headers=PROFILE),
                                  "/submissions", 200, custom=True)
            assert extended_page["items"][0]["submission_id"] == single_id

            writing_assessment = _wire(
                c21_spec,
                await owner.post("assessments", json={"submission_id": legacy_writing_id},
                                 headers=_headers(csrf, "writing-assessment")),
                "/assessments",
                202,
            )
            writing_result = await worker.process_one(target_job_id=writing_assessment["job_id"])
            assert writing_result.final_state == "succeeded", writing_result
            _wire(c21_spec, await owner.get(f"jobs/{writing_assessment['job_id']}"), "/jobs/{job_id}", 200)
            _wire(c21_spec, await owner.get(f"assessments/{writing_assessment['assessment_id']}"),
                  "/assessments/{assessment_id}", 200)

            single_job_body = {"submission_id": single_id}
            _wire(c21_spec, await owner.post("assessments", json=single_job_body, headers=_headers(csrf, "invisible")),
                  "/assessments", 404)
            single_assessment = _wire(
                candidate_spec,
                await owner.post("assessments", json=single_job_body, headers=_headers(csrf, "single-assessment", custom=True)),
                "/assessments",
                202,
                custom=True,
            )
            single_job_path = f"jobs/{single_assessment['job_id']}"
            single_assessment_path = f"assessments/{single_assessment['assessment_id']}"
            for path, contract_path in (
                (single_job_path, "/jobs/{job_id}"),
                (single_assessment_path, "/assessments/{assessment_id}"),
                (single_assessment_path + "/disputes", "/assessments/{assessment_id}/disputes"),
            ):
                _wire(c21_spec, await owner.get(path), contract_path, 404)
            _wire(c21_spec, await owner.post(single_job_path + "/cancel", headers=_headers(csrf, "hidden-cancel")),
                  "/jobs/{job_id}/cancel", 404)
            _wire(c21_spec, await owner.post(single_job_path + "/retry", headers=_headers(csrf, "hidden-retry")),
                  "/jobs/{job_id}/retry", 404)
            _wire(candidate_spec, await owner.get(single_job_path, headers=PROFILE), "/jobs/{job_id}", 200, custom=True)
            _wire(candidate_spec, await owner.get(single_assessment_path + "/disputes", headers=PROFILE),
                  "/assessments/{assessment_id}/disputes", 200, custom=True)

            assessments = _wire(c21_spec, await owner.get("assessments?limit=1"), "/assessments", 200)
            assert len(assessments["items"]) == 1 and not assessments["has_more"]
            assert assessments["items"][0]["assessment_id"] == writing_assessment["assessment_id"]

            export = _wire(
                c21_spec, await owner.post("privacy/export", headers=_headers(csrf, "legacy-export")),
                "/privacy/export", 200,
            )
            assert export["submissions_count"] == len(export["submissions"]) == 3
            assert export["assessments_count"] == len(export["assessments"]) == 1
            assert {item["submission_id"] for item in export["submissions"]} == {
                legacy_writing_id, legacy_speaking_id, custom_writing_id,
            }
            extended_export = _wire(
                candidate_spec,
                await owner.post("privacy/export", headers=_headers(csrf, "custom-export", custom=True)),
                "/privacy/export", 200, custom=True,
            )
            assert extended_export["submissions_count"] == 4
            assert extended_export["assessments_count"] == 2
            assert extended_export["custom_questions"] == [bank]
            collision = await owner.post("privacy/export", headers=_headers(csrf, "legacy-export", custom=True))
            assert collision.status_code == 409 and collision.json()["error"]["code"] == "idempotency_conflict"
    finally:
        await worker_engine.dispose()


@pytest.mark.integration
async def test_f01_profile_errors_cors_and_existing_c21_audio_receipt(
    test_env: dict[str, Any],
    c21_spec: dict[str, Any],
) -> None:
    app = test_env["app"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000/api/v2/",
    ) as client:
        csrf, user_id = await _login(client, test_env["accounts"]["learner1@example.invalid"])
        for response, code in (
            (await client.get("questions?source=custom"), "api_profile_required"),
            (await client.get("submissions?custom_question_id=invalid"), "api_profile_required"),
            (await client.get("questions", headers={"X-SW-API-Profile": "unknown"}), "unsupported_api_profile"),
            (await client.post("writing/submissions", json={"prompt_title": None},
                               headers=_headers(csrf, "require-write-profile")), "api_profile_required"),
            (await client.post("speaking/submissions", json={"parts": [{"question_item_id": None}]},
                               headers=_headers(csrf, "require-speak-profile")), "api_profile_required"),
            (await client.post("speaking/audio-artifacts", files=_audio_files(),
                               data={"metadata_json": '{"part":"part1","question_item_id":null}'},
                               headers=_headers(csrf, "require-audio-profile")), "api_profile_required"),
        ):
            assert response.status_code == 422 and response.json()["error"]["code"] == code, response.text
            assert response.headers["cache-control"] == "no-store"

        no_csrf = await client.post("writing/submissions", json={"custom_question_id": "invalid"}, headers=PROFILE)
        assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf_invalid"
        origin = "http://127.0.0.1:3000"
        preflight = await client.options(
            "writing/submissions",
            headers={
                "Origin": origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-sw-api-profile,x-csrf-token,idempotency-key",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert "x-sw-api-profile" in preflight.headers["access-control-allow-headers"].lower()

        old_shape = _wire(
            c21_spec,
            await client.post("speaking/audio-artifacts", files=_audio_files(), data={"part": "part1"},
                              headers=_headers(csrf, "create-fixture-audio")),
            "/speaking/audio-artifacts", 201,
        )
        # Recreate the exact immutable C21 receipt signature, independent of the runtime's profile helpers.
        original = {
            "file_sha256": hashlib.sha256(_wav()).hexdigest(), "byte_length": len(_wav()),
            "media_type": "audio/wav", "part": "part1", "question_id": None,
            "question_version": "v1", "source_recording": "file_upload",
        }
        encoded = json.dumps(original, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        async with app.state.session_factory() as session:
            session.add(IdempotencyRecord(
                user_id=user_id, route_key="POST:/api/v2/speaking/audio-artifacts", idempotency_key="c21-receipt",
                request_sha256=hashlib.sha256(encoded).hexdigest(), status_code=201,
                response_json=json.dumps(old_shape), created_at=utc_now(),
            ))
            await session.commit()

        replay = _wire(
            c21_spec,
            await client.post("speaking/audio-artifacts", files=_audio_files(), data={"part": "part1"},
                              headers=_headers(csrf, "c21-receipt")),
            "/speaking/audio-artifacts", 201,
        )
        assert replay == old_shape
        different_profile = await client.post(
            "speaking/audio-artifacts", files=_audio_files(), data={"part": "part1"},
            headers=_headers(csrf, "c21-receipt", custom=True),
        )
        assert different_profile.status_code == 409
        assert different_profile.json()["error"]["code"] == "idempotency_conflict"
