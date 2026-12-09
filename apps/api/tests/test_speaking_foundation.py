"""TDD test suite for Campaign 12 Phase C2 (`BE-12-022`):
Internal Speaking foundation (audio guards, Groq Whisper ASR + Fake, Azure PA + BYOK + Fake,
Local CPU ASR unavailable stub, AudioEvidence verifier, and Part 1/2/3 hard honesty invariants).

All data is synthetic (`synthetic_input; not an accuracy measurement`), synthesized in-memory
with zero human audio files, zero model weight downloads, zero public sw-api-v1 schema edits,
and an active socket guard proving 0 live network connections.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.main import create_app

from services.byok.vault import ByokOwnershipError, ByokVaultService
from services.providers.base import (
    ProviderPolicyError,
    ProviderRateLimitError,
)
from services.providers.speech_adapters import (
    AzurePronunciationAdapter,
    AzureSpeechShortPaAdapter,
    DeterministicLocalAsrStub,
    FakeAzurePronunciationAdapter,
    FakeWhisperAsrAdapter,
    GroqWhisperAsrAdapter,
    PronunciationAssessmentPayload,
    TranscriptResult,
    TranscriptSegmentSpan,
    UnavailableLocalCpuAsrAdapter,
    WordPronunciationScore,
)
from services.quota.manager import QuotaManager
from services.scoring.invariants import MANDATORY_SINGLE_TASK_LIMITATION
from services.scoring.speaking_guards import (
    LinearAzureMappingForbiddenError,
    SpeakingPartInput,
    evaluate_speaking_foundation,
    reject_linear_azure_score_mapping,
)
from services.storage.guards import StorageGuardError
from services.verifier.audio_verifier import (
    CandidateAudioEvidence,
    verify_audio_evidence_batch,
)

SYNTHETIC_DISCLAIMER = "synthetic_input; not an accuracy measurement"


def _synth_pcm16_wav(*, sample_rate: int = 16000, channels: int = 1, duration_ms: int = 2000) -> bytes:
    """Synthesize silent PCM16 WAV bytes in memory (0 human audio files)."""
    num_frames = int(sample_rate * (duration_ms / 1000.0))
    bits_per_sample = 16
    block_align = channels * (bits_per_sample // 8)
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
            bits_per_sample,
            b"data",
            len(pcm),
        )
        + pcm
    )


@pytest_asyncio.fixture(autouse=True)
async def _ban_live_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install active socket guard inside the running event loop (after Windows ProactorEventLoop self-pipe setup)."""

    def _deny_socket(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Live network socket connections are forbidden in Speaking foundation tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny_socket)
    monkeypatch.setattr(socket, "create_connection", _deny_socket)
    monkeypatch.setattr(socket, "getaddrinfo", _deny_socket)


@pytest.mark.contract
async def test_be12_022_capabilities_keeps_speaking_and_azure_speech_unavailable_under_sw_api_v1(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'caps_speaking.db').as_posix()}"
    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(cfg)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://fixture.invalid",
        ) as client:
            resp = await client.get("/api/v1/capabilities")
            assert resp.status_code == 200
            body = resp.json()
            speaking_feat = next(f for f in body["features"] if f["id"] == "speaking.assessment")
            azure_prov = next(p for p in body["providers"] if p["provider_id"] == "azure-speech")
            assert speaking_feat["status"] == "unavailable"
            assert azure_prov["status"] == "unavailable"
            assert azure_prov["supports_byok"] is False
    finally:
        await app.state.engine.dispose()


