"""Campaign 21-LQ T08 (`C20-SPEECH-01` P1) & T09 (`C20-SPEECH-02` P1) Speaking integrity tests.

Uses strictly local SQLite, synthetic PCM16 WAV audio, and fake/mock transports (0 external sockets).

Verifies:
- `C20-SPEECH-01` (T08):
  * Text-only examiner + Boolean PA flag without validated acoustic rubric consumption MUST NOT
    justify a non-null Pronunciation (`P`) band or dependent `overall_estimate`.
  * Varying fake Azure PA scores (82 vs 12) with identical ASR transcript and text examiner returning
    different guessed `P` bands (6.5 vs 8.5) both yield `P=None`, `overall_estimate=None`,
    `quality="incomplete"`, while preserving `FC/LR/GRA`, separate `pa_summary` provenance, and
    verified `azure_pa_unscripted` audio evidence.
- `C20-SPEECH-02` (T09):
  * Fake ASR response returning `text` + `duration` (e.g. 1500 ms on a 2400 ms WAV) WITHOUT
    `segments`/`words` keeps transcript untimed (`segments=[]`, `words=[]`, `raw_text` preserved)
    and emits ZERO fabricated timed `asr_transcript` evidence items.
  * Negative, inverted, zero-length, out-of-decoded-range, or wrong-asset/part timestamps are NEVER
    clamped into verified ASR evidence.
  * Positive control: valid provider intervals within decoded audio bounds survive intact.
"""
from __future__ import annotations

import base64
import io
import json
import os
import struct
import uuid
import wave
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app

from services.byok.vault import ByokVaultService
from services.providers.base import RawCriterionScore, RawEvidenceItem, RawExaminerEvaluation
from services.providers.speech_adapters import (
    AzurePronunciationAdapter,
    GroqWhisperAsrAdapter,
    _parse_whisper_verbose_json,
)
from services.scoring.prompts import BlindScoringInput
from services.verifier.audio_verifier import CandidateAudioEvidence, verify_v2_speaking_evidence_batch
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


class _ConfigurableSpeakingTextExaminer:
    """Fake text-only Speaking examiner returning caller-chosen `P` band from text only."""

    provider_id = "mock-text-examiner"
    model_version = "mock-text-examiner-v1"
    is_fixture = False

    def __init__(self, *, guessed_p_band: Decimal) -> None:
        self.guessed_p_band = guessed_p_band
        self.seen_prompts: list[str] = []

    async def evaluate(
        self,
        scoring_input: BlindScoringInput,
        *,
        consent_cloud_text: bool,
        examiner_role: str = "examiner_a",
        repair_feedback: str | None = None,
    ) -> RawExaminerEvaluation:
        del consent_cloud_text, examiner_role, repair_feedback
        self.seen_prompts.append(scoring_input.prompt)
        return RawExaminerEvaluation(
            model_id="mock-text-examiner-v1",
            criteria=[
                RawCriterionScore("FC", Decimal("6.5"), "Clear flow in synthetic transcript."),
                RawCriterionScore("LR", Decimal("6.5"), "Relevant vocabulary in synthetic transcript."),
                RawCriterionScore("GRA", Decimal("6.5"), "Accurate sentence control in synthetic transcript."),
                RawCriterionScore("P", self.guessed_p_band, "Unsupported text-only guess for P."),
            ],
            evidence=[
                RawEvidenceItem(id="ev-t-1", criterion="FC", quote="Metro", start=0, end=5, comment="text"),
            ],
        )


