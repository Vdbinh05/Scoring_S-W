"""Campaign 21-LQ T12 (`C20-SPEECH-04` P2) & T16 (`C20-SPEECH-03` P2) tests.

Uses strictly local SQLite, synthetic Ogg/Opus & PCM16 WAV audio, and fake/mock transports (0 external sockets).

Verifies:
- `C20-SPEECH-04` (T12):
  * A 35-second decoded Ogg/Opus clip where fake Whisper ASR reports 2s MUST NOT settle to 10s
    merely from reported duration; `estimated_billed_units` / `billed_seconds` and `speech_stt_audio`
    ledger `app_observed_usage` stay at `35` while `provider_reported_seconds` preserves `2` separately.
  * `TranscriptResult` exposes distinct `decoded_duration_seconds`, `provider_reported_audio_seconds`,
    `estimated_billed_units`, and `billing_basis` (`"decoded_input_estimate"` vs `"authoritative_provider_usage"`).
  * API assessment includes explicit limitation distinguishing local decoded-input billing estimates from
    authoritative provider billing; short 2.4s clips still honor the 10s provider minimum floor.
- `C20-SPEECH-03` (T16):
  * Missing cloud text consent (`consent.cloud_text=False`) OR zero/exhausted text budget MUST fail
    BEFORE dispatching or metering ASR (0 ASR HTTP calls, 0 `speech_stt_audio` usage events/reservations).
  * Terminal ASR/speaking denials never leave `asr_status` or `pa_status` stuck in `"pending"`.
  * A later transient text-examiner failure AFTER ASR succeeds persists an honest `incomplete` partial
    transcript-only assessment (with verified ASR transcript/evidence and null bands) without a blind
    ASR re-billing retry loop.
"""
from __future__ import annotations

import base64
import io
import json
import os
import struct
import uuid
import wave
from pathlib import Path

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import QuotaLedger, QuotaReservation, UsageEvent
from app.main import create_app
from sqlalchemy import select

from services.providers.adapters import GroqAdapter
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.providers.speech_adapters import GroqWhisperAsrAdapter
from services.quota.manager import QuotaManager
from services.storage.audio_probe import synthesize_ogg_opus_bytes
from services.worker.runner import AssessmentWorker

SYNTH = "synthetic_input; not an accuracy measurement"
ORIGIN = "http://127.0.0.1:3000"


