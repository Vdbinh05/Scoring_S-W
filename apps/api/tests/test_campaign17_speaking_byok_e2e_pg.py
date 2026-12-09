"""End-to-end HTTP + Worker + PostgreSQL 16.14 test suite for Campaign 17 (`sw-api-v2` Speaking, BYOK & Common v2).

Covers (`SPEAKING_LOCAL_E2E`, `BYOK_LOCAL_E2E`, `POSTGRES_CONCURRENCY`, `C13-BE-04..07`):
- Private audio upload validation (`16 kHz mono PCM WAV`, `5s` valid Ogg/Opus `short_rest`, `35s` Ogg/Opus
  `chunked_unscripted_rest_gated`, unknown `-1` granule Ogg/Opus rejected fail-closed `422 audio_duration_unverifiable`).
- Anti-BOLA owner A vs B (`404` on foreign audio artifacts and BYOK connections).
- Speaking without BYOK -> ASR runs (`raw_text` preserving fillers vs `normalized_text`), `P=null`, `overall_estimate=null`,
  `quality="incomplete"`, `pa_status="skipped_no_byok"`.
- Personal Azure Speech `F0` BYOK lifecycle:
  - Connect (`masked_key="****"`, zero raw secret in JSON/logs), unverified `f0_tier_verified=false` gating PA (`pa_status="withheld"`, `P=null`).
  - Zero-outbound `/verify` (`f0_portal_verified_ack=true` -> `ready_when_consented`, `outbound_performed=false`).
  - Full 3-part `speaking_full` through `AssessmentWorker` + `MandatorySpeechPolicyQuotaGateway` using `MockTransport`
    `GroqWhisperAsrAdapter` (`10s` billing floor per clip = `30s` on `speech_stt_audio`) + `MockTransport`
    `AzurePronunciationAdapter` (unscripted header omitting `ReferenceText`/`EnableMiscue`, omitting `CompletenessScore`,
    `max_concurrent=1` on `speech_pa_audio`) -> `provisional`, `FC/LR/GRA/P` all non-null, asset/part-bound `AudioEvidenceV2`.
  - `/rotate` increments `key_version` without resetting `speech_pa_audio` `QuotaLedger`.
  - `/disconnect` zeroes secret and atomically cancels queued/deferred jobs + stamps `OutboxEvent`.
- Common v2 endpoints: account preferences (`PATCH` never mutates past submission consent), cursor history, job cancel & retry
  (`409 post_dispatch_retry_forbidden` on unknown post-dispatch usage), admin masked provider registry (`403` learner vs `200` admin),
  and privacy self-service export + step-up account erasure (`DELETE MY ACCOUNT`).
- Real PostgreSQL 16.14 `@pytest.mark.postgres` concurrent `disconnect_connection` vs worker `process_one()` race.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentJob, OutboxEvent, QuotaReservation, Submission
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.worker import create_worker_from_settings
from sqlalchemy import select
from tests.test_postgres_skip_locked import isolated_disposable_pg_dsn  # noqa: F401

from services.byok.vault import ByokVaultService
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.providers.speech_adapters import AzurePronunciationAdapter, GroqWhisperAsrAdapter
from services.quota.manager import QuotaManager
from services.storage.audio_probe import synthesize_ogg_opus_bytes
from services.worker.runner import AssessmentWorker

SYNTH = "synthetic_input; not an accuracy measurement"


def _synth_pcm16_wav(*, duration_ms: int = 3000, sample_rate: int = 16000, channels: int = 1) -> bytes:
    num_frames = int(sample_rate * (duration_ms / 1000.0))
    block_align = channels * 2
    byte_rate = sample_rate * block_align
    pcm = b"\x00\x00" * (num_frames * channels)
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            channels,
            sample_rate,
            byte_rate,
            block_align,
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


@pytest.mark.integration
async def test_c17_speaking_byok_and_common_v2_full_lifecycle_metering_honesty_and_privacy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _deny_net(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Outbound network sockets are forbidden in Campaign 17 offline E2E tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny_net)
    monkeypatch.setattr(socket, "create_connection", _deny_net)

    master_bytes = os.urandom(32)
    master_b64 = base64.b64encode(master_bytes).decode("ascii")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c17_e2e.db').as_posix()}"
    priv_dir = tmp_path / "priv_c17"

    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=priv_dir,
        BYOK_MASTER_KEY_B64=master_b64,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
        ENABLE_PRIVACY_SELF_SERVICE=True,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u_a = accounts["learner1@example.invalid"]
        u_b = accounts["learner2@example.invalid"]
        u_admin = accounts["admin@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client_a, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client_b, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client_admin:
            csrf_a = await _login_v2(client_a, u_a["email"], u_a["password"])
            csrf_b = await _login_v2(client_b, u_b["email"], u_b["password"])
            csrf_admin = await _login_v2(client_admin, u_admin["email"], u_admin["password"])

            # --- 1. Audio Artifact Upload Validation: WAV, 5s Ogg/Opus, 35s Ogg/Opus (>30s), & Unknown-Granule Reject ---
            ogg_bad = synthesize_ogg_opus_bytes(duration_ms=5000, valid_granule=False)
            r_bad_ogg = await client_a.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-aud-bad-ogg"},
                files={"file": ("unknown.ogg", ogg_bad, "audio/ogg")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert r_bad_ogg.status_code == 422
            assert r_bad_ogg.json()["error"]["code"] == "audio_duration_unverifiable"

            ogg_35s = synthesize_ogg_opus_bytes(duration_ms=35_000, valid_granule=True)
            r_long_ogg = await client_a.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-aud-35s-ogg"},
                files={"file": ("part2_long.ogg", ogg_35s, "audio/ogg")},
                data={"metadata_json": json.dumps({"part": "part2", "source_recording": "synthetic_fixture"})},
            )
            assert r_long_ogg.status_code == 201, r_long_ogg.text
            assert r_long_ogg.json()["duration_verified"] is True
            assert r_long_ogg.json()["pa_short_audio_eligible"] is False
            assert r_long_ogg.json()["pa_mode_supported"] == "chunked_unscripted_rest_gated"

            # Upload 3 valid short-audio clips (part1 WAV 3s, part2 Ogg/Opus 5s, part3 WAV 4s)
            wav_p1 = _synth_pcm16_wav(duration_ms=3000)
            ogg_p2 = synthesize_ogg_opus_bytes(duration_ms=5000, valid_granule=True)
            wav_p3 = _synth_pcm16_wav(duration_ms=4000)

            art_p1 = (
                await client_a.post(
                    "/api/v2/speaking/audio-artifacts",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-art-p1"},
                    files={"file": ("p1.wav", wav_p1, "audio/wav")},
                    data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
                )
            ).json()
            art_p2 = (
                await client_a.post(
                    "/api/v2/speaking/audio-artifacts",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-art-p2"},
                    files={"file": ("p2.ogg", ogg_p2, "audio/ogg")},
                    data={"metadata_json": json.dumps({"part": "part2", "source_recording": "synthetic_fixture"})},
                )
            ).json()
            art_p3 = (
                await client_a.post(
                    "/api/v2/speaking/audio-artifacts",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-art-p3"},
                    files={"file": ("p3.wav", wav_p3, "audio/wav")},
                    data={"metadata_json": json.dumps({"part": "part3", "source_recording": "synthetic_fixture"})},
                )
            ).json()
            assert art_p1["pa_short_audio_eligible"] is True
            assert art_p2["pa_short_audio_eligible"] is True
            assert art_p3["pa_short_audio_eligible"] is True

            # Anti-BOLA: User B gets 404 on User A's audio artifact
            assert (await client_b.get(f"/api/v2/speaking/audio-artifacts/{art_p1['audio_artifact_id']}")).status_code == 404

            # --- 2. Speaking Without BYOK -> Transcript-Only Incomplete (`P=null`, `overall_estimate=null`) ---
            worker_local, w_eng_local = create_worker_from_settings(cfg)
            try:
                sub_no_byok = await client_a.post(
                    "/api/v2/speaking/submissions",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-spk-no-byok"},
                    json={
                        "task": "part1",
                        "mode": "daily",
                        "parts": [
                            {
                                "part": "part1",
                                "prompt": f"[{SYNTH}] How do you usually commute on weekdays?",
                                "question_version": "v1",
                                "audio_artifact_id": art_p1["audio_artifact_id"],
                            }
                        ],
                        "consent": {"cloud_text": False, "cloud_audio": False},
                        "locale": "vi",
                    },
                )
                assert sub_no_byok.status_code == 201, sub_no_byok.text
                ass_no_byok = (
                    await client_a.post(
                        "/api/v2/assessments",
                        headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-ass-no-byok"},
                        json={"submission_id": sub_no_byok.json()["submission_id"]},
                    )
                ).json()
                await worker_local.process_one()

                job_nb = (await client_a.get(f"/api/v2/jobs/{ass_no_byok['job_id']}")).json()
                assert job_nb["state"] == "succeeded", job_nb
                assert job_nb["asr_status"] == "succeeded"
                assert job_nb["pa_status"] == "skipped_no_byok"

                res_nb = (await client_a.get(f"/api/v2/assessments/{ass_no_byok['assessment_id']}")).json()
                assert res_nb["quality"] == "incomplete"
                assert res_nb["overall_estimate"] is None
                assert res_nb["is_four_skill_ielts_overall"] is False
                p_crit_nb = next(c for c in res_nb["criteria"] if c["code"] == "P")
                assert p_crit_nb["band"] is None
                assert "Um" in res_nb["speaking_transcript"]["raw_text"]
                assert "Um" not in res_nb["speaking_transcript"]["normalized_text"]
            finally:
                await w_eng_local.dispose()

            # --- 3. Personal Azure F0 BYOK Connect -> Unverified Gate -> Verify -> Full 3-Part MockTransport Worker ---
            raw_az_key_1 = "az_personal_f0_secret_key_alpha_11223344"
            raw_az_key_2 = "az_personal_f0_secret_key_rotated_99887766"

            byok_create = await client_a.post(
                "/api/v2/byok/connections",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-byok-create-1"},
                json={
                    "region": "southeastasia",
                    "resource_slug": "learner-a-f0-speech",
                    "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                    "api_key": raw_az_key_1,
                    "tier": "F0",
                    "enable_paid_prosody": False,
                    "shared_f0_opt_in": False,
                    "f0_portal_verified_ack": False,
                    "consent_cloud_audio": True,
                },
            )
            assert byok_create.status_code == 201, byok_create.text
            assert raw_az_key_1 not in byok_create.text
            conn_body = byok_create.json()
            conn_id = conn_body["connection_id"]
            assert conn_body["masked_key"] == "****"
            assert conn_body["f0_tier_verified"] is False
            assert conn_body["outbound_gate_status"] == "blocked_unverified_f0_tier"
            assert conn_body["aad_envelope_version"] == "sw-byok-v2"

            # User B cannot view, verify, rotate, or disconnect User A's BYOK connection
            assert (await client_b.get(f"/api/v2/byok/connections/{conn_id}")).status_code == 404
            assert (
                await client_b.post(
                    f"/api/v2/byok/connections/{conn_id}/disconnect",
                    headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": "c17-bola-disc"},
                )
            ).status_code == 404

            # Verify F0 Portal attestation (0 outbound calls)
            ver_resp = await client_a.post(
                f"/api/v2/byok/connections/{conn_id}/verify",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-byok-verify-1"},
                json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
            )
            assert ver_resp.status_code == 200, ver_resp.text
            assert ver_resp.json()["outbound_performed"] is False
            assert ver_resp.json()["f0_tier_verified"] is True
            assert ver_resp.json()["outbound_gate_status"] == "ready_when_consented"

            # Create full 3-part speaking_full submission referencing verified BYOK connection
            sub_full = await client_a.post(
                "/api/v2/speaking/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-spk-full-1"},
                json={
                    "task": "speaking_full",
                    "mode": "daily",
                    "parts": [
                        {
                            "part": "part1",
                            "prompt": f"[{SYNTH}] How do you travel to work or study?",
                            "question_version": "v1",
                            "audio_artifact_id": art_p1["audio_artifact_id"],
                        },
                        {
                            "part": "part2",
                            "prompt": f"[{SYNTH}] Describe a public library you enjoy visiting.",
                            "question_version": "v1",
                            "audio_artifact_id": art_p2["audio_artifact_id"],
                        },
                        {
                            "part": "part3",
                            "prompt": f"[{SYNTH}] How should cities fund civic spaces?",
                            "question_version": "v1",
                            "audio_artifact_id": art_p3["audio_artifact_id"],
                        },
                    ],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                    "byok_connection_id": conn_id,
                    "locale": "vi",
                },
            )
            assert sub_full.status_code == 201, sub_full.text
            ass_full = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-ass-full-1"},
                    json={"submission_id": sub_full.json()["submission_id"]},
                )
            ).json()

            # Execute through AssessmentWorker + MandatorySpeechPolicyQuotaGateway with MockTransport Groq Whisper + Azure Unscripted PA!
            asr_reqs: list[httpx.Request] = []
            pa_reqs: list[httpx.Request] = []

            def _mock_groq_asr(req: httpx.Request) -> httpx.Response:
                asr_reqs.append(req)
                return httpx.Response(
                    200,
                    json={
                        "task": "transcribe",
                        "language": "en",
                        "duration": 2.6,
                        "text": f"[{SYNTH}] Um public metro transit connects quiet civic libraries reliably.",
                        "segments": [
                            {
                                "id": 0,
                                "start": 0.2,
                                "end": 2.5,
                                "text": f"[{SYNTH}] Um public metro transit connects quiet civic libraries reliably.",
                            }
                        ],
                        "words": [
                            {"word": "Um", "start": 0.2, "end": 0.4},
                            {"word": "public", "start": 0.45, "end": 0.9},
                        ],
                    },
                )

            def _mock_azure_unscripted_pa(req: httpx.Request) -> httpx.Response:
                pa_reqs.append(req)
                assert req.headers["Ocp-Apim-Subscription-Key"] == raw_az_key_1
                pa_hdr = json.loads(base64.b64decode(req.headers["Pronunciation-Assessment"]).decode("utf-8"))
                # Unscripted PA: ReferenceText and EnableMiscue MUST be omitted, Prosody MUST NOT be enabled!
                assert "ReferenceText" not in pa_hdr
                assert "EnableMiscue" not in pa_hdr
                assert "EnableProsodyAssessment" not in pa_hdr
                return httpx.Response(
                    200,
                    json={
                        "RecognitionStatus": "Success",
                        "Duration": 25_000_000,
                        "DisplayText": "Public metro transit connects civic libraries.",
                        "NBest": [
                            {
                                # CompletenessScore intentionally omitted as in unscripted Azure PA!
                                "AccuracyScore": 85.0,
                                "FluencyScore": 82.0,
                                "PronScore": 83.5,
                                "Words": [
                                    {
                                        "Word": "Public",
                                        "Offset": 2_000_000,
                                        "Duration": 4_000_000,
                                        "PronunciationAssessment": {"AccuracyScore": 86.0, "ErrorType": "None"},
                                    }
                                ],
                            }
                        ],
                    },
                )

            vault = ByokVaultService(master_key_bytes=master_bytes)
            mock_asr = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_mock_stt_key_123456",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_groq_asr),
            )
            mock_pa = AzurePronunciationAdapter(
                vault=vault,
                session_factory=app.state.session_factory,
                require_verified_f0_tier=True,
                transport=httpx.MockTransport(_mock_azure_unscripted_pa),
            )
            worker_cloud = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr,
                pa_adapter_resolver=lambda _c: mock_pa,
                min_billed_stt_seconds=10,
            )
            step_full = await worker_cloud.process_one(target_job_id=ass_full["job_id"])
            assert step_full.processed is True and step_full.final_state == "succeeded", step_full
            assert len(asr_reqs) == 3
            assert len(pa_reqs) == 3

            res_full = (await client_a.get(f"/api/v2/assessments/{ass_full['assessment_id']}")).json()
            # C20-SPEECH-01: text-only examiner cannot justify non-null P/overall without validated acoustic rubric;
            # FC/LR/GRA, PA summary, and verified azure_pa_unscripted evidence are preserved honestly.
            assert res_full["quality"] == "incomplete"
            assert res_full["overall_estimate"] is None
            assert res_full["is_four_skill_ielts_overall"] is False
            crit_full = {c["code"]: c["band"] for c in res_full["criteria"]}
            assert crit_full["FC"] == 6.5 and crit_full["LR"] == 6.5 and crit_full["GRA"] == 6.5
            assert crit_full["P"] is None
            # 3 short clips x 10s Groq minimum billing floor = 30s billed!
            assert res_full["speaking_transcript"]["billed_seconds"] == 30
            assert res_full["speaking_transcript"]["pa_summary"]["executed"] is True
            assert res_full["speaking_transcript"]["pa_summary"]["mode"] == "unscripted_short_rest"
            assert any(ev["evidence_source"] == "azure_pa_unscripted" and ev["criterion"] == "P" for ev in res_full["evidence"])

            # Verify BYOK quota summary observed_seconds (3s + 5s + 4s = 12s on speech_pa_audio) & rotate preserves quota!
            byok_before_rot = (await client_a.get(f"/api/v2/byok/connections/{conn_id}")).json()
            assert byok_before_rot["quota"]["observed_seconds"] == 12
            assert byok_before_rot["quota"]["max_concurrent"] == 1

            rot_resp = await client_a.post(
                f"/api/v2/byok/connections/{conn_id}/rotate",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-byok-rot-1"},
                json={"api_key": raw_az_key_2},
            )
            assert rot_resp.status_code == 200, rot_resp.text
            assert raw_az_key_2 not in rot_resp.text
            assert rot_resp.json()["key_version"] == 2
            assert rot_resp.json()["quota"]["observed_seconds"] == 12  # Preserved across rotation!

            # Enqueue another job referencing conn_id, then disconnect BYOK -> atomically cancels pending job!
            ass_pending = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-ass-to-cancel-on-disc"},
                    json={"submission_id": sub_full.json()["submission_id"]},
                )
            ).json()
            disc_resp = await client_a.post(
                f"/api/v2/byok/connections/{conn_id}/disconnect",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-byok-disc-1"},
            )
            assert disc_resp.status_code == 200, disc_resp.text
            assert disc_resp.json()["status"] == "disconnected"
            assert disc_resp.json()["cancelled_pending_jobs"] == 1
            job_after_disc = (await client_a.get(f"/api/v2/jobs/{ass_pending['job_id']}")).json()
            assert job_after_disc["state"] == "cancelled"

            # --- 4. Preferences, Cursor History, Job Cancel/Post-Dispatch Retry Block, Admin, & Privacy ---
            pref_patch = await client_a.patch(
                "/api/v2/users/me/preferences",
                headers={"X-CSRF-Token": csrf_a},
                json={"default_cloud_text_consent": False, "default_cloud_audio_consent": False, "preferred_locale": "en"},
            )
            assert pref_patch.status_code == 200
            # Past submission consent snapshot remains immutable (`cloud_audio=True`)!
            past_snap = (await client_a.get(f"/api/v2/submissions/{sub_full.json()['submission_id']}")).json()
            assert past_snap["consent"]["cloud_audio"] is True

            # Cursor pagination on /api/v2/submissions
            hist_p1 = (await client_a.get("/api/v2/submissions?limit=1")).json()
            assert len(hist_p1["items"]) == 1 and hist_p1["has_more"] is True and hist_p1["next_cursor"]
            hist_p2 = (await client_a.get(f"/api/v2/submissions?limit=1&cursor={hist_p1['next_cursor']}")).json()
            assert len(hist_p2["items"]) == 1
            assert hist_p2["items"][0]["submission_id"] != hist_p1["items"][0]["submission_id"]

            # Job cancel & post-dispatch ambiguous retry block (`409 post_dispatch_retry_forbidden`)
            ass_c = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-job-cancel-1"},
                    json={"submission_id": sub_no_byok.json()["submission_id"]},
                )
            ).json()
            can_res = await client_a.post(
                f"/api/v2/jobs/{ass_c['job_id']}/cancel",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-cancel-call-1"},
            )
            assert can_res.status_code == 200 and can_res.json()["state"] == "cancelled"

            # Create a failed job with reconcile_pending_unknown_usage reservation -> retry MUST return 409!
            qm = QuotaManager(app.state.session_factory)
            amb_ass = (
                await client_a.post(
                    "/api/v2/assessments",
                    headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-amb-job-1"},
                    json={"submission_id": sub_no_byok.json()["submission_id"]},
                )
            ).json()
            led_id = await qm.ensure_ledger(
                stable_resource_key="provider:groq",
                modality_meter="writing_text",
                period_bucket="2026-12-08",
                user_id=u_a["user_id"],
                budget_limit=50,
            )
            h_amb = await qm.reserve(
                ledger_id=led_id,
                user_id=u_a["user_id"],
                usage_event_key="amb-call-1",
                amount=1,
                job_id=amb_ass["job_id"],
            )
            await qm.mark_dispatch_started(h_amb.reservation_id)
            await qm.reconcile_failure_or_crash(h_amb.reservation_id)
            async with app.state.session_factory() as db_s:
                async with db_s.begin():
                    j_row = (
                        await db_s.execute(select(AssessmentJob).where(AssessmentJob.id == amb_ass["job_id"]))
                    ).scalar_one()
                    j_row.state = "failed"
                    j_row.reason_code = "network_error"

            retry_amb = await client_a.post(
                f"/api/v2/jobs/{amb_ass['job_id']}/retry",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-retry-amb-1"},
            )
            assert retry_amb.status_code == 409
            assert retry_amb.json()["error"]["code"] == "post_dispatch_retry_forbidden"

            # Admin providers: 403 for learner, 200 for admin (`accuracy_status == "not_measured"`, 0 secrets)
            assert (await client_a.get("/api/v2/admin/providers")).status_code == 403
            adm_res = await client_admin.get("/api/v2/admin/providers")
            assert adm_res.status_code == 200
            assert adm_res.json()["accuracy_status"] == "not_measured"
            assert adm_res.json()["calibration_registry_count"] == 0
            assert (
                await client_admin.post(
                    "/api/v2/admin/invitations",
                    headers={"X-CSRF-Token": csrf_admin, "Idempotency-Key": "c17-adm-inv"},
                )
            ).status_code == 503

            # Privacy export (excludes BYOK ciphertexts/raw keys) & step-up account delete
            exp_res = await client_a.post(
                "/api/v2/privacy/export",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-priv-exp-1"},
            )
            assert exp_res.status_code == 200, exp_res.text
            assert raw_az_key_1 not in exp_res.text and raw_az_key_2 not in exp_res.text
            assert exp_res.json()["submissions_count"] >= 2

            bad_del = await client_a.post(
                "/api/v2/privacy/delete",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-priv-del-bad"},
                json={"current_password": "wrong_password_123", "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert bad_del.status_code == 401

            ok_del = await client_a.post(
                "/api/v2/privacy/delete",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "c17-priv-del-ok"},
                json={"current_password": u_a["password"], "confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert ok_del.status_code == 200, ok_del.text
            assert ok_del.json()["status"] == "erased"
            assert ok_del.json()["purged_private_artifacts"] >= 3
            assert ok_del.json()["session_revoked"] is True

            # Session is revoked & User A no longer exists
            assert (await client_a.get("/api/v2/auth/me")).status_code == 401
    finally:
        await app.state.engine.dispose()


@pytest.mark.postgres
async def test_c17_postgres_byok_disconnect_vs_concurrent_worker_claim_race(
    isolated_disposable_pg_dsn: str,  # noqa: F811
) -> None:
    """Real PostgreSQL 16.14 concurrency proof (`C13-BE-04` / §17.3):
    Standard online Alembic migration (`0001 -> 0005_sw_api_v2_verticals`) + concurrent `vault.disconnect_connection`
    racing against `worker.process_one()` across two separate asyncpg engines:
    - Zero outbound PA or scoring calls occur on disconnected BYOK jobs;
    - Every job terminates in `'cancelled'` (`byok_disconnected`);
    - Zero undispatched orphan `OutboxEvent` rows remain, and zero deadlocks/integrity errors occur.
    """
    env = {**os.environ, "DATABASE_URL": isolated_disposable_pg_dsn, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-B", "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
    )

    accounts = await seed_ephemeral_dev_users(
        database_url=isolated_disposable_pg_dsn,
        create_schema_if_sqlite=False,
    )
    uid = accounts[0]["user_id"]
    vault = ByokVaultService(master_key_bytes=os.urandom(32))

    eng_a = build_async_engine(isolated_disposable_pg_dsn)
    eng_b = build_async_engine(isolated_disposable_pg_dsn)
    sf_a = build_session_factory(eng_a)
    sf_b = build_session_factory(eng_b)

    examiner_calls = 0

    class _CountingExaminer(DeterministicFixtureExaminer):
        async def evaluate(self, *args: Any, **kwargs: Any) -> Any:
            nonlocal examiner_calls
            examiner_calls += 1
            return await super().evaluate(*args, **kwargs)

    try:
        job_ids: list[str] = []
        async with sf_a() as db:
            async with db.begin():
                view = await vault.store_azure_connection(
                    db,
                    user_id=uid,
                    region="eastus",
                    resource_slug="pg-race-f0-speech",
                    endpoint_url="https://eastus.stt.speech.microsoft.com",
                    plaintext_api_key="az_pg16_race_secret_key_0123456789",
                    tier="F0",
                )
                conn_id = view.connection_id
                now = utc_now()
                for i in range(4):
                    sub_id = uuid7_str()
                    ass_id = uuid7_str()
                    job_id = uuid7_str()
                    job_ids.append(job_id)
                    db.add(
                        Submission(
                            id=sub_id,
                            user_id=uid,
                            skill="writing",
                            task="task2",
                            mode="daily",
                            prompt=f"[{SYNTH}] Prompt {i}",
                            answer=f"[{SYNTH}] Candidate response {i} for BYOK disconnect race.",
                            answer_sha256="a" * 64,
                            answer_code_points=52,
                            consent_cloud_text=False,
                            byok_connection_id=conn_id,
                            created_at=now,
                        )
                    )
                    await db.flush()
                    db.add(
                        Assessment(
                            id=ass_id,
                            user_id=uid,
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
                            user_id=uid,
                            assessment_id=ass_id,
                            byok_connection_id=conn_id,
                            state="queued",
                            pipeline_stage="queued",
                            attempt_count=0,
                            max_attempts=3,
                            next_attempt_at=now,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    await db.flush()
                    db.add(
                        OutboxEvent(
                            event_type="assessment.requested.v2",
                            job_id=job_id,
                            payload_json=json.dumps({"job_id": job_id}),
                            created_at=now,
                            dispatched_at=None,
                        )
                    )

        worker = AssessmentWorker(
            session_factory=sf_b,
            examiner_resolver=lambda *_a, **_kw: _CountingExaminer(),
        )

        barrier = asyncio.Event()

        async def _disconnect_task() -> int:
            await barrier.wait()
            async with sf_a() as db_disc:
                async with db_disc.begin():
                    _safe_view, cancelled_jobs = await vault.disconnect_connection(
                        db_disc,
                        acting_user_id=uid,
                        connection_id=conn_id,
                    )
                    return cancelled_jobs

        async def _worker_drain_task() -> list[str]:
            await barrier.wait()
            states: list[str] = []
            for _ in range(4):
                out = await worker.process_one()
                if not out.processed:
                    break
                if out.final_state:
                    states.append(out.final_state)
            return states

        t_disc = asyncio.create_task(_disconnect_task())
        t_work = asyncio.create_task(_worker_drain_task())
        barrier.set()
        cancelled_by_disc, worker_states = await asyncio.gather(t_disc, t_work)

        # Drain any job that remained queued if worker exited early before disconnect committed
        while (await worker.process_one()).processed:
            pass

        async with sf_a() as db_chk:
            jobs_final = (
                await db_chk.execute(select(AssessmentJob).where(AssessmentJob.id.in_(job_ids)))
            ).scalars().all()
            assert len(jobs_final) == 4
            for jf in jobs_final:
                assert jf.state == "cancelled", (jf.id, jf.state, jf.reason_code)
                assert jf.reason_code == "byok_disconnected"

            undispatched = (
                await db_chk.execute(
                    select(OutboxEvent).where(
                        OutboxEvent.job_id.in_(job_ids),
                        OutboxEvent.dispatched_at.is_(None),
                    )
                )
            ).scalars().all()
            assert len(undispatched) == 0

            res_rows = (
                await db_chk.execute(select(QuotaReservation).where(QuotaReservation.job_id.in_(job_ids)))
            ).scalars().all()
            assert len(res_rows) == 0

        assert examiner_calls == 0
        assert cancelled_by_disc + len(worker_states) >= 4
    finally:
        await eng_a.dispose()
        await eng_b.dispose()