@pytest.mark.integration
async def test_c21_speech_01_pa_without_acoustic_rubric_withholds_p_and_overall(
    tmp_path: Path,
) -> None:
    """C20-SPEECH-01 P1:
    - Run 1 (fake Azure PA accuracy=82, text examiner guesses P=6.5) and
    - Run 2 (fake Azure PA accuracy=12, identical ASR text, text examiner guesses P=8.5)
    MUST both withhold `P=None`, `overall_estimate=None`, `quality="incomplete"` while preserving
    `FC/LR/GRA`, separate `pa_summary` scores (82.0 vs 12.0), and verified `azure_pa_unscripted` evidence.
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_speech01.sqlite3').as_posix()}"
    master_bytes = os.urandom(32)
    master_b64 = base64.b64encode(master_bytes).decode("ascii")
    priv_dir = tmp_path / "media"
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=dsn,
        PRIVATE_STORAGE_DIR=priv_dir,
        BYOK_MASTER_KEY_B64=master_b64,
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
        transcript_text = f"[{SYNTH}] Metro trains run early and serve public libraries."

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

            # Connect verified synthetic F0 BYOK Azure Speech connection
            conn_resp = await client.post(
                "/api/v2/byok/connections",
                headers=_csrf_headers(csrf),
                json={
                    "region": "southeastasia",
                    "resource_slug": "c21-speech01-f0",
                    "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                    "api_key": "synthetic_azure_f0_key_0000000001",
                    "tier": "F0",
                    "enable_paid_prosody": False,
                    "shared_f0_opt_in": False,
                    "f0_portal_verified_ack": False,
                    "consent_cloud_audio": True,
                },
            )
            assert conn_resp.status_code == 201, conn_resp.text
            conn_id = conn_resp.json()["connection_id"]
            ver_resp = await client.post(
                f"/api/v2/byok/connections/{conn_id}/verify",
                headers=_csrf_headers(csrf),
                json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
            )
            assert ver_resp.status_code == 200, ver_resp.text
            assert ver_resp.json()["f0_tier_verified"] is True

            # Upload 2400ms Part 1 WAV
            audio_up = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("part1.wav", wav_2400, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert audio_up.status_code == 201, audio_up.text
            audio_id = audio_up.json()["audio_artifact_id"]

            vault = ByokVaultService(master_key_bytes=master_bytes)

            def _mock_asr(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "text": transcript_text,
                        "language": "en",
                        "duration": 2.4,
                        "segments": [{"id": 0, "start": 0.12, "end": 1.20, "text": transcript_text}],
                        "words": [{"word": "Metro", "start": 0.12, "end": 0.30}],
                    },
                )

            for run_idx, (pa_score, guessed_p) in enumerate([(82.0, Decimal("6.5")), (12.0, Decimal("8.5"))]):
                examiner = _ConfigurableSpeakingTextExaminer(guessed_p_band=guessed_p)

                def _make_pa_handler(score: float):
                    def _handler(_req: httpx.Request) -> httpx.Response:
                        return httpx.Response(
                            200,
                            json={
                                "RecognitionStatus": "Success",
                                "Duration": 24_000_000,
                                "DisplayText": "Metro trains run early.",
                                "NBest": [
                                    {
                                        "AccuracyScore": score,
                                        "FluencyScore": score,
                                        "PronScore": score,
                                        "Words": [
                                            {
                                                "Word": "Metro",
                                                "Offset": 1_200_000,
                                                "Duration": 1_600_000,
                                                "PronunciationAssessment": {
                                                    "AccuracyScore": score,
                                                    "ErrorType": "None" if score >= 50 else "Mispronunciation",
                                                },
                                            }
                                        ],
                                    }
                                ],
                            },
                        )

                    return _handler

                mock_asr = GroqWhisperAsrAdapter(
                    api_key_getter=lambda: "gsk_synthetic_stt_key",
                    model="whisper-large-v3-turbo",
                    enforce_free_only=True,
                    free_tier_verified=True,
                    min_billed_seconds=10,
                    transport=httpx.MockTransport(_mock_asr),
                )
                mock_pa = AzurePronunciationAdapter(
                    vault=vault,
                    session_factory=app.state.session_factory,
                    require_verified_f0_tier=True,
                    transport=httpx.MockTransport(_make_pa_handler(pa_score)),
                )
                worker = AssessmentWorker(
                    session_factory=app.state.session_factory,
                    examiner_resolver=lambda *_a, _ex=examiner, **_kw: _ex,
                    private_storage_dir=priv_dir,
                    asr_adapter_resolver=lambda _c, _asr=mock_asr: _asr,
                    pa_adapter_resolver=lambda _c, _pa=mock_pa: _pa,
                    min_billed_stt_seconds=10,
                )

                sub = await client.post(
                    "/api/v2/speaking/submissions",
                    headers=_csrf_headers(csrf),
                    json={
                        "task": "part1",
                        "mode": "daily",
                        "parts": [
                            {
                                "part": "part1",
                                "prompt": f"[{SYNTH}] How do you commute?",
                                "audio_artifact_id": audio_id,
                            }
                        ],
                        "byok_connection_id": conn_id,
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

                res = (await client.get(f"/api/v2/assessments/{ass.json()['assessment_id']}")).json()
                crit = {c["code"]: c["band"] for c in res["criteria"]}
                assert res["quality"] == "incomplete", f"run={run_idx} res={res}"
                assert res["overall_estimate"] is None, f"run={run_idx} res={res}"
                assert crit["P"] is None, f"run={run_idx} crit={crit}"
                assert crit["FC"] == 6.5 and crit["LR"] == 6.5 and crit["GRA"] == 6.5

                # Separate PA provenance & acoustic evidence MUST be preserved intact
                pa_sum = res["speaking_transcript"]["pa_summary"]
                assert pa_sum["executed"] is True
                assert pa_sum["accuracy_score_0_100"] == pa_score
                assert any(
                    ev["criterion"] == "P"
                    and ev["evidence_source"] == "azure_pa_unscripted"
                    and ev["start_ms"] == 120
                    and ev["end_ms"] == 280
                    for ev in res["evidence"]
                )
                lim_codes = {lim["code"] for lim in res["limitations"]}
                assert "pronunciation_acoustic_rubric_unavailable" in lim_codes
                assert examiner.seen_prompts
                assert "[acoustic_pa_executed=true]" not in examiner.seen_prompts[0]
    finally:
        await app.state.engine.dispose()


@pytest.mark.integration
async def test_c21_speech_02_missing_and_out_of_bounds_asr_timecodes_never_fabricated_or_clamped(
    tmp_path: Path,
) -> None:
    """C20-SPEECH-02 P1:
    1. Provider returns text + duration=1.5s on a 2400ms WAV WITHOUT segments/words ->
       transcript stays untimed (`segments=[]`, `words=[]`, `raw_text` preserved) with ZERO
       fabricated `0..1500ms` or `0..2400ms` timed `asr_transcript` evidence items.
    2. Provider returns out-of-decoded-range / negative / inverted timestamps alongside a valid
       in-bounds segment -> invalid spans are never clamped into verified ASR evidence; valid
       provider interval `[120, 1200]` survives intact as positive control.
    """
    dsn = f"sqlite+aiosqlite:///{(tmp_path / 'c21_speech02.sqlite3').as_posix()}"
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
        transcript_text = f"[{SYNTH}] Metro trains run early and serve public libraries."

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

            audio_up = await client.post(
                "/api/v2/speaking/audio-artifacts",
                headers=_csrf_headers(csrf),
                files={"file": ("part1.wav", wav_2400, "audio/wav")},
                data={"metadata_json": json.dumps({"part": "part1", "source_recording": "synthetic_fixture"})},
            )
            assert audio_up.status_code == 201, audio_up.text
            audio_id = audio_up.json()["audio_artifact_id"]

            # Case 1: Provider omits segments & words (returns text + duration=1.5 on 2400ms WAV)
            def _mock_asr_no_timecodes(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={"text": transcript_text, "language": "en", "duration": 1.5},
                )

            examiner = _ConfigurableSpeakingTextExaminer(guessed_p_band=Decimal("6.5"))
            mock_asr_untimed = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_synthetic_stt_key",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_asr_no_timecodes),
            )
            worker_untimed = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: examiner,
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr_untimed,
                min_billed_stt_seconds=10,
            )

            sub_u = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Commute?", "audio_artifact_id": audio_id}],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                },
            )
            assert sub_u.status_code == 201, sub_u.text
            ass_u = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_u.json()["submission_id"]},
            )
            assert ass_u.status_code == 202, ass_u.text
            step_u = await worker_untimed.process_one(target_job_id=ass_u.json()["job_id"])
            assert step_u.processed is True and step_u.final_state == "succeeded", step_u

            res_u = (await client.get(f"/api/v2/assessments/{ass_u.json()['assessment_id']}")).json()
            assert res_u["speaking_transcript"]["raw_text"] == transcript_text
            assert res_u["speaking_transcript"]["segments"] == [], res_u["speaking_transcript"]["segments"]
            assert res_u["speaking_transcript"]["words"] == []
            assert res_u["speaking_transcript"]["decoded_duration_ms"] == 2400
            assert res_u["evidence"] == [], f"Expected zero fabricated ASR timed evidence, got {res_u['evidence']}"
            crit_u = {c["code"]: c["band"] for c in res_u["criteria"]}
            assert crit_u["FC"] == 6.5 and crit_u["LR"] == 6.5 and crit_u["GRA"] == 6.5
            assert crit_u["P"] is None and res_u["overall_estimate"] is None

            # Case 2: Positive control — valid in-bounds provider intervals survive intact while out-of-range are dropped
            def _mock_asr_mixed_intervals(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "text": transcript_text,
                        "language": "en",
                        "duration": 2.4,
                        "segments": [
                            {"id": 0, "start": -0.5, "end": 0.5, "text": "negative start"},
                            {"id": 1, "start": 1.8, "end": 1.2, "text": "inverted"},
                            {"id": 2, "start": 0.5, "end": 3.5, "text": "exceeds decoded 2400ms"},
                            {"id": 3, "start": 0.12, "end": 1.20, "text": transcript_text},
                        ],
                        "words": [
                            {"word": "OutOfRange", "start": 2.5, "end": 3.1},
                            {"word": "Metro", "start": 0.12, "end": 0.30},
                        ],
                    },
                )

            mock_asr_mixed = GroqWhisperAsrAdapter(
                api_key_getter=lambda: "gsk_synthetic_stt_key",
                model="whisper-large-v3-turbo",
                enforce_free_only=True,
                free_tier_verified=True,
                min_billed_seconds=10,
                transport=httpx.MockTransport(_mock_asr_mixed_intervals),
            )
            worker_mixed = AssessmentWorker(
                session_factory=app.state.session_factory,
                examiner_resolver=lambda *_a, **_kw: examiner,
                private_storage_dir=priv_dir,
                asr_adapter_resolver=lambda _c: mock_asr_mixed,
                min_billed_stt_seconds=10,
            )
            sub_m = await client.post(
                "/api/v2/speaking/submissions",
                headers=_csrf_headers(csrf),
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": f"[{SYNTH}] Commute?", "audio_artifact_id": audio_id}],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                },
            )
            assert sub_m.status_code == 201, sub_m.text
            ass_m = await client.post(
                "/api/v2/assessments",
                headers=_csrf_headers(csrf),
                json={"submission_id": sub_m.json()["submission_id"]},
            )
            assert ass_m.status_code == 202, ass_m.text
            step_m = await worker_mixed.process_one(target_job_id=ass_m.json()["job_id"])
            assert step_m.processed is True and step_m.final_state == "succeeded", step_m

            res_m = (await client.get(f"/api/v2/assessments/{ass_m.json()['assessment_id']}")).json()
            segs = res_m["speaking_transcript"]["segments"]
            assert len(segs) == 1, segs
            assert segs[0]["start_ms"] == 120 and segs[0]["end_ms"] == 1200
            words = res_m["speaking_transcript"]["words"]
            assert len(words) == 1 and words[0]["word"] == "Metro"
            assert words[0]["start_ms"] == 120 and words[0]["end_ms"] == 300
            asr_ev = [ev for ev in res_m["evidence"] if ev["evidence_source"] == "asr_transcript"]
            assert len(asr_ev) == 3
            assert all(ev["start_ms"] == 120 and ev["end_ms"] == 1200 for ev in asr_ev)
    finally:
        await app.state.engine.dispose()


@pytest.mark.unit
def test_c21_speech_02_parser_and_verifier_reject_invalid_clamped_and_wrong_asset_part_spans() -> None:
    """Unit check: `_parse_whisper_verbose_json` never fabricates missing segments or clamps
    out-of-decoded-range timestamps; `verify_v2_speaking_evidence_batch` rejects wrong asset/part
    and out-of-range spans.
    """
    # 1. Missing segments/words -> empty tuples, raw_text preserved
    resp_missing = httpx.Response(
        200,
        json={"text": "Untimed speech text.", "language": "en", "duration": 1.5},
    )
    tr_missing = _parse_whisper_verbose_json(
        resp_missing,
        model_id="groq:whisper-large-v3-turbo",
        part="part1",
        fallback_duration_ms=2400,
        estimated_audio_seconds=3,
    )
    assert tr_missing.raw_text == "Untimed speech text."
    assert tr_missing.segments == ()
    assert tr_missing.words == ()

    # 2. Out-of-decoded-range (even if provider claims larger duration!) & zero-length never clamped
    resp_oob = httpx.Response(
        200,
        json={
            "text": "Spoken text.",
            "language": "en",
            "duration": 5.0,
            "segments": [
                {"start": 0.0, "end": 3.0, "text": "exceeds decoded 2400ms"},
                {"start": 1.0, "end": 1.0, "text": "zero length"},
                {"start": 0.25, "end": 1.75, "text": "valid interval"},
            ],
            "words": [
                {"word": "TooLate", "start": 2.4, "end": 2.5},
                {"word": "Good", "start": 0.25, "end": 0.60},
            ],
        },
    )
    tr_oob = _parse_whisper_verbose_json(
        resp_oob,
        model_id="groq:whisper-large-v3-turbo",
        part="part1",
        fallback_duration_ms=2400,
        estimated_audio_seconds=3,
    )
    assert len(tr_oob.segments) == 1
    assert tr_oob.segments[0].start_ms == 250 and tr_oob.segments[0].end_ms == 1750
    assert len(tr_oob.words) == 1
    assert tr_oob.words[0].word == "Good" and tr_oob.words[0].start_ms == 250 and tr_oob.words[0].end_ms == 600

    # 3. Verifier strictly rejects wrong asset_id, wrong part, negative, inverted, and > decoded_ms
    art_id = str(uuid.uuid4())
    wrong_art = str(uuid.uuid4())
    dur_map = {(art_id, "part1"): 2400}
    bad_candidates = [
        CandidateAudioEvidence("e-neg", "FC", -10, 500, part="part1", audio_artifact_id=art_id, evidence_source="asr_transcript", source_model_version="v1"),
        CandidateAudioEvidence("e-inv", "FC", 900, 500, part="part1", audio_artifact_id=art_id, evidence_source="asr_transcript", source_model_version="v1"),
        CandidateAudioEvidence("e-oob", "FC", 100, 2401, part="part1", audio_artifact_id=art_id, evidence_source="asr_transcript", source_model_version="v1"),
        CandidateAudioEvidence("e-art", "FC", 100, 500, part="part1", audio_artifact_id=wrong_art, evidence_source="asr_transcript", source_model_version="v1"),
        CandidateAudioEvidence("e-part", "FC", 100, 500, part="part2", audio_artifact_id=art_id, evidence_source="asr_transcript", source_model_version="v1"),
    ]
    ver_bad = verify_v2_speaking_evidence_batch(bad_candidates, part_artifact_durations_ms=dur_map)
    assert ver_bad.ok is False
    assert ver_bad.verified == []
    assert len(ver_bad.issues) == 5