@pytest.mark.unit
async def test_be12_022_groq_whisper_asr_adapter_consent_free_tier_25mb_verbose_json_retry_after_and_stt_meter(
    tmp_path: Path,
) -> None:
    from app.db.session import build_async_engine, build_session_factory

    wav_2s = _synth_pcm16_wav(duration_ms=2000)

    # 1. URL SSRF allowlist & model allowlist & free-tier verification gates
    for bad_url in (
        "http://api.groq.com/openai/v1/audio/transcriptions",
        "https://127.0.0.1/openai/v1/audio/transcriptions",
        "https://evil.attacker.invalid/openai/v1/audio/transcriptions",
    ):
        with pytest.raises(ProviderPolicyError) as exc_url:
            GroqWhisperAsrAdapter(api_key_getter=lambda: "gsk_mock", base_url=bad_url)
        assert exc_url.value.reason_code == "provider_url_not_allowlisted"

    with pytest.raises(ProviderPolicyError):
        GroqWhisperAsrAdapter(api_key_getter=lambda: "gsk_mock", model="whisper-paid-nonexistent")

    # C13-BE-05: Default kwargs MUST enforce free_tier_verified=False fail-closed
    with pytest.raises(ProviderPolicyError) as exc_default_unv:
        GroqWhisperAsrAdapter(api_key_getter=lambda: "gsk_mock")
    assert exc_default_unv.value.reason_code == "unverified_free_tier"

    with pytest.raises(ProviderPolicyError) as exc_unv:
        GroqWhisperAsrAdapter(
            api_key_getter=lambda: "gsk_mock",
            enforce_free_only=True,
            free_tier_verified=False,
        )
    assert exc_unv.value.reason_code == "unverified_free_tier"

    # 2. Fail-closed cloud audio consent BEFORE reading key or touching transport
    key_calls = 0

    def _get_key() -> str:
        nonlocal key_calls
        key_calls += 1
        return "gsk_super_secret_whisper_key_123456"

    seen_requests: list[httpx.Request] = []

    def _groq_asr_handler(req: httpx.Request) -> httpx.Response:
        seen_requests.append(req)
        raw_body = req.content.decode("latin-1")
        assert 'name="model"' in raw_body and "whisper-large-v3-turbo" in raw_body
        assert 'name="response_format"' in raw_body and "verbose_json" in raw_body
        assert "segment" in raw_body and "word" in raw_body
        return httpx.Response(
            200,
            json={
                "task": "transcribe",
                "language": "en",
                "duration": 2.4,
                "text": f"[{SYNTHETIC_DISCLAIMER}] Um I commute by electric train uh every weekday.",
                "segments": [
                    {
                        "id": 0,
                        "start": 0.15,
                        "end": 1.95,
                        "text": f"[{SYNTHETIC_DISCLAIMER}] Um I commute by electric train uh every weekday.",
                    }
                ],
                "words": [
                    {"word": "Um", "start": 0.15, "end": 0.35},
                    {"word": "I", "start": 0.36, "end": 0.45},
                    {"word": "commute", "start": 0.46, "end": 0.95},
                ],
            },
        )

    adapter = GroqWhisperAsrAdapter(
        api_key_getter=_get_key,
        model="whisper-large-v3-turbo",
        enforce_free_only=True,
        free_tier_verified=True,
        transport=httpx.MockTransport(_groq_asr_handler),
    )

    with pytest.raises(ProviderPolicyError) as exc_no_consent:
        await adapter.transcribe(
            wav_2s,
            content_type="audio/wav",
            consent_cloud_audio=False,
            part="part1",
        )
    assert exc_no_consent.value.reason_code == "audio_consent_required"
    assert key_calls == 0
    assert len(seen_requests) == 0

    # Reject corrupt audio before outbound call
    with pytest.raises(StorageGuardError):
        await adapter.transcribe(
            b"RIFF\x00\x00\x00\x00WAVE",
            content_type="audio/wav",
            consent_cloud_audio=True,
        )
    assert len(seen_requests) == 0

    # 3. Metered execution on speech_stt_audio distinguishing local estimate (2s) vs provider actual (3s ceil of 2.4s)
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'stt_meter.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        uid = accounts[0]["user_id"]
        qm = QuotaManager(sf)

        res: TranscriptResult = await adapter.transcribe(
            wav_2s,
            content_type="audio/wav",
            consent_cloud_audio=True,
            part="part1",
            quota_manager=qm,
            user_id=uid,
            usage_event_key="stt-job-1-part1",
            period_bucket="2026-12-08",
        )
        assert res.model_id == "groq:whisper-large-v3-turbo"
        assert res.duration_ms == 2400
        assert res.decoded_duration_ms == 2000
        assert res.estimated_audio_seconds == 2
        assert res.provider_reported_audio_seconds == 3
        assert res.billed_audio_seconds == 10
        assert len(res.segments) == 1
        assert res.segments[0].start_ms == 150
        assert res.segments[0].end_ms == 1950
        assert "Um" in res.segments[0].text
        assert len(res.words) == 3

        stt_ledger = await qm.ensure_ledger(
            stable_resource_key="provider:groq",
            modality_meter="speech_stt_audio",
            period_bucket="2026-12-08",
            user_id=uid,
            budget_limit=7200,
        )
        snap = await qm.get_ledger_snapshot(stt_ledger)
        assert snap["app_observed_usage"] == 10
        assert snap["provider_reported_usage"] == 3
        assert snap["reserved_usage"] == 0
    finally:
        await engine.dispose()

    # 4. 429 Retry-After & 401 zero-key-leakage + FakeWhisperAsrAdapter
    asr_429 = GroqWhisperAsrAdapter(
        api_key_getter=_get_key,
        free_tier_verified=True,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(429, headers={"Retry-After": "19"}, json={"error": "ash_limit"})
        ),
    )
    with pytest.raises(ProviderRateLimitError) as exc_429:
        await asr_429.transcribe(wav_2s, content_type="audio/wav", consent_cloud_audio=True)
    assert exc_429.value.retry_after_seconds == 19

    asr_401 = GroqWhisperAsrAdapter(
        api_key_getter=_get_key,
        free_tier_verified=True,
        transport=httpx.MockTransport(lambda _r: httpx.Response(401, text="invalid key")),
    )
    with pytest.raises(ProviderPolicyError) as exc_401:
        await asr_401.transcribe(wav_2s, content_type="audio/wav", consent_cloud_audio=True)
    assert exc_401.value.reason_code == "provider_auth_rejected"
    assert "gsk_super_secret_whisper_key_123456" not in str(exc_401.value)

    fake_asr = FakeWhisperAsrAdapter()
    fake_res = await fake_asr.transcribe(wav_2s, content_type="audio/wav", consent_cloud_audio=False, part="part2")
    assert fake_res.segments[0].part == "part2"
    assert SYNTHETIC_DISCLAIMER in fake_res.raw_text