def _synth_pcm16_wav(duration_ms: int = 2400, sample_rate: int = 16000) -> bytes:
    n_frames = max(1, int(sample_rate * duration_ms / 1000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)
    return buf.getvalue()


def _csrf_headers(csrf: str) -> dict[str, str]:
    return {
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(uuid.uuid4()),
        "Origin": ORIGIN,
    }


@pytest.mark.integration
async def test_c21_speech_04_35s_ogg_with_2s_reported_never_understates_billed_usage(
    tmp_path: Path,
) -> None:
    """C20-SPEECH-04 P2:
    - 35-second decoded Ogg/Opus clip where mock ASR reports `duration=1.8s` (`reported=2s`)
      MUST record `decoded_duration_seconds=35`, `provider_reported_audio_seconds=2`,
      `estimated_billed_units=35`, `billing_basis="decoded_input_estimate"`, ledger
      `app_observed_usage=35` (NOT `10`!), and API `billed_seconds=35` + explicit estimate limitation.
    - Short 2.4s WAV with `duration=1.8s` still enforces the 10s Groq floor (`billed_seconds=10`).
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_speech04.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        BYOK_MASTER_KEY_B64=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        learner = next(u for u in users if u["email"] == "learner1@example.invalid")

        ogg_35s = synthesize_ogg_opus_bytes(duration_ms=35_000)
        wav_2400 = _synth_pcm16_wav(duration_ms=2400)
        transcript_text = f"[{SYNTH}] Public transit improves commuter reliability across neighborhoods."

        def _mock_short_report_asr(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "text": transcript_text,
                    "language": "en",
                    "duration": 1.8,
                    "segments": [{"id": 0, "start": 0.12, "end": 1.50, "text": transcript_text}],
                    "words": [{"word": "Public", "start": 0.12, "end": 0.35}],
                },
            )

        # Direct adapter check on 35s Ogg clip with 1.8s provider report
        mock_asr_direct = GroqWhisperAsrAdapter(
            api_key_getter=lambda: "gsk_synthetic_stt_key",
            model="whisper-large-v3-turbo",
            enforce_free_only=True,
            free_tier_verified=True,
            min_billed_seconds=10,
            transport=httpx.MockTransport(_mock_short_report_asr),
        )
        tr_35 = await mock_asr_direct.transcribe(
            ogg_35s,
            content_type="audio/ogg",
            consent_cloud_audio=True,
            part="part1",
        )
        assert tr_35.decoded_duration_ms == 35_000
        assert tr_35.decoded_duration_seconds == 35
        assert tr_35.provider_reported_audio_seconds == 2
        assert tr_35.estimated_billed_units == 35
        assert tr_35.billed_audio_seconds == 35
        assert tr_35.billing_basis == "decoded_input_estimate"

        # Full API + Worker check (35s Ogg + 2.4s WAV floor control)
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

            up_35 = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("long35.ogg", ogg_35s, "audio/ogg")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert up_35.status_code == 201, up_35.text
            art_35_id = up_35.json()["audio_artifact_id"]
            assert up_35.json()["duration_ms"] == 35_000

            mock_asr = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_synthetic_stt_key",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_short_report_asr),
            )
            worker = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: DeterministicFixtureExaminer(),
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr,
                min_billed_stt_seconds=10,
            )

            sub_35 = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Transit?", "audio_artifact_id": art_35_id}],
                    "consent": {"cloud_text": False, "cloud_audio": True},
                },
            )
            assert sub_35.status_code == 201, sub_35.text
            ass_35 = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_35.json()["submission_id"]},
            )
            assert ass_35.status_code == 202, ass_35.text
            step_35 = await worker.process_one(target_job_id=ass_35.json()["job_id"])
            assert step_35.processed is True and step_35.final_state == "succeeded", step_35

            res_35 = (await client.get(f"/api/v2/assessments/{ass_35.json()['assessment_id']}")).json()
            st = res_35["speaking_transcript"]
            assert st["decoded_duration_ms"] == 35_000
            assert st["admission_estimated_seconds"] == 35
            assert st["provider_reported_seconds"] == 2
            assert st["billed_seconds"] == 35, f"Expected conservative 35s billed estimate, got {st}"
            lim_codes = {lim["code"] for lim in res_35["limitations"]}
            assert "speech_billing_estimate_unverified_by_provider" in lim_codes

            # Quota ledger & usage event reflect 35s conservative observed exposure & 2s provider reported separately
            async with app.state.session_factory() as db:
                stt_ledger = (
                    await db.execute(select(QuotaLedger).where(QuotaLedger.modality_meter == "speech_stt_audio"))
                ).scalar_one()
                assert stt_ledger.app_observed_usage == 35
                assert stt_ledger.provider_reported_usage == 2

            # Positive control: 2.4s WAV with 1.8s reported still bills at 10s Groq floor
            up_short = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("short.wav", wav_2400, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert up_short.status_code == 201, up_short.text
            sub_s = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [
                        {
                            "part": "part1",
                            "prompt": f"[{SYNTH}] Short?",
                            "audio_artifact_id": up_short.json()["audio_artifact_id"],
                        }
                    ],
                    "consent": {"cloud_text": False, "cloud_audio": True},
                },
            )
            assert sub_s.status_code == 201, sub_s.text
            ass_s = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_s.json()["submission_id"]},
            )
            assert ass_s.status_code == 202, ass_s.text
            step_s = await worker.process_one(target_job_id=ass_s.json()["job_id"])
            assert step_s.processed is True and step_s.final_state == "succeeded", step_s
            res_s = (await client.get(f"/api/v2/assessments/{ass_s.json()['assessment_id']}")).json()
            assert res_s["speaking_transcript"]["billed_seconds"] == 10
            assert res_s["speaking_transcript"]["provider_reported_seconds"] == 2
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_speech_03_preflight_blocks_before_asr_and_no_pending_terminal_substages(
    tmp_path: Path,
) -> None:
    """C20-SPEECH-03 P2:
    1. Missing cloud text consent (`cloud_text=False`) with cloud text examiner fails BEFORE ASR
       (0 ASR calls, 0 `speech_stt_audio` usage events/reservations, `asr_status != "pending"`).
    2. Zero/exhausted text budget fails BEFORE ASR (0 ASR calls, 0 `speech_stt_audio` usage consumed,
       `asr_status != "pending"`).
    3. Terminal ASR denial (`audio_consent_required`) with BYOK attached never leaves `asr_status`
       or `pa_status` stuck in `"pending"`.
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_speech03_pre.sqlite3').as_posix()}"
    master_bytes = os.urandom(32)
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        BYOK_MASTER_KEY_B64=base64.b64encode(master_bytes).decode("ascii"),
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        learner = next(u for u in users if u["email"] == "learner1@example.invalid")

        wav_2400 = _synth_pcm16_wav(duration_ms=2400)
        asr_calls: list[str] = []
        text_calls: list[str] = []

        def _mock_asr(req: httpx.Request) -> httpx.Response:
            asr_calls.append(str(req.url))
            return httpx.Response(
                200,
                json={
                    "text": f"[{SYNTH}] Should never be called during preflight denial.",
                    "language": "en",
                    "duration": 2.0,
                    "segments": [{"id": 0, "start": 0.1, "end": 1.8, "text": "unused"}],
                },
            )

        def _mock_text(req: httpx.Request) -> httpx.Response:
            text_calls.append(str(req.url))
            return httpx.Response(500, json={"error": "should not reach text transport"})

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
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("part1.wav", wav_2400, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert up.status_code == 201, up.text
            art_id = up.json()["audio_artifact_id"]

            byok_conn = await client.post(
                "/api/v2/byok/connections",
                headers=_csrf_headers(csrf),
                json={
                    "region": "southeastasia",
                    "resource_slug": "c21-s03-res",
                    "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                    "api_key": "synthetic_azure_key_c21_s03",
                    "tier": "F0",
                    "enable_paid_prosody": False,
                    "shared_f0_opt_in": False,
                    "f0_portal_verified_ack": False,
                    "consent_cloud_audio": True,
                },
            )
            assert byok_conn.status_code == 201, byok_conn.text
            byok_id = byok_conn.json()["connection_id"]

            mock_asr = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_synthetic_stt_key",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_asr),
            )
            mock_cloud_text = GroqAdapter(
                api_key_getter=lambda: "gsk_synthetic_text_key",
                free_tier_verified=True,
                transport=httpx.MockTransport(_mock_text),
            )
            qm = QuotaManager(app.state.session_factory)

            # Case 1: Missing cloud_text consent -> MUST fail BEFORE ASR (0 ASR calls, 0 STT usage)
            worker_1 = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: mock_cloud_text,
                quota_manager=qm,
                quota_budget_limit=100,
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr,
                min_billed_stt_seconds=10,
            )
            sub_noconsent = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Commute?", "audio_artifact_id": art_id}],
                    "consent": {"cloud_text": False, "cloud_audio": True},
                },
            )
            assert sub_noconsent.status_code == 201, sub_noconsent.text
            ass_nc = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_noconsent.json()["submission_id"]},
            )
            assert ass_nc.status_code == 202, ass_nc.text
            step_nc = await worker_1.process_one(target_job_id=ass_nc.json()["job_id"])
            assert step_nc.final_state == "failed"
            assert step_nc.reason_code == "consent_required"
            assert asr_calls == [], f"Expected 0 ASR calls before consent_required, got {asr_calls}"
            assert text_calls == []
            job_nc = (await client.get(f"/api/v2/jobs/{ass_nc.json()['job_id']}")).json()
            assert job_nc["state"] == "failed"
            assert job_nc["asr_status"] != "pending", job_nc
            assert job_nc["pa_status"] != "pending", job_nc

            # Case 2: Zero text budget -> MUST fail BEFORE ASR (0 ASR calls, 0 STT usage)
            worker_zero = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: mock_cloud_text,
                quota_manager=qm,
                quota_budget_limit=0,
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr,
                min_billed_stt_seconds=10,
            )
            sub_zero = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Commute?", "audio_artifact_id": art_id}],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                },
            )
            assert sub_zero.status_code == 201, sub_zero.text
            ass_z = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_zero.json()["submission_id"]},
            )
            assert ass_z.status_code == 202, ass_z.text
            step_z = await worker_zero.process_one(target_job_id=ass_z.json()["job_id"])
            assert step_z.final_state == "failed"
            assert step_z.reason_code == "quota_exhausted"
            assert asr_calls == [], f"Expected 0 ASR calls when text budget=0, got {asr_calls}"
            job_z = (await client.get(f"/api/v2/jobs/{ass_z.json()['job_id']}")).json()
            assert job_z["asr_status"] != "pending", job_z
            assert job_z["pa_status"] != "pending", job_z

            # Case 3: Terminal ASR denial (`audio_consent_required`) with BYOK attached -> neither asr_status nor pa_status left pending
            sub_noaud = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Commute?", "audio_artifact_id": art_id}],
                    "byok_connection_id": byok_id,
                    "consent": {"cloud_text": True, "cloud_audio": False},
                },
            )
            assert sub_noaud.status_code == 201, sub_noaud.text
            ass_na = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_noaud.json()["submission_id"]},
            )
            assert ass_na.status_code == 202, ass_na.text
            step_na = await worker_1.process_one(target_job_id=ass_na.json()["job_id"])
            assert step_na.final_state == "failed"
            assert step_na.reason_code == "audio_consent_required"
            job_na = (await client.get(f"/api/v2/jobs/{ass_na.json()['job_id']}")).json()
            assert job_na["asr_status"] == "failed", job_na
            assert job_na["pa_status"] != "pending", job_na

            # Confirm ZERO speech_stt_audio usage events or reservations across all 3 preflight/terminal denials
            async with app.state.session_factory() as db:
                stt_events = (
                    await db.execute(select(UsageEvent).where(UsageEvent.modality_meter == "speech_stt_audio"))
                ).scalars().all()
                stt_resv = (await db.execute(select(QuotaReservation))).scalars().all()
                assert stt_events == [], stt_events
                assert stt_resv == [], stt_resv
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_speech_03_post_asr_transient_text_failure_persists_partial_transcript_without_blind_retry(
    tmp_path: Path,
) -> None:
    """C20-SPEECH-03 P2: When ASR succeeds and downstream text scoring later fails transiently (HTTP 503),
    worker persists an honest `incomplete` partial transcript-only result with null bands and verified ASR
    evidence without re-billing ASR in a blind retry loop.
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_speech03_post.sqlite3').as_posix()}"
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY=None,
        GEMINI_API_KEY=None,
        OPENROUTER_API_KEY=None,
        BYOK_MASTER_KEY_B64=None,
    )
    app = create_app(cfg)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        users = await seed_ephemeral_dev_users(database_url=dsn, create_schema_if_sqlite=False)
        learner = next(u for u in users if u["email"] == "learner1@example.invalid")

        wav_2400 = _synth_pcm16_wav(duration_ms=2400)
        transcript_text = f"[{SYNTH}] Um I walk to the neighborhood library every morning."
        asr_calls = 0

        def _mock_asr_ok(_req: httpx.Request) -> httpx.Response:
            nonlocal asr_calls
            asr_calls += 1
            return httpx.Response(
                200,
                json={
                    "text": transcript_text,
                    "language": "en",
                    "duration": 2.1,
                    "segments": [{"id": 0, "start": 0.10, "end": 1.90, "text": transcript_text}],
                    "words": [{"word": "walk", "start": 0.40, "end": 0.70}],
                },
            )

        def _mock_text_503(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "upstream_unavailable"})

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
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("part1.wav", wav_2400, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert up.status_code == 201, up.text
            art_id = up.json()["audio_artifact_id"]

            mock_asr = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_synthetic_stt_key",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_asr_ok),
            )
            mock_text = GroqAdapter(
                api_key_getter=lambda: "gsk_synthetic_text_key",
                free_tier_verified=True,
                transport=httpx.MockTransport(_mock_text_503),
            )
            worker = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: mock_text,
                quota_manager=QuotaManager(app.state.session_factory),
                quota_budget_limit=100,
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr,
                min_billed_stt_seconds=10,
            )

            sub = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Library?", "audio_artifact_id": art_id}],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                },
            )
            assert sub.status_code == 201, sub.text
            ass = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub.json()["submission_id"]},
            )
            assert ass.status_code == 202, ass.text

            step = await worker.process_one(target_job_id=ass.json()["job_id"])
            assert step.processed is True and step.final_state == "succeeded", step
            assert asr_calls == 1

            # Confirm no blind retry queued after partial transcript materialization
            step_again = await worker.process_one()
            assert step_again.processed is False
            assert asr_calls == 1

            job_after = (await client.get(f"/api/v2/jobs/{ass.json()['job_id']}")).json()
            assert job_after["state"] == "succeeded"
            assert job_after["asr_status"] == "succeeded"

            res = (await client.get(f"/api/v2/assessments/{ass.json()['assessment_id']}")).json()
            assert res["quality"] == "incomplete"
            assert res["overall_estimate"] is None
            assert all(c["band"] is None for c in res["criteria"])
            assert res["speaking_transcript"]["raw_text"] == transcript_text
            assert len(res["speaking_transcript"]["segments"]) == 1
            assert any(ev["evidence_source"] == "asr_transcript" for ev in res["evidence"])
            lim_codes = {lim["code"] for lim in res["limitations"]}
            assert "downstream_text_scoring_unavailable_transcript_preserved" in lim_codes
    finally:
        await app.state.engine.dispose()