@pytest.mark.security
async def test_be12_022_azure_pronunciation_adapter_byok_owner_isolation_ssrf_30s_pa_header_no_key_leak_and_pa_meter(
    tmp_path: Path,
) -> None:
    from app.db.session import build_async_engine, build_session_factory

    assert AzureSpeechShortPaAdapter is AzurePronunciationAdapter

    master_bytes = os.urandom(32)
    vault = ByokVaultService(master_key_bytes=master_bytes)
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'azure_pa_byok.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)

    secret_user_b = "az_byok_secret_owner_b_9988776655443322"
    wav_3s = _synth_pcm16_wav(sample_rate=16000, channels=1, duration_ms=3000)
    wav_31s = _synth_pcm16_wav(sample_rate=16000, channels=1, duration_ms=31_000)
    wav_stereo = _synth_pcm16_wav(sample_rate=16000, channels=2, duration_ms=2000)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        user_a = accounts["learner1@example.invalid"]
        user_b = accounts["learner2@example.invalid"]

        async with sf() as db:
            async with db.begin():
                view_b = await vault.store_azure_connection(
                    db,
                    user_id=user_b["user_id"],
                    region="southeastasia",
                    resource_slug="userb-f0-pa",
                    endpoint_url="https://southeastasia.stt.speech.microsoft.com",
                    plaintext_api_key=secret_user_b,
                    tier="F0",
                    enable_paid_prosody=False,
                    shared_f0_opt_in=False,
                )

        seen_pa_reqs: list[httpx.Request] = []

        def _azure_pa_ok_handler(req: httpx.Request) -> httpx.Response:
            seen_pa_reqs.append(req)
            assert req.url.scheme == "https"
            assert req.url.host == "southeastasia.stt.speech.microsoft.com"
            assert req.headers["Ocp-Apim-Subscription-Key"] == secret_user_b
            pa_hdr_json = json.loads(base64.b64decode(req.headers["Pronunciation-Assessment"]).decode("utf-8"))
            # Under F0 personal BYOK policy, paid Prosody add-on MUST NOT be enabled!
            assert not pa_hdr_json.get("EnableProsodyAssessment", False)
            return httpx.Response(
                200,
                json={
                    "RecognitionStatus": "Success",
                    "Offset": 1_000_000,  # 100ms in 100ns ticks
                    "Duration": 32_000_000,  # 3200ms in 100ns ticks -> ceil 4s provider_reported_audio_seconds
                    "DisplayText": "Public transit connects commuters.",
                    "NBest": [
                        {
                            "AccuracyScore": 84.0,
                            "FluencyScore": 81.0,
                            "CompletenessScore": 95.0,
                            "PronScore": 83.2,
                            "Words": [
                                {
                                    "Word": "Public",
                                    "Offset": 1_000_000,
                                    "Duration": 4_500_000,
                                    "PronunciationAssessment": {
                                        "AccuracyScore": 86.0,
                                        "ErrorType": "None",
                                    },
                                },
                                {
                                    "Word": "transit",
                                    "Offset": 6_000_000,
                                    "Duration": 5_000_000,
                                    "PronunciationAssessment": {
                                        "AccuracyScore": 82.0,
                                        "ErrorType": "None",
                                    },
                                },
                            ],
                        }
                    ],
                },
            )

        pa_adapter = AzurePronunciationAdapter(
            vault=vault,
            session_factory=sf,
            quota_manager=QuotaManager(sf),
            transport=httpx.MockTransport(_azure_pa_ok_handler),
        )

        # 1. Fail-closed without cloud audio consent
        with pytest.raises(ProviderPolicyError) as exc_consent:
            await pa_adapter.assess_short_audio(
                wav_3s,
                content_type="audio/wav",
                consent_cloud_audio=False,
                connection_id=view_b.connection_id,
                job_owner_user_id=user_b["user_id"],
            )
        assert exc_consent.value.reason_code == "audio_consent_required"
        assert len(seen_pa_reqs) == 0

        # 2. Cross-user key borrowing strictly blocked (User A cannot execute using User B's connection_id)
        with pytest.raises(ByokOwnershipError, match="borrowing"):
            await pa_adapter.assess_short_audio(
                wav_3s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view_b.connection_id,
                job_owner_user_id=user_a["user_id"],
            )
        assert len(seen_pa_reqs) == 0

        # 3. Reject > 30s WAV and non-16kHz-mono WAV before outbound dispatch
        with pytest.raises(StorageGuardError) as exc_31s:
            await pa_adapter.assess_short_audio(
                wav_31s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view_b.connection_id,
                job_owner_user_id=user_b["user_id"],
            )
        assert exc_31s.value.code == "audio_duration_exceeded"

        with pytest.raises(StorageGuardError) as exc_stereo:
            await pa_adapter.assess_short_audio(
                wav_stereo,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view_b.connection_id,
                job_owner_user_id=user_b["user_id"],
            )
        assert exc_stereo.value.code == "invalid_pcm_format"
        assert len(seen_pa_reqs) == 0

        # 4. Valid owner execution settles speech_pa_audio separately from speech_stt_audio
        pa_payload: PronunciationAssessmentPayload = await pa_adapter.assess_short_audio(
            wav_3s,
            content_type="audio/wav",
            consent_cloud_audio=True,
            connection_id=view_b.connection_id,
            job_owner_user_id=user_b["user_id"],
            usage_event_key="pa-job-1-chunk-1",
            period_bucket="2026-12",
        )
        assert pa_payload.accuracy_score == 84.0
        assert pa_payload.fluency_score == 81.0
        assert pa_payload.completeness_score == 95.0
        assert pa_payload.prosody_score is None
        assert pa_payload.duration_ms == 3200
        assert pa_payload.estimated_audio_seconds == 3
        assert pa_payload.provider_reported_audio_seconds == 4
        assert pa_payload.words[0] == WordPronunciationScore(
            word="Public",
            accuracy_score=86.0,
            error_type="None",
            start_ms=100,
            end_ms=550,
        )
        assert pa_payload.words[1].start_ms == 600 and pa_payload.words[1].end_ms == 1100
        assert secret_user_b not in repr(pa_payload)

        qm = QuotaManager(sf)
        pa_ledger = await qm.ensure_ledger(
            stable_resource_key=view_b.stable_resource_key,
            modality_meter="speech_pa_audio",
            period_bucket="2026-12",
            user_id=user_b["user_id"],
            budget_limit=18000,
        )
        stt_ledger = await qm.ensure_ledger(
            stable_resource_key=view_b.stable_resource_key,
            modality_meter="speech_stt_audio",
            period_bucket="2026-12",
            user_id=user_b["user_id"],
            budget_limit=18000,
        )
        pa_snap = await qm.get_ledger_snapshot(pa_ledger)
        stt_snap = await qm.get_ledger_snapshot(stt_ledger)
        assert pa_snap["app_observed_usage"] == 3
        assert pa_snap["provider_reported_usage"] == 4
        assert stt_snap["app_observed_usage"] == 0  # Separate meter!

        # 5. Zero secret key leakage on HTTP 401 / 500
        pa_err_adapter = AzurePronunciationAdapter(
            vault=vault,
            session_factory=sf,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(401, text=f"Auth failed for key {secret_user_b}")
            ),
        )
        with pytest.raises(ProviderPolicyError) as exc_pa_401:
            await pa_err_adapter.assess_short_audio(
                wav_3s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view_b.connection_id,
                job_owner_user_id=user_b["user_id"],
            )
        assert secret_user_b not in str(exc_pa_401.value)
        assert secret_user_b not in repr(exc_pa_401.value)
    finally:
        await engine.dispose()

    fake_pa = FakeAzurePronunciationAdapter()
    fake_pa_res = await fake_pa.assess_short_audio(wav_3s, content_type="audio/wav")
    assert fake_pa_res.duration_ms == 3000
    assert len(fake_pa_res.words) >= 1


@pytest.mark.unit
async def test_be12_022_local_cpu_asr_port_unavailable_without_downloads_and_audio_evidence_verifier() -> None:
    wav_2s = _synth_pcm16_wav(duration_ms=2000)

    # 1. Optional LocalCpuAsrPort returns/raises unavailable cleanly with 0 downloads & requires_cloud_consent=False
    local_unavailable = UnavailableLocalCpuAsrAdapter()
    assert local_unavailable.requires_cloud_consent is False
    assert local_unavailable.is_available() is False
    with pytest.raises(ProviderPolicyError) as exc_local:
        await local_unavailable.transcribe(wav_2s, content_type="audio/wav", consent_cloud_audio=False)
    assert exc_local.value.reason_code == "local_asr_runtime_not_installed"

    # 2. AudioEvidence verifier checks 0 <= start_ms < end_ms <= audio_duration_ms, Speaking criteria, unique <=128-char IDs
    ver_ok = verify_audio_evidence_batch(
        [
            CandidateAudioEvidence(id="aud-fc-1", criterion="FC", start_ms=0, end_ms=1500, comment="Pacing check."),
            CandidateAudioEvidence(id="aud-p-1", criterion="P", start_ms=1500, end_ms=4000, comment="Stress pattern."),
        ],
        audio_duration_ms=4000,
    )
    assert ver_ok.ok is True
    assert len(ver_ok.verified) == 2

    ver_bad = verify_audio_evidence_batch(
        [
            CandidateAudioEvidence(id="", criterion="FC", start_ms=0, end_ms=500),
            CandidateAudioEvidence(id="x" * 129, criterion="LR", start_ms=0, end_ms=500),
            CandidateAudioEvidence(id="dup-1", criterion="FC", start_ms=0, end_ms=500),
            CandidateAudioEvidence(id="dup-1", criterion="LR", start_ms=500, end_ms=900),
            CandidateAudioEvidence(id="bad-crit", criterion="TR", start_ms=0, end_ms=500),
            CandidateAudioEvidence(id="neg-start", criterion="GRA", start_ms=-1, end_ms=500),
            CandidateAudioEvidence(id="zero-len", criterion="GRA", start_ms=500, end_ms=500),
            CandidateAudioEvidence(id="over-dur", criterion="P", start_ms=500, end_ms=4001),
            CandidateAudioEvidence(id="bool-ms", criterion="P", start_ms=False, end_ms=True),  # type: ignore[arg-type]
        ],
        audio_duration_ms=4000,
    )
    assert ver_bad.ok is False
    # Only the first 'dup-1' succeeded; all 8 invalid items produced structured verification issues
    assert len(ver_bad.verified) == 1
    assert len(ver_bad.issues) == 8


@pytest.mark.unit
async def test_be12_022_speaking_part123_evaluator_hard_honesty_invariant_transcript_only_vs_verified_audio_pa() -> None:
    wav_2s = _synth_pcm16_wav(duration_ms=2000)
    local_stub = DeterministicLocalAsrStub()
    t1 = await local_stub.transcribe(wav_2s, content_type="audio/wav", part="part1")
    t2 = await local_stub.transcribe(wav_2s, content_type="audio/wav", part="part2")
    t3 = await local_stub.transcribe(wav_2s, content_type="audio/wav", part="part3")

    parts = [
        SpeakingPartInput(
            part="part1",
            prompt=f"[{SYNTHETIC_DISCLAIMER}] Do you use public transport often?",
            segments=(
                TranscriptSegmentSpan(
                    id="s1",
                    part="part1",
                    text=t1.raw_text,
                    start_ms=0,
                    end_ms=2000,
                ),
            ),
        ),
        SpeakingPartInput(
            part="part2",
            prompt=f"[{SYNTHETIC_DISCLAIMER}] Describe a memorable train journey (1-2 minute long turn).",
            cue_card_bullets=("where you went", "who you travelled with", "why it was memorable"),
            segments=(
                TranscriptSegmentSpan(
                    id="s2",
                    part="part2",
                    text=t2.raw_text,
                    start_ms=2000,
                    end_ms=4000,
                ),
            ),
        ),
        SpeakingPartInput(
            part="part3",
            prompt=f"[{SYNTHETIC_DISCLAIMER}] How should governments fund inter-city rail networks?",
            segments=(
                TranscriptSegmentSpan(
                    id="s3",
                    part="part3",
                    text=t3.raw_text,
                    start_ms=4000,
                    end_ms=6000,
                ),
            ),
        ),
    ]

    valid_audio_evidence = [
        CandidateAudioEvidence(id="ev-fc", criterion="FC", start_ms=100, end_ms=1800, part="part1"),
        CandidateAudioEvidence(id="ev-lr", criterion="LR", start_ms=2100, end_ms=3800, part="part2"),
        CandidateAudioEvidence(id="ev-gra", criterion="GRA", start_ms=4100, end_ms=5500, part="part3"),
        CandidateAudioEvidence(id="ev-p", criterion="P", start_ms=500, end_ms=2500, part="part1"),
    ]

    # 1. HARD HONESTY INVARIANT: Transcript-only / missing PA -> P MUST be None (never 0, never guessed!),
    #    overall_estimate MUST be None, quality MUST be "incomplete", and limitations MUST include
    #    pronunciation_requires_audio_assessment + MANDATORY_SINGLE_TASK_LIMITATION!
    res_no_pa = evaluate_speaking_foundation(
        mode="daily",
        parts=parts,
        has_raw_audio=True,
        audio_duration_ms=6000,
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.0"), "P": Decimal("7.0")},
        candidate_audio_evidence=valid_audio_evidence,
        pronunciation_assessment=None,  # PA absent / unconsented / transcript-only!
    )
    assert res_no_pa.quality == "incomplete"
    assert res_no_pa.criteria_bands["FC"] == Decimal("6.5")
    assert res_no_pa.criteria_bands["LR"] == Decimal("6.5")
    assert res_no_pa.criteria_bands["GRA"] == Decimal("6.0")
    assert res_no_pa.criteria_bands["P"] is None  # Strictly None, NEVER 7.0 and NEVER 0!
    assert res_no_pa.overall_estimate is None
    lim_codes = {lim.code for lim in res_no_pa.limitations}
    assert "pronunciation_requires_audio_assessment" in lim_codes
    assert MANDATORY_SINGLE_TASK_LIMITATION.code in lim_codes

    # 2. Valid audio + verified AudioEvidence + valid acoustic PronunciationAssessmentPayload -> scores P & overall_estimate
    fake_pa = await FakeAzurePronunciationAdapter().assess_short_audio(wav_2s, content_type="audio/wav")
    res_with_pa = evaluate_speaking_foundation(
        mode="daily",
        parts=parts,
        has_raw_audio=True,
        audio_duration_ms=6000,
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.0"), "P": Decimal("6.5")},
        candidate_audio_evidence=valid_audio_evidence,
        pronunciation_assessment=fake_pa,
    )
    assert res_with_pa.quality == "provisional"
    assert res_with_pa.criteria_bands["P"] == Decimal("6.5")
    # Mean of (6.5 + 6.5 + 6.0 + 6.5) / 4 = 6.375 -> rounds to 6.5
    assert res_with_pa.overall_estimate == Decimal("6.5")
    assert res_with_pa.is_four_skill_ielts_overall is False
    assert any(lim.code == MANDATORY_SINGLE_TASK_LIMITATION.code for lim in res_with_pa.limitations)
    assert len(res_with_pa.verified_audio_evidence) == 4

    # Linear 0-100 mapping remains forbidden
    with pytest.raises(LinearAzureMappingForbiddenError):
        reject_linear_azure_score_mapping(fake_pa.accuracy_score)


@pytest.mark.unit
def test_chal_12_c2_01_empty_or_invalid_pa_fails_closed_p_null_and_incomplete() -> None:
    """CHAL-12-C2-01: `_parse_azure_pa_response` must reject empty `Words` / blank `recognized_text`,
    and `evaluate_speaking_foundation` + `evaluate_speaking_submission_guards` must reject `bool`
    durations, empty words/text, and NaN/non-finite/out-of-range acoustic scores, failing closed
    to `P=None`, `overall_estimate=None`, `quality='incomplete'`.
    """
    from services.providers.speech_adapters import _parse_azure_pa_response
    from services.scoring.speaking_guards import evaluate_speaking_submission_guards

    # 1. _parse_azure_pa_response rejects empty Words=[] and blank DisplayText=""
    for bad_pa_json in (
        {
            "RecognitionStatus": "Success",
            "Duration": 20_000_000,
            "DisplayText": "",
            "NBest": [
                {
                    "AccuracyScore": 0.0,
                    "FluencyScore": 0.0,
                    "CompletenessScore": 0.0,
                    "PronScore": 0.0,
                    "Words": [],
                }
            ],
        },
        {
            "RecognitionStatus": "Success",
            "Duration": 20_000_000,
            "DisplayText": "Hello",
            "NBest": [
                {
                    "AccuracyScore": 80.0,
                    "FluencyScore": 80.0,
                    "CompletenessScore": 80.0,
                    "Words": [],
                }
            ],
        },
        {
            "RecognitionStatus": "Success",
            "Duration": 20_000_000,
            "DisplayText": "   ",
            "NBest": [
                {
                    "AccuracyScore": 80.0,
                    "FluencyScore": 80.0,
                    "CompletenessScore": 80.0,
                    "Words": [{"Word": "Hello", "Offset": 0, "Duration": 5_000_000, "AccuracyScore": 80.0}],
                }
            ],
        },
    ):
        with pytest.raises(ValueError):
            _parse_azure_pa_response(
                httpx.Response(200, json=bad_pa_json),
                region="eastus",
                stable_resource_key="azure_speech:eastus:test",
                fallback_duration_ms=2000,
                estimated_audio_seconds=2,
            )

    parts_full = [
        SpeakingPartInput("part1", "P1", (TranscriptSegmentSpan("s1", "part1", "Um hello there.", 0, 1500),)),
        SpeakingPartInput("part2", "P2", (TranscriptSegmentSpan("s2", "part2", "Long turn response.", 1500, 3500),)),
        SpeakingPartInput("part3", "P3", (TranscriptSegmentSpan("s3", "part3", "Abstract discussion.", 3500, 5500),)),
    ]
    ev_full = [
        CandidateAudioEvidence("e1", "FC", 0, 1500, part="part1"),
        CandidateAudioEvidence("e2", "LR", 1500, 3500, part="part2"),
        CandidateAudioEvidence("e3", "GRA", 3500, 5500, part="part3"),
        CandidateAudioEvidence("e4", "P", 200, 1400, part="part1"),
    ]
    valid_word = WordPronunciationScore(
        word="hello",
        accuracy_score=85.0,
        error_type="None",
        start_ms=100,
        end_ms=600,
    )

    def _base_pa(**overrides: Any) -> PronunciationAssessmentPayload:
        fields: dict[str, Any] = {
            "provider_id": "azure-speech",
            "region": "eastus",
            "stable_resource_key": "azure_speech:eastus:test",
            "recognized_text": "hello",
            "duration_ms": 2000,
            "accuracy_score": 85.0,
            "fluency_score": 82.0,
            "completeness_score": 95.0,
            "prosody_score": None,
            "pron_score": 84.0,
            "words": (valid_word,),
            "estimated_audio_seconds": 2,
        }
        fields.update(overrides)
        return PronunciationAssessmentPayload(**fields)

    invalid_pa_payloads = [
        _base_pa(words=()),
        _base_pa(recognized_text="   "),
        _base_pa(duration_ms=True),
        _base_pa(accuracy_score=float("nan")),
        _base_pa(fluency_score=-50.0),
        _base_pa(completeness_score=250.0),
        _base_pa(prosody_score=101.0),
        _base_pa(pron_score=float("inf")),
        _base_pa(accuracy_score=True),
        _base_pa(
            words=(
                WordPronunciationScore(
                    word="hello",
                    accuracy_score=float("nan"),
                    error_type="None",
                    start_ms=100,
                    end_ms=600,
                ),
            )
        ),
        _base_pa(
            words=(
                WordPronunciationScore(
                    word="hello",
                    accuracy_score=85.0,
                    error_type="None",
                    start_ms=600,
                    end_ms=600,
                ),
            )
        ),
    ]

    for bad_pa in invalid_pa_payloads:
        out = evaluate_speaking_foundation(
            mode="daily",
            parts=parts_full,
            has_raw_audio=True,
            audio_duration_ms=6000,
            candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5"), "P": Decimal("7.5")},
            candidate_audio_evidence=ev_full,
            pronunciation_assessment=bad_pa,
        )
        assert out.quality == "incomplete"
        assert out.criteria_bands["P"] is None
        assert out.overall_estimate is None
        assert any(lim.code == "pronunciation_requires_audio_assessment" for lim in out.limitations)

    # Guard function also rejects bool audio_duration_ms and missing/invalid PA
    g_bool_dur = evaluate_speaking_submission_guards(
        mode="daily",
        has_raw_audio=True,
        audio_duration_ms=True,  # type: ignore[arg-type]
        present_parts={"part1", "part2", "part3"},
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 7.0},
    )
    assert g_bool_dur.quality == "incomplete"
    assert g_bool_dur.criteria_bands["P"] is None
    assert g_bool_dur.overall_estimate is None

    g_no_pa = evaluate_speaking_submission_guards(
        mode="daily",
        has_raw_audio=True,
        audio_duration_ms=6000,
        present_parts={"part1", "part2", "part3"},
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 7.0},
        has_acoustic_pa=False,
    )
    assert g_no_pa.quality == "incomplete"
    assert g_no_pa.criteria_bands["P"] is None
    assert g_no_pa.overall_estimate is None


@pytest.mark.unit
def test_chal_12_c2_02_whisper_verbose_json_clamps_frame_padded_segment_and_word_ends_for_audio_verifier() -> None:
    """CHAL-12-C2-02 & C20-SPEECH-02: `_parse_whisper_verbose_json` rejects/drops out-of-decoded-range
    timestamps without clamping while preserving valid in-bounds spans so downstream
    `verify_audio_evidence_batch` accepts only authentic provider intervals (`0 <= start_ms < end_ms <= duration_ms`).
    """
    from services.providers.speech_adapters import _parse_whisper_verbose_json

    whisper_resp = httpx.Response(
        200,
        json={
            "text": "Um hello world.",
            "language": "en",
            "duration": 2.00,
            "segments": [
                {"id": 0, "start": 0.0, "end": 2.04, "text": "out-of-range"},
                {"id": 1, "start": 0.10, "end": 1.95, "text": "Um hello world."},
            ],
            "words": [
                {"word": "hello", "start": 0.20, "end": 2.04},
                {"word": "world", "start": 2.00, "end": 2.04},
                {"word": "valid", "start": 0.20, "end": 0.90},
            ],
        },
    )
    tr = _parse_whisper_verbose_json(
        whisper_resp,
        model_id="groq:whisper-large-v3-turbo",
        part="part1",
        fallback_duration_ms=2000,
        estimated_audio_seconds=2,
    )
    assert tr.duration_ms == 2000
    assert len(tr.segments) == 1
    assert tr.segments[0].start_ms == 100
    assert tr.segments[0].end_ms == 1950
    assert len(tr.words) == 1
    assert tr.words[0].word == "valid"
    for w in tr.words:
        assert 0 <= w.start_ms < w.end_ms <= tr.duration_ms

    candidates = [
        CandidateAudioEvidence("ev-seg", "FC", tr.segments[0].start_ms, tr.segments[0].end_ms, part="part1"),
        CandidateAudioEvidence("ev-w0", "LR", tr.words[0].start_ms, tr.words[0].end_ms, part="part1"),
    ]
    ver = verify_audio_evidence_batch(candidates, audio_duration_ms=tr.duration_ms)
    assert ver.ok is True, ver.issues
    assert len(ver.verified) == 2


@pytest.mark.security
async def test_chal_12_c2_03_azure_pa_requires_quota_identifiers_and_reconciles_pre_dispatch_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CHAL-12-C2-03: `AzurePronunciationAdapter.assess_short_audio()` must raise `ValueError` when
    `quota_manager` is configured and `job_owner_user_id` or `usage_event_key` is missing, and both
    speech adapters must call `mark_dispatch_started()` inside the `try ... finally` reconciliation
    block so pre-dispatch failures release reservations cleanly (`released_pre_dispatch`).
    """
    from app.db.models import QuotaLedger, QuotaReservation
    from app.db.session import build_async_engine, build_session_factory
    from sqlalchemy import select

    wav_2s = _synth_pcm16_wav(duration_ms=2000)
    master_bytes = os.urandom(32)
    vault = ByokVaultService(master_key_bytes=master_bytes)
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'chal_c2_03.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        uid = accounts[0]["user_id"]

        async with sf() as db, db.begin():
            view = await vault.store_azure_connection(
                db,
                user_id=uid,
                region="eastus",
                resource_slug="c2-03-pa",
                endpoint_url="https://eastus.stt.speech.microsoft.com",
                plaintext_api_key="az_secret_key_for_c2_03_test_only",
            )

        http_hits = 0

        def _should_not_hit(_req: httpx.Request) -> httpx.Response:
            nonlocal http_hits
            http_hits += 1
            return httpx.Response(200, json={"RecognitionStatus": "Success"})

        qm = QuotaManager(sf)
        pa_metered_byok = AzurePronunciationAdapter(
            vault=vault,
            session_factory=sf,
            quota_manager=qm,
            transport=httpx.MockTransport(_should_not_hit),
        )
        # 1a. Missing usage_event_key on quota-managed BYOK PA adapter -> ValueError (0 HTTP calls, 0 ledgers)
        with pytest.raises(ValueError, match="usage_event_key"):
            await pa_metered_byok.assess_short_audio(
                wav_2s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view.connection_id,
                job_owner_user_id=uid,
            )

        # 1b. Missing job_owner_user_id on quota-managed direct PA adapter -> ValueError
        pa_metered_direct = AzurePronunciationAdapter(
            direct_key_getter=lambda: "az_direct_test_key_123456",
            direct_region="eastus",
            quota_manager=qm,
            transport=httpx.MockTransport(_should_not_hit),
        )
        with pytest.raises(ValueError, match="job_owner_user_id"):
            await pa_metered_direct.assess_short_audio(
                wav_2s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                usage_event_key="pa-missing-user-1",
            )
        assert http_hits == 0
        async with sf() as db:
            assert (await db.execute(select(QuotaLedger))).scalars().all() == []

        # 2. Failure during mark_dispatch_started() after reserve() MUST release reservation (`released_pre_dispatch`)
        async def _boom_mark_dispatch(_res_id: str) -> None:
            raise RuntimeError("Simulated DB interruption inside mark_dispatch_started")

        monkeypatch.setattr(qm, "mark_dispatch_started", _boom_mark_dispatch)

        with pytest.raises(RuntimeError, match="Simulated DB interruption"):
            await pa_metered_byok.assess_short_audio(
                wav_2s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                connection_id=view.connection_id,
                job_owner_user_id=uid,
                usage_event_key="pa-pre-dispatch-boom",
            )

        asr_metered = GroqWhisperAsrAdapter(
            api_key_getter=lambda: "gsk_test_only_123456",
            free_tier_verified=True,
            transport=httpx.MockTransport(_should_not_hit),
        )
        with pytest.raises(RuntimeError, match="Simulated DB interruption"):
            await asr_metered.transcribe(
                wav_2s,
                content_type="audio/wav",
                consent_cloud_audio=True,
                quota_manager=qm,
                user_id=uid,
                usage_event_key="stt-pre-dispatch-boom",
            )

        assert http_hits == 0
        async with sf() as db:
            reservations = (await db.execute(select(QuotaReservation))).scalars().all()
            assert len(reservations) == 2
            assert {r.usage_event_key for r in reservations} == {"pa-pre-dispatch-boom", "stt-pre-dispatch-boom"}
            assert all(r.state == "released_pre_dispatch" and r.dispatch_started_at is None for r in reservations)
            ledgers = (await db.execute(select(QuotaLedger))).scalars().all()
            assert all(lg.reserved_usage == 0 and lg.active_in_flight == 0 for lg in ledgers)
    finally:
        await engine.dispose()


@pytest.mark.unit
async def test_chal_12_p2_c2_01_empty_or_whitespace_speaking_part_segments_fail_closed_incomplete() -> None:
    """CHAL-12-P2-C2-01: `evaluate_speaking_foundation()` must NOT count `SpeakingPartInput` items
    whose `segments` are empty `()`, blank whitespace, or contain NUL bytes as `present_parts`,
    failing closed to `quality='incomplete'`, `overall_estimate=None`, `reason_code='missing_required_speaking_parts'`.
    """
    wav_4s = _synth_pcm16_wav(duration_ms=4000)
    fake_pa = await FakeAzurePronunciationAdapter().assess_short_audio(wav_4s, content_type="audio/wav")
    ev_speaking = [
        CandidateAudioEvidence("ev-fc", "FC", 0, 1000, part="part1"),
        CandidateAudioEvidence("ev-p", "P", 200, 1200, part="part1"),
    ]

    # Case 1: Part 2 & Part 3 have empty `segments=()` (unanswered / silent parts)
    res_empty = evaluate_speaking_foundation(
        mode="daily",
        parts=[
            SpeakingPartInput(
                part="part1",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Do you commute daily?",
                segments=(TranscriptSegmentSpan("s1", "part1", "Um yes I take the metro.", 0, 1500),),
            ),
            SpeakingPartInput(
                part="part2",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Describe a book.",
                segments=(),
            ),
            SpeakingPartInput(
                part="part3",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Discuss digital libraries.",
                segments=(),
            ),
        ],
        has_raw_audio=True,
        audio_duration_ms=4000,
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5"), "P": Decimal("6.5")},
        candidate_audio_evidence=ev_speaking,
        pronunciation_assessment=fake_pa,
    )
    assert res_empty.quality == "incomplete"
    assert res_empty.overall_estimate is None
    assert res_empty.present_parts == frozenset({"part1"})
    assert res_empty.reason_code == "missing_required_speaking_parts"
    assert any(lim.code == "missing_required_speaking_parts" for lim in res_empty.limitations)

    # Case 2: Part 2 has blank whitespace only & Part 3 contains a NUL byte
    res_blank_nul = evaluate_speaking_foundation(
        mode="daily",
        parts=[
            SpeakingPartInput(
                part="part1",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Do you commute daily?",
                segments=(TranscriptSegmentSpan("s1", "part1", "Um yes I take the metro.", 0, 1500),),
            ),
            SpeakingPartInput(
                part="part2",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Describe a book.",
                segments=(TranscriptSegmentSpan("s2", "part2", "   \t\n  ", 1500, 2500),),
            ),
            SpeakingPartInput(
                part="part3",
                prompt=f"[{SYNTHETIC_DISCLAIMER}] Discuss digital libraries.",
                segments=(TranscriptSegmentSpan("s3", "part3", "corrupt\x00text", 2500, 3500),),
            ),
        ],
        has_raw_audio=True,
        audio_duration_ms=4000,
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.5"), "P": Decimal("6.5")},
        candidate_audio_evidence=ev_speaking,
        pronunciation_assessment=fake_pa,
    )
    assert res_blank_nul.quality == "incomplete"
    assert res_blank_nul.overall_estimate is None
    assert res_blank_nul.present_parts == frozenset({"part1"})
    assert res_blank_nul.reason_code == "missing_required_speaking_parts"
