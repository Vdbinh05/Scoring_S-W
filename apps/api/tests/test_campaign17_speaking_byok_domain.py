"""Campaign 17 TDD & domain verification suite (`C13-BE-05`, `C13-BE-06`, `C13-BE-07` + `v2_speaking_byok`).

All test inputs are synthesized in memory (`synthetic_input; not an accuracy measurement`) with an active
socket guard proving `0` live network connections, `0` FFmpeg/Whisper downloads, and `0` real API keys.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import (
    Assessment,
    AssessmentJob,
    ByokConnection,
    IdempotencyRecord,
    OutboxEvent,
    PrivacyReceipt,
    QuotaLedger,
    QuotaReservation,
    Submission,
)
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.routers import v2_speaking_byok
from app.security import sha256_hex
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, update
from tests.conftest import authenticate_client

from services.byok.vault import ByokOwnershipError, ByokVaultService
from services.providers.base import ProviderPolicyError, ProviderTransientError
from services.providers.speech_adapters import (
    GROQ_WHISPER_MIN_BILLED_SECONDS,
    AzurePronunciationAdapter,
    GroqWhisperAsrAdapter,
    PronunciationAssessmentPayload,
    TranscriptSegmentSpan,
    WordPronunciationScore,
)
from services.providers.speech_gateway import (
    MandatorySpeechPolicyQuotaGateway,
    SpeechGatewayLeaseExpiredError,
)
from services.quota.manager import (
    QuotaConcurrencyError,
    QuotaManager,
    ReservationHandle,
)
from services.scoring.invariants import MANDATORY_SINGLE_TASK_LIMITATION
from services.scoring.speaking_guards import (
    PRONUNCIATION_REQUIRES_AUDIO_LIMITATION,
    SINGLE_PART_SPEAKING_PRACTICE_LIMITATION,
    SpeakingV2PartInput,
    evaluate_speaking_v2_assessment,
)
from services.storage.audio_probe import (
    classify_audio_for_artifact,
    parse_ogg_duration_ms,
    probe_audio_ffprobe,
    read_private_audio_bytes,
    store_private_audio_bytes,
    synthesize_ogg_opus_bytes,
    unlink_private_audio_compensated,
)
from services.storage.guards import (
    AZURE_SHORT_PA_MAX_DURATION_MS,
    StorageGuardError,
    inspect_and_validate_audio_bytes,
)
from services.verifier.audio_verifier import (
    CandidateAudioEvidence,
    verify_v2_speaking_evidence_batch,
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


def _build_multipart_body(
    *,
    file_bytes: bytes,
    filename: str,
    content_type: str,
    metadata: dict[str, Any],
    boundary: str = "----swCampaign17Boundary",
) -> tuple[bytes, str]:
    meta_bytes = json.dumps(metadata, separators=(",", ":")).encode("utf-8")
    parts = [
        f"--{boundary}\r\n".encode("ascii"),
        (
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("ascii"),
        file_bytes,
        b"\r\n",
        f"--{boundary}\r\n".encode("ascii"),
        b'Content-Disposition: form-data; name="metadata_json"\r\nContent-Type: application/json\r\n\r\n',
        meta_bytes,
        f"\r\n--{boundary}--\r\n".encode("ascii"),
    ]
    return b"".join(parts), f'multipart/form-data; boundary="{boundary}"'


@pytest_asyncio.fixture(autouse=True)
async def _ban_live_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero live network socket connections across all Campaign 17 tests."""

    def _deny_socket(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Live network socket connections are forbidden in Campaign 17 tests!")

    monkeypatch.setattr(socket.socket, "connect", _deny_socket)
    monkeypatch.setattr(socket, "create_connection", _deny_socket)
    monkeypatch.setattr(socket, "getaddrinfo", _deny_socket)


# ==============================================================================
# 1. Ogg/Opus Granule Duration, Video-Track Guard & Compensated Private Storage
# ==============================================================================


@pytest.mark.unit
async def test_c17_ogg_opus_granule_probe_35s_ceiling_unknown_granule_video_rejection_and_compensated_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1a. Synthesized 5s Ogg/Opus -> verified 5000ms, short_rest PA eligible
    ogg_5s = synthesize_ogg_opus_bytes(duration_ms=5000, channels=1, valid_granule=True)
    dur_5, sr_5, ch_5, codec_5 = parse_ogg_duration_ms(ogg_5s)
    assert (dur_5, sr_5, ch_5, codec_5) == (5000, 48000, 1, "opus")

    cls_5 = classify_audio_for_artifact(ogg_5s, "audio/ogg", allow_ffprobe=False)
    assert cls_5.duration_ms == 5000
    assert cls_5.duration_verified is True
    assert cls_5.pa_short_audio_eligible is True
    assert cls_5.pa_mode_supported == "short_rest"
    assert cls_5.pa_ineligible_reason is None

    # 1b. Synthesized 35s Ogg/Opus -> verified 35000ms, chunked_unscripted_rest_gated, rejected by 30s PA guard
    ogg_35s = synthesize_ogg_opus_bytes(duration_ms=35_000, channels=1, valid_granule=True)
    cls_35 = classify_audio_for_artifact(ogg_35s, "audio/ogg", allow_ffprobe=False)
    assert cls_35.duration_ms == 35_000
    assert cls_35.duration_verified is True
    assert cls_35.pa_short_audio_eligible is False
    assert cls_35.pa_mode_supported == "chunked_unscripted_rest_gated"
    assert cls_35.pa_ineligible_reason == "duration_exceeds_30s_short_rest_limit"

    pa_35_adapter = AzurePronunciationAdapter(
        direct_key_getter=lambda: "az_direct_key_should_not_be_read",
        direct_region="eastus",
        transport=httpx.MockTransport(lambda _r: pytest.fail("35s Ogg/Opus must be rejected pre-dispatch!")),
    )
    with pytest.raises(StorageGuardError) as exc_35:
        await pa_35_adapter.assess_short_audio(ogg_35s, content_type="audio/ogg", consent_cloud_audio=True)
    assert exc_35.value.code == "audio_duration_exceeded"

    # 1c. Unknown-granule (-1) Ogg/Opus -> fail-closed audio_duration_unverifiable (even if declared_duration_ms=5000!)
    ogg_unknown = synthesize_ogg_opus_bytes(duration_ms=5000, channels=1, valid_granule=False)
    dur_unk, _, _, codec_unk = parse_ogg_duration_ms(ogg_unknown)
    assert dur_unk is None and codec_unk == "opus"

    cls_unk = classify_audio_for_artifact(ogg_unknown, "audio/ogg", allow_ffprobe=False)
    assert cls_unk.duration_verified is False
    assert cls_unk.pa_short_audio_eligible is False
    assert cls_unk.pa_mode_supported == "ineligible"
    assert cls_unk.pa_ineligible_reason == "audio_duration_unverifiable"

    with pytest.raises(StorageGuardError) as exc_bypass:
        inspect_and_validate_audio_bytes(
            ogg_unknown,
            "audio/ogg",
            max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
            declared_duration_ms=5000,
            require_azure_pa_format=True,
        )
    assert exc_bypass.value.code == "audio_duration_unverifiable"

    with pytest.raises(StorageGuardError) as exc_pa_unk:
        await pa_35_adapter.assess_short_audio(ogg_unknown, content_type="audio/ogg", consent_cloud_audio=True)
    assert exc_pa_unk.value.code == "audio_duration_unverifiable"

    # Corrupted Ogg CRC32 also returns None duration -> fail-closed
    corrupted_ogg = bytearray(ogg_5s)
    corrupted_ogg[-2] ^= 0xFF
    assert parse_ogg_duration_ms(bytes(corrupted_ogg))[0] is None

    # 1d. Video-track rejection in BOTH WebM EBML header (even when audio track is also present) and ffprobe JSON
    webm_with_video_and_audio = (
        b"\x1a\x45\xdf\xa3" + b"\x42\x82\x84webm" + b"\x83\x81\x01" + b"\x83\x81\x02" + (b"\x00" * 40)
    )
    with pytest.raises(StorageGuardError) as exc_webm_vid:
        inspect_and_validate_audio_bytes(webm_with_video_and_audio, "audio/webm", allow_ffprobe=False)
    assert exc_webm_vid.value.code == "unsupported_media_type"
    assert "Video tracks are forbidden" in exc_webm_vid.value.message

    monkeypatch.setattr("services.storage.audio_probe.shutil.which", lambda _cmd: "ffprobe")

    def _fake_ffprobe_video(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ffprobe"],
            returncode=0,
            stdout=json.dumps(
                {
                    "streams": [
                        {"codec_type": "audio", "codec_name": "opus", "sample_rate": "48000", "channels": 1},
                        {"codec_type": "video", "codec_name": "vp9"},
                    ],
                    "format": {"duration": "4.000"},
                }
            ),
            stderr="",
        )

    monkeypatch.setattr("services.storage.audio_probe.subprocess.run", _fake_ffprobe_video)
    with pytest.raises(StorageGuardError) as exc_ff_vid:
        probe_audio_ffprobe(ogg_5s, suffix=".webm", storage_root=tmp_path / "ff_tmp")
    assert exc_ff_vid.value.code == "unsupported_media_type"

    # 1e. Private storage read/write SHA-256 verification and compensated unlink on OSError
    audio_root = tmp_path / "private_audio"
    art_id = uuid7_str()
    obj_key, saved_path = store_private_audio_bytes(
        audio_root,
        artifact_id=art_id,
        media_type="audio/ogg",
        data=ogg_5s,
    )
    assert saved_path.is_file()
    expected_sha = hashlib.sha256(ogg_5s).hexdigest()
    assert read_private_audio_bytes(audio_root, object_key=obj_key, expected_sha256=expected_sha) == ogg_5s

    with pytest.raises(StorageGuardError) as exc_tamper:
        read_private_audio_bytes(audio_root, object_key=obj_key, expected_sha256="0" * 64)
    assert exc_tamper.value.code == "corrupted_private_audio"

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'comp_del.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        def _fail_unlink(self: Path, *_a: Any, **_kw: Any) -> None:
            raise PermissionError("Simulated Windows file lock during unlink")

        monkeypatch.setattr(Path, "unlink", _fail_unlink)
        uid = uuid7_str()
        async with sf() as db, db.begin():
            state = await unlink_private_audio_compensated(
                db,
                storage_root=audio_root,
                object_key=obj_key,
                user_id=uid,
                artifact_id=art_id,
            )
            assert state == "pending_compensation_retry"

        async with sf() as db:
            receipts = (await db.execute(select(PrivacyReceipt))).scalars().all()
            assert len(receipts) == 1
            assert receipts[0].receipt_kind == "media_delete_compensation"
            assert receipts[0].status == "pending_compensation_retry"
            assert receipts[0].user_id_sha256 == sha256_hex(uid)
            assert art_id in receipts[0].details_json
    finally:
        await engine.dispose()


# ==============================================================================
# 2. Groq 10s Billing Floor, Mandatory Speech Gateway & Unscripted Azure PA F0
# ==============================================================================


@pytest.mark.security
async def test_c17_mandatory_speech_gateway_10s_groq_floor_lease_fencing_unscripted_pa_and_f0_concurrency(
    tmp_path: Path,
) -> None:
    assert GROQ_WHISPER_MIN_BILLED_SECONDS == 10

    # C13-BE-05: GroqWhisperAsrAdapter default free_tier_verified=False fails closed
    with pytest.raises(ProviderPolicyError) as exc_c13_05:
        GroqWhisperAsrAdapter(api_key_getter=lambda: "gsk_synthetic_key")
    assert exc_c13_05.value.reason_code == "unverified_free_tier"

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c17_gateway.db').as_posix()}"
    engine = build_async_engine(db_url)
    sf = build_session_factory(engine)
    vault = ByokVaultService(master_key_bytes=os.urandom(32))

    wav_2_4s = _synth_pcm16_wav(duration_ms=2400)
    wav_14_2s = _synth_pcm16_wav(duration_ms=14_200)
    ogg_5s = synthesize_ogg_opus_bytes(duration_ms=5000)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]["user_id"]
        u2 = accounts["learner2@example.invalid"]["user_id"]
        qm = QuotaManager(sf)

        # Create real job row for FK integrity on QuotaReservation.job_id
        sub_id, ass_id, job_id = uuid7_str(), uuid7_str(), uuid7_str()
        now = utc_now()
        async with sf() as db, db.begin():
            db.add(
                Submission(
                    id=sub_id,
                    user_id=u1,
                    skill="speaking",
                    task="part1",
                    mode="daily",
                    prompt=f"[{SYNTHETIC_DISCLAIMER}] Do you cycle to work?",
                    answer="[speaking_audio_submission]",
                    answer_sha256=sha256_hex("[speaking_audio_submission]"),
                    answer_code_points=len("[speaking_audio_submission]"),
                    consent_cloud_text=True,
                    consent_cloud_audio=True,
                    created_at=now,
                )
            )
            await db.flush()
            db.add(
                Assessment(
                    id=ass_id,
                    user_id=u1,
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
                    user_id=u1,
                    assessment_id=ass_id,
                    state="processing",
                    attempt_count=1,
                    max_attempts=3,
                    lease_owner="lease-tok-c17",
                    created_at=now,
                    updated_at=now,
                )
            )

        # 2a. Gateway refuses missing quota_manager, job_id, user_id, lease_token, or period_bucket
        for bad_kwargs in (
            {"quota_manager": None, "job_id": job_id, "user_id": u1, "attempt_count": 1, "lease_token": "lt", "verify_lease_fn": lambda: asyncio.sleep(0, result=True), "period_bucket": "2026-12"},
            {"quota_manager": qm, "job_id": "", "user_id": u1, "attempt_count": 1, "lease_token": "lt", "verify_lease_fn": lambda: asyncio.sleep(0, result=True), "period_bucket": "2026-12"},
            {"quota_manager": qm, "job_id": job_id, "user_id": "", "attempt_count": 1, "lease_token": "lt", "verify_lease_fn": lambda: asyncio.sleep(0, result=True), "period_bucket": "2026-12"},
            {"quota_manager": qm, "job_id": job_id, "user_id": u1, "attempt_count": 1, "lease_token": "  ", "verify_lease_fn": lambda: asyncio.sleep(0, result=True), "period_bucket": "2026-12"},
            {"quota_manager": qm, "job_id": job_id, "user_id": u1, "attempt_count": 1, "lease_token": "lt", "verify_lease_fn": lambda: asyncio.sleep(0, result=True), "period_bucket": ""},
        ):
            with pytest.raises(ProviderPolicyError):
                MandatorySpeechPolicyQuotaGateway(**bad_kwargs)  # type: ignore[arg-type]

        groq_calls = 0

        def _groq_handler(req: httpx.Request) -> httpx.Response:
            nonlocal groq_calls
            groq_calls += 1
            dur_s = 2.4 if groq_calls == 1 else 14.2
            return httpx.Response(
                200,
                json={
                    "language": "en",
                    "duration": dur_s,
                    "text": f"[{SYNTHETIC_DISCLAIMER}] Um I commute by metro daily.",
                    "segments": [{"id": 0, "start": 0.0, "end": dur_s, "text": "Um I commute by metro daily."}],
                    "words": [{"word": "metro", "start": 0.4, "end": 0.9}],
                },
            )

        groq_asr = GroqWhisperAsrAdapter(
            api_key_getter=lambda: "gsk_synthetic_c17_key",
            free_tier_verified=True,
            transport=httpx.MockTransport(_groq_handler),
        )

        # 2b. Expired lease & missing consent block with 0 outbound HTTP calls
        gw_expired = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u1,
            attempt_count=1,
            lease_token="lease-expired",
            verify_lease_fn=lambda: asyncio.sleep(0, result=False),
            period_bucket="2026-12-08",
        )
        with pytest.raises(ProviderPolicyError) as exc_no_consent:
            await gw_expired.transcribe_metered(
                groq_asr,
                wav_2_4s,
                content_type="audio/wav",
                consent_cloud_audio=False,
            )
        assert exc_no_consent.value.reason_code == "audio_consent_required"

        with pytest.raises(SpeechGatewayLeaseExpiredError):
            await gw_expired.transcribe_metered(
                groq_asr,
                wav_2_4s,
                content_type="audio/wav",
                consent_cloud_audio=True,
            )
        assert groq_calls == 0

        # Pre-dispatch lease expiry AFTER reserve releases reservation cleanly (`released_pre_dispatch`)
        lease_checks = 0

        async def _expire_on_second_check() -> bool:
            nonlocal lease_checks
            lease_checks += 1
            return lease_checks == 1

        gw_flip = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u1,
            attempt_count=1,
            lease_token="lease-flip",
            verify_lease_fn=_expire_on_second_check,
            period_bucket="2026-12-08",
        )
        with pytest.raises(SpeechGatewayLeaseExpiredError):
            await gw_flip.transcribe_metered(
                groq_asr,
                wav_2_4s,
                content_type="audio/wav",
                consent_cloud_audio=True,
            )
        assert groq_calls == 0
        async with sf() as db:
            r_pre = (await db.execute(select(QuotaReservation))).scalar_one()
            assert r_pre.state == "released_pre_dispatch"

        # 2c. C13-BE-06: 2.4s clip -> billed_seconds=10; 14.2s clip -> billed_seconds=15 (cumulative 25s)
        gw_active = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u1,
            attempt_count=1,
            lease_token="lease-tok-c17",
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
            period_bucket="2026-12-08",
        )
        tr_short = await gw_active.transcribe_metered(
            groq_asr,
            wav_2_4s,
            content_type="audio/wav",
            consent_cloud_audio=True,
            part="part1",
        )
        assert tr_short.decoded_duration_ms == 2400
        assert tr_short.estimated_audio_seconds == 3
        assert tr_short.provider_reported_audio_seconds == 3
        assert tr_short.billed_audio_seconds == 10

        tr_long = await gw_active.transcribe_metered(
            groq_asr,
            wav_14_2s,
            content_type="audio/wav",
            consent_cloud_audio=True,
            part="part2",
        )
        assert tr_long.decoded_duration_ms == 14_200
        assert tr_long.estimated_audio_seconds == 15
        assert tr_long.provider_reported_audio_seconds == 15
        assert tr_long.billed_audio_seconds == 15

        stt_lid = await qm.ensure_ledger(
            stable_resource_key="provider:groq",
            modality_meter="speech_stt_audio",
            period_bucket="2026-12-08",
            user_id=u1,
            budget_limit=7200,
        )
        stt_snap = await qm.get_ledger_snapshot(stt_lid)
        assert stt_snap["app_observed_usage"] == 25  # 10 + 15
        assert stt_snap["provider_reported_usage"] == 18  # 3 + 15
        assert stt_snap["reserved_usage"] == 0

        # 2d. C13-BE-07: Azure BYOK f0_tier_verified gate, unscripted header (no ReferenceText/EnableMiscue),
        #     omitted CompletenessScore, and strict max_concurrent=1 on speech_pa_audio
        az_secret = "az_personal_f0_secret_c17_1122334455"
        async with sf() as db, db.begin():
            view_u1 = await vault.store_azure_connection(
                db,
                user_id=u1,
                region="southeastasia",
                resource_slug="c17-f0-pa",
                endpoint_url="https://southeastasia.stt.speech.microsoft.com",
                plaintext_api_key=az_secret,
            )
            conn_id = view_u1.connection_id

        azure_requests: list[httpx.Request] = []

        def _azure_unscripted_handler(req: httpx.Request) -> httpx.Response:
            azure_requests.append(req)
            pa_json = json.loads(base64.b64decode(req.headers["Pronunciation-Assessment"]).decode("utf-8"))
            assert pa_json == {
                "GradingSystem": "HundredMark",
                "Granularity": "Word",
                "Dimension": "Comprehensive",
            }
            assert "ReferenceText" not in pa_json
            assert "EnableMiscue" not in pa_json
            assert "EnableProsodyAssessment" not in pa_json
            # Unscripted Azure response omitting CompletenessScore!
            return httpx.Response(
                200,
                json={
                    "RecognitionStatus": "Success",
                    "Duration": 50_000_000,
                    "DisplayText": "Public transit reduces urban congestion.",
                    "NBest": [
                        {
                            "AccuracyScore": 86.0,
                            "FluencyScore": 83.5,
                            "PronScore": 84.8,
                            "Words": [
                                {
                                    "Word": "Public",
                                    "Offset": 1_000_000,
                                    "Duration": 4_000_000,
                                    "PronunciationAssessment": {"AccuracyScore": 87.0, "ErrorType": "None"},
                                }
                            ],
                        }
                    ],
                },
            )

        pa_adapter = AzurePronunciationAdapter(
            vault=vault,
            session_factory=sf,
            quota_manager=qm,
            require_verified_f0_tier=True,
            transport=httpx.MockTransport(_azure_unscripted_handler),
        )

        # Unverified F0 tier MUST block with 0 outbound calls both directly and via gateway
        with pytest.raises(ProviderPolicyError) as exc_f0_direct:
            await pa_adapter.assess_short_audio(
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                connection_id=conn_id,
                job_owner_user_id=u1,
                usage_event_key="direct-unv-1",
            )
        assert exc_f0_direct.value.reason_code == "blocked_unverified_f0_tier"

        with pytest.raises(ProviderPolicyError) as exc_f0_gw:
            await gw_active.assess_pronunciation_metered(
                pa_adapter,
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                byok_connection_id=conn_id,
                part="part1",
            )
        assert exc_f0_gw.value.reason_code == "blocked_unverified_f0_tier"
        assert len(azure_requests) == 0

        # Cross-user BYOK borrowing blocked via gateway
        gw_u2 = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u2,
            attempt_count=1,
            lease_token="lease-u2",
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
            period_bucket="2026-12-08",
        )
        with pytest.raises(ByokOwnershipError) as exc_borrow:
            await gw_u2.assess_pronunciation_metered(
                pa_adapter,
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                byok_connection_id=conn_id,
            )
        assert exc_borrow.value.code == "cross_user_key_borrowing_forbidden"
        assert len(azure_requests) == 0

        # Mark f0_tier_verified = True and prove max_concurrent=1 blocks parallel F0 requests
        async with sf() as db, db.begin():
            await db.execute(
                update(ByokConnection).where(ByokConnection.id == conn_id).values(f0_tier_verified=True)
            )

        in_flight_entered = asyncio.Event()
        release_in_flight = asyncio.Event()

        async def _barrier_hook(_h: ReservationHandle) -> None:
            in_flight_entered.set()
            await release_in_flight.wait()

        gw_slot1 = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u1,
            attempt_count=1,
            lease_token="lease-pa-slot1",
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
            period_bucket="2026-12",
            pre_dispatch_hook=_barrier_hook,
        )
        gw_slot2 = MandatorySpeechPolicyQuotaGateway(
            quota_manager=qm,
            job_id=job_id,
            user_id=u1,
            attempt_count=1,
            lease_token="lease-pa-slot2",
            verify_lease_fn=lambda: asyncio.sleep(0, result=True),
            period_bucket="2026-12",
        )

        task_1 = asyncio.create_task(
            gw_slot1.assess_pronunciation_metered(
                pa_adapter,
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                byok_connection_id=conn_id,
                part="part1",
            )
        )
        await asyncio.wait_for(in_flight_entered.wait(), timeout=5.0)

        # Second concurrent F0 request MUST fail immediately with QuotaConcurrencyError (max_concurrent=1)
        with pytest.raises(QuotaConcurrencyError):
            await gw_slot2.assess_pronunciation_metered(
                pa_adapter,
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                byok_connection_id=conn_id,
                part="part2",
            )

        release_in_flight.set()
        pa_res = await asyncio.wait_for(task_1, timeout=5.0)
        assert len(azure_requests) == 1
        assert pa_res.completeness_score is None
        assert pa_res.accuracy_score == 86.0
        assert pa_res.fluency_score == 83.5

        # Post-dispatch network timeout holds unknown_reconcile_usage (`reconcile_pending_unknown_usage`)
        pa_timeout_adapter = AzurePronunciationAdapter(
            vault=vault,
            session_factory=sf,
            require_verified_f0_tier=True,
            transport=httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ReadTimeout("simulated timeout"))),
        )
        with pytest.raises(ProviderTransientError):
            await gw_slot2.assess_pronunciation_metered(
                pa_timeout_adapter,
                ogg_5s,
                content_type="audio/ogg",
                consent_cloud_audio=True,
                byok_connection_id=conn_id,
                part="part3",
            )
        assert gw_slot2.post_dispatch_ambiguity is True
        pa_lid = await qm.ensure_ledger(
            stable_resource_key=view_u1.stable_resource_key,
            modality_meter="speech_pa_audio",
            period_bucket="2026-12",
            user_id=u1,
            budget_limit=18_000,
            max_concurrent=1,
        )
        pa_snap = await qm.get_ledger_snapshot(pa_lid)
        assert pa_snap["app_observed_usage"] == 5
        assert pa_snap["unknown_reconcile_usage"] == 5
        async with sf() as db:
            max_conc = (
                await db.execute(select(QuotaLedger.max_concurrent).where(QuotaLedger.id == pa_lid))
            ).scalar_one()
            assert max_conc == 1
    finally:
        await engine.dispose()


# ==============================================================================
# 3. v2 AudioEvidence Verifier & Single-Part vs Full Speaking Evaluator
# ==============================================================================


@pytest.mark.unit
def test_c17_v2_audio_evidence_verifier_and_speaking_v2_evaluator() -> None:
    art_p1 = "0193a600-1001-7000-8000-000000000001"
    art_p2 = "0193a600-1002-7000-8000-000000000002"
    art_p3 = "0193a600-1003-7000-8000-000000000003"
    dur_map = {
        (art_p1, "part1"): 5000,
        (art_p2, "part2"): 25_000,
        (art_p3, "part3"): 8000,
    }

    # 3a. Valid v2 evidence batch vs invalid bindings, bounds, sources, and ASR-backed 'P' claim
    ok_batch = verify_v2_speaking_evidence_batch(
        [
            CandidateAudioEvidence(
                id="ev-fc-1",
                criterion="FC",
                start_ms=100,
                end_ms=4900,
                part="part1",
                audio_artifact_id=art_p1,
                evidence_source="asr_transcript",
                source_model_version="groq:whisper-large-v3-turbo",
            ),
            CandidateAudioEvidence(
                id="ev-p-1",
                criterion="P",
                start_ms=200,
                end_ms=4800,
                part="part1",
                audio_artifact_id=art_p1,
                evidence_source="azure_pa_unscripted",
                source_model_version="azure_speech:unscripted_pa_v1",
            ),
        ],
        part_artifact_durations_ms=dur_map,
    )
    assert ok_batch.ok is True and len(ok_batch.verified) == 2

    bad_batch = verify_v2_speaking_evidence_batch(
        [
            # Missing audio_artifact_id
            CandidateAudioEvidence("b1", "FC", 0, 1000, part="part1", evidence_source="asr_transcript", source_model_version="v1"),
            # Swapped artifact/part binding (art_p1 claimed as part2)
            CandidateAudioEvidence("b2", "LR", 0, 1000, part="part2", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version="v1"),
            # Out of bounds (5001 > 5000ms for art_p1)
            CandidateAudioEvidence("b3", "GRA", 0, 5001, part="part1", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version="v1"),
            # Unknown evidence_source
            CandidateAudioEvidence("b4", "FC", 0, 1000, part="part1", audio_artifact_id=art_p1, evidence_source="guessed", source_model_version="v1"),
            # Pronunciation 'P' citing ASR transcript instead of azure_pa_unscripted
            CandidateAudioEvidence("b5", "P", 0, 1000, part="part1", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version="v1"),
            # Missing source_model_version
            CandidateAudioEvidence("b6", "FC", 0, 1000, part="part1", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version=""),
        ],
        part_artifact_durations_ms=dur_map,
    )
    assert bad_batch.ok is False
    assert {iss.reason for iss in bad_batch.issues} == {
        "missing_audio_artifact_id",
        "unknown_part_artifact_binding",
        "audio_span_out_of_bounds",
        "invalid_evidence_source",
        "pronunciation_evidence_requires_acoustic_pa",
        "invalid_source_model_version",
    }

    unscripted_pa = PronunciationAssessmentPayload(
        provider_id="azure-speech",
        region="southeastasia",
        stable_resource_key="azure_speech:southeastasia:c17",
        recognized_text="I usually travel by metro.",
        duration_ms=5000,
        accuracy_score=85.0,
        fluency_score=82.0,
        completeness_score=None,  # Omitted in unscripted mode!
        prosody_score=None,
        pron_score=83.8,
        words=(WordPronunciationScore("metro", 86.0, "None", 1200, 1700),),
        estimated_audio_seconds=5,
        provider_reported_audio_seconds=5,
    )

    p1_input = SpeakingV2PartInput(
        part="part1",
        audio_artifact_id=art_p1,
        audio_duration_ms=5000,
        prompt=f"[{SYNTHETIC_DISCLAIMER}] How do you travel to work?",
        segments=(TranscriptSegmentSpan("s1", "part1", "Um I usually travel by metro.", 0, 4800),),
    )

    # 3b. Single-part practice WITH valid unscripted PA:
    # Default fail-closed (`acoustic_p_rubric_verified=False`) withholds P=None & overall=None while preserving PA evidence (`C20-SPEECH-01`).
    single_unverified_p = evaluate_speaking_v2_assessment(
        task="part1",
        mode="daily",
        parts=[p1_input],
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.0"), "P": Decimal("6.5")},
        candidate_audio_evidence=ok_batch.verified,  # type: ignore[arg-type]
        pronunciation_assessment=unscripted_pa,
    )
    assert single_unverified_p.quality == "incomplete"
    assert single_unverified_p.overall_estimate is None
    assert single_unverified_p.criteria_bands["P"] is None
    assert single_unverified_p.criteria_bands["FC"] == Decimal("6.5")
    assert any(ev.evidence_source == "azure_pa_unscripted" for ev in single_unverified_p.verified_audio_evidence)

    # Explicit validated acoustic rubric (`acoustic_p_rubric_verified=True`) -> provisional overall_estimate + single_part limitation
    single_ok = evaluate_speaking_v2_assessment(
        task="part1",
        mode="daily",
        parts=[p1_input],
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.0"), "P": Decimal("6.5")},
        candidate_audio_evidence=ok_batch.verified,  # type: ignore[arg-type]
        pronunciation_assessment=unscripted_pa,
        acoustic_p_rubric_verified=True,
    )
    assert single_ok.quality == "provisional"
    assert single_ok.overall_estimate == Decimal("6.5")
    assert single_ok.criteria_bands["P"] == Decimal("6.5")
    assert single_ok.is_four_skill_ielts_overall is False
    single_lim_codes = {lim.code for lim in single_ok.limitations}
    assert SINGLE_PART_SPEAKING_PRACTICE_LIMITATION.code in single_lim_codes
    assert MANDATORY_SINGLE_TASK_LIMITATION.code in single_lim_codes

    # 3c. Single-part practice WITHOUT PA (no_byok / >30s gated / f0_unverified) -> P=None, overall=None, strips P evidence
    single_no_pa = evaluate_speaking_v2_assessment(
        task="part1",
        mode="daily",
        parts=[p1_input],
        candidate_criteria={"FC": Decimal("6.5"), "LR": Decimal("6.5"), "GRA": Decimal("6.0"), "P": Decimal("7.0")},
        candidate_audio_evidence=[
            CandidateAudioEvidence(
                id="ev-fc-1",
                criterion="FC",
                start_ms=100,
                end_ms=4800,
                part="part1",
                audio_artifact_id=art_p1,
                evidence_source="asr_transcript",
                source_model_version="groq:whisper-large-v3-turbo",
            ),
            CandidateAudioEvidence(
                id="ev-p-unsolicited",
                criterion="P",
                start_ms=200,
                end_ms=4000,
                part="part1",
                audio_artifact_id=art_p1,
                evidence_source="asr_transcript",
                source_model_version="groq:whisper-large-v3-turbo",
            ),
        ],
        pronunciation_assessment=None,
    )
    assert single_no_pa.quality == "incomplete"
    assert single_no_pa.criteria_bands["P"] is None
    assert single_no_pa.overall_estimate is None
    assert all(ev.criterion != "P" for ev in single_no_pa.verified_audio_evidence)
    assert len(single_no_pa.verified_audio_evidence) == 1
    assert PRONUNCIATION_REQUIRES_AUDIO_LIMITATION.code in {lim.code for lim in single_no_pa.limitations}

    # 3d. speaking_full missing Part 3 -> incomplete; speaking_full with all 3 parts + PA -> provisional 6.5
    p2_input = SpeakingV2PartInput(
        part="part2",
        audio_artifact_id=art_p2,
        audio_duration_ms=25_000,
        prompt=f"[{SYNTHETIC_DISCLAIMER}] Describe a quiet library.",
        segments=(TranscriptSegmentSpan("s2", "part2", "The central library has quiet study desks.", 0, 22_000),),
    )
    p3_input = SpeakingV2PartInput(
        part="part3",
        audio_artifact_id=art_p3,
        audio_duration_ms=8000,
        prompt=f"[{SYNTHETIC_DISCLAIMER}] Should libraries remain free?",
        segments=(TranscriptSegmentSpan("s3", "part3", "Civic libraries democratize knowledge.", 0, 7500),),
    )

    full_missing_p3 = evaluate_speaking_v2_assessment(
        task="speaking_full",
        mode="daily",
        parts=[p1_input, p2_input],
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 6.5},
        candidate_audio_evidence=[
            CandidateAudioEvidence("e1", "FC", 100, 4000, part="part1", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version="v1"),
            CandidateAudioEvidence("e2", "P", 100, 4000, part="part2", audio_artifact_id=art_p2, evidence_source="azure_pa_unscripted", source_model_version="v1"),
        ],
        pronunciation_assessment=unscripted_pa,
        acoustic_p_rubric_verified=True,
    )
    assert full_missing_p3.quality == "incomplete"
    assert full_missing_p3.overall_estimate is None
    assert full_missing_p3.reason_code == "missing_required_speaking_parts"

    full_ok = evaluate_speaking_v2_assessment(
        task="speaking_full",
        mode="daily",
        parts=[p1_input, p2_input, p3_input],
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 6.5},
        candidate_audio_evidence=[
            CandidateAudioEvidence("e1", "FC", 100, 4000, part="part1", audio_artifact_id=art_p1, evidence_source="asr_transcript", source_model_version="v1"),
            CandidateAudioEvidence("e2", "LR", 500, 19_000, part="part2", audio_artifact_id=art_p2, evidence_source="asr_transcript", source_model_version="v1"),
            CandidateAudioEvidence("e3", "P", 200, 7000, part="part3", audio_artifact_id=art_p3, evidence_source="azure_pa_unscripted", source_model_version="v1"),
        ],
        pronunciation_assessments={"part1": unscripted_pa, "part2": unscripted_pa, "part3": unscripted_pa},
        acoustic_p_rubric_verified=True,
    )
    assert full_ok.quality == "provisional"
    assert full_ok.overall_estimate == Decimal("6.5")

    # Mock mode without verified calibration defers cleanly
    mock_def = evaluate_speaking_v2_assessment(
        task="speaking_full",
        mode="mock",
        parts=[p1_input, p2_input, p3_input],
        candidate_criteria={"FC": 7.0, "LR": 7.0, "GRA": 7.0, "P": 7.0},
        candidate_audio_evidence=[],
        pronunciation_assessment=unscripted_pa,
        speaking_calibration_validated=False,
    )
    assert mock_def.defer_job is True and mock_def.reason_code == "mock_speaking_unvalidated"


# ==============================================================================
# 4. `/api/v2/speaking/*` & `/api/v2/byok/*` Router Security, BOLA & Idempotency
# ==============================================================================


@pytest.mark.integration
async def test_c17_v2_speaking_and_byok_router_end_to_end_bola_idempotency_v1_upgrade_and_disconnect(
    tmp_path: Path,
) -> None:
    master_bytes = os.urandom(32)
    master_b64 = base64.b64encode(master_bytes).decode("ascii")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'c17_v2_routes.db').as_posix()}"

    # Verify 503 byok_master_key_missing when BYOK_MASTER_KEY_B64 is omitted
    cfg_no_mk = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv_v2",
        BYOK_MASTER_KEY_B64=None,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app_no_mk = create_app(cfg_no_mk)
    app_no_mk.include_router(v2_speaking_byok.router)

    cfg = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        PRIVATE_STORAGE_DIR=tmp_path / "priv_v2",
        BYOK_MASTER_KEY_B64=master_b64,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(cfg)
    # Allow DELETE in CORS middleware irrelevant for same-origin loopback ASGITransport; mount v2 router locally
    app.include_router(v2_speaking_byok.router)

    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]
        u2 = accounts["learner2@example.invalid"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_no_mk),
            base_url="http://testserver",
        ) as c_nomk:
            csrf_nomk = await authenticate_client(c_nomk, u1["email"], u1["password"])
            r_503 = await c_nomk.post(
                "/api/v2/byok/connections",
                headers={"X-CSRF-Token": csrf_nomk, "Idempotency-Key": "byok-nomk-1"},
                json={
                    "region": "southeastasia",
                    "resource_slug": "learner1-f0",
                    "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                    "api_key": "az_secret_key_for_503_check_only",
                    "tier": "F0",
                    "enable_paid_prosody": False,
                    "shared_f0_opt_in": False,
                    "f0_portal_verified_ack": False,
                    "consent_cloud_audio": True,
                },
            )
            assert r_503.status_code == 503
            assert r_503.json()["error"]["code"] == "byok_master_key_missing"

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c1,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c2,
        ):
            csrf1 = await authenticate_client(c1, u1["email"], u1["password"])
            csrf2 = await authenticate_client(c2, u2["email"], u2["password"])

            # 4a. Upload 5s Ogg/Opus (short_rest) + 35s Ogg/Opus (chunked_unscripted_rest_gated) + reject -1 granule
            body_5s, ct_5s = _build_multipart_body(
                file_bytes=synthesize_ogg_opus_bytes(duration_ms=5000),
                filename="p1.ogg",
                content_type="audio/ogg",
                metadata={"part": "part1", "question_id": "spk-p1-1", "source_recording": "synthetic_fixture"},
            )
            r_up1 = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "aud-up-1", "Content-Type": ct_5s},
                content=body_5s,
            )
            assert r_up1.status_code == 201, r_up1.text
            art1_id = r_up1.json()["audio_artifact_id"]
            assert r_up1.json()["pa_short_audio_eligible"] is True
            assert r_up1.json()["pa_mode_supported"] == "short_rest"

            # Idempotent replay returns identical artifact ID
            r_up1_replay = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "aud-up-1", "Content-Type": ct_5s},
                content=body_5s,
            )
            assert r_up1_replay.status_code == 201 and r_up1_replay.json()["audio_artifact_id"] == art1_id

            body_35s, ct_35s = _build_multipart_body(
                file_bytes=synthesize_ogg_opus_bytes(duration_ms=35_000),
                filename="p2.ogg",
                content_type="audio/ogg",
                metadata={"part": "part2", "source_recording": "synthetic_fixture"},
            )
            r_up2 = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "aud-up-2", "Content-Type": ct_35s},
                content=body_35s,
            )
            assert r_up2.status_code == 201
            art2_id = r_up2.json()["audio_artifact_id"]
            assert r_up2.json()["pa_short_audio_eligible"] is False
            assert r_up2.json()["pa_mode_supported"] == "chunked_unscripted_rest_gated"

            body_unk, ct_unk = _build_multipart_body(
                file_bytes=synthesize_ogg_opus_bytes(duration_ms=5000, valid_granule=False),
                filename="bad.ogg",
                content_type="audio/ogg",
                metadata={"part": "part3"},
            )
            r_unk = await c1.post(
                "/api/v2/speaking/audio-artifacts",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "aud-up-unk", "Content-Type": ct_unk},
                content=body_unk,
            )
            assert r_unk.status_code == 422
            assert r_unk.json()["error"]["code"] == "audio_duration_unverifiable"

            # Anti-BOLA: User 2 gets 404 on GET and DELETE of User 1's audio artifact
            assert (await c2.get(f"/api/v2/speaking/audio-artifacts/{art1_id}")).status_code == 404
            assert (
                await c2.delete(
                    f"/api/v2/speaking/audio-artifacts/{art1_id}",
                    headers={"X-CSRF-Token": csrf2},
                )
            ).status_code == 404

            # 4b. BYOK connect, scrubbed idempotency, verify (0 outbound), legacy v1 rotate upgrade & disconnect
            raw_key_1 = "az_super_secret_v2_byok_key_1234567890"
            raw_key_2 = "az_super_secret_v2_byok_key_ROTATED_999"

            # Missing consent_cloud_audio -> 422; enable_paid_prosody=True -> 422
            assert (
                await c1.post(
                    "/api/v2/byok/connections",
                    headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "byok-noconsent"},
                    json={
                        "region": "southeastasia",
                        "resource_slug": "u1-f0-sea",
                        "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                        "api_key": raw_key_1,
                        "consent_cloud_audio": False,
                    },
                )
            ).status_code == 422
            assert (
                await c1.post(
                    "/api/v2/byok/connections",
                    headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "byok-prosody"},
                    json={
                        "region": "southeastasia",
                        "resource_slug": "u1-f0-sea",
                        "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                        "api_key": raw_key_1,
                        "enable_paid_prosody": True,
                        "consent_cloud_audio": True,
                    },
                )
            ).status_code == 422

            r_byok = await c1.post(
                "/api/v2/byok/connections",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "byok-create-1"},
                json={
                    "region": "southeastasia",
                    "resource_slug": "u1-f0-sea",
                    "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                    "api_key": raw_key_1,
                    "f0_portal_verified_ack": False,
                    "consent_cloud_audio": True,
                },
            )
            assert r_byok.status_code == 201, r_byok.text
            conn_id = r_byok.json()["connection_id"]
            assert r_byok.json()["masked_key"] == "****"
            assert r_byok.json()["aad_envelope_version"] == "sw-byok-v2"
            assert r_byok.json()["outbound_gate_status"] == "blocked_unverified_f0_tier"
            assert raw_key_1 not in r_byok.text

            # Verify raw API key is NEVER stored in IdempotencyRecord
            async with app.state.session_factory() as db:
                idem_rows = (await db.execute(select(IdempotencyRecord))).scalars().all()
                for ir in idem_rows:
                    assert raw_key_1 not in (ir.response_json or "")
                    assert raw_key_1 not in ir.request_sha256

            # User 2 anti-BOLA on BYOK get/verify/rotate/disconnect + speaking submission referencing User 1's BYOK
            assert (await c2.get(f"/api/v2/byok/connections/{conn_id}")).status_code == 404
            assert (
                await c2.post(
                    f"/api/v2/byok/connections/{conn_id}/verify",
                    headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "bola-ver"},
                    json={"consent_cloud_audio": True, "f0_portal_verified_ack": True},
                )
            ).status_code == 404

            # Verify endpoint performs ZERO outbound calls and transitions gate to ready_when_consented
            r_ver = await c1.post(
                f"/api/v2/byok/connections/{conn_id}/verify",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "byok-ver-1"},
                json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
            )
            assert r_ver.status_code == 200
            assert r_ver.json()["outbound_performed"] is False
            assert r_ver.json()["f0_tier_verified"] is True
            assert r_ver.json()["outbound_gate_status"] == "ready_when_consented"
            assert "Azure Portal" in r_ver.json()["portal_verification_hint"]

            # Seed a legacy v1 BYOK row + quota usage, verify region-mismatch -> blocked_reconnect_required, then rotate -> sw-byok-v2 preserving quota!
            legacy_cid = uuid7_str()
            legacy_nonce = os.urandom(12)
            legacy_aad = f"sw-byok-v1|{u1['user_id']}|{legacy_cid}|azure_speech".encode()
            legacy_ct = AESGCM(master_bytes).encrypt(legacy_nonce, b"legacy_v1_azure_key_123456", legacy_aad)
            legacy_res_key = "azure_speech:eastus:legacy-f0"
            async with app.state.session_factory() as db, db.begin():
                db.add(
                    ByokConnection(
                        id=legacy_cid,
                        user_id=u1["user_id"],
                        provider="azure_speech",
                        stable_resource_key=legacy_res_key,
                        region="westus",  # Mismatches eastus in stable_resource_key!
                        endpoint_host="westus.stt.speech.microsoft.com",
                        tier="F0",
                        f0_tier_verified=True,
                        ciphertext_b64=base64.b64encode(legacy_ct).decode("ascii"),
                        nonce_b64=base64.b64encode(legacy_nonce).decode("ascii"),
                        key_version=1,
                        status="active",
                        created_at=utc_now(),
                    )
                )
                db.add(
                    QuotaLedger(
                        stable_resource_key=legacy_res_key,
                        modality_meter="speech_pa_audio",
                        period_bucket=utc_now().strftime("%Y-%m"),
                        user_id=u1["user_id"],
                        budget_limit=18_000,
                        app_observed_usage=42,
                        reserved_usage=0,
                        unknown_reconcile_usage=0,
                        active_in_flight=0,
                        max_concurrent=1,
                        updated_at=utc_now(),
                    )
                )

            r_leg_ver = await c1.post(
                f"/api/v2/byok/connections/{legacy_cid}/verify",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "leg-ver-1"},
                json={"consent_cloud_audio": True, "f0_portal_verified_ack": True},
            )
            assert r_leg_ver.status_code == 200
            assert r_leg_ver.json()["outbound_gate_status"] == "blocked_reconnect_required"

            async with app.state.session_factory() as db, db.begin():
                await db.execute(
                    update(ByokConnection)
                    .where(ByokConnection.id == legacy_cid)
                    .values(region="eastus", endpoint_host="eastus.stt.speech.microsoft.com")
                )

            r_rot = await c1.post(
                f"/api/v2/byok/connections/{legacy_cid}/rotate",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "leg-rot-1"},
                json={"api_key": raw_key_2},
            )
            assert r_rot.status_code == 200, r_rot.text
            assert r_rot.json()["aad_envelope_version"] == "sw-byok-v2"
            assert r_rot.json()["key_version"] == 2
            assert r_rot.json()["quota"]["observed_seconds"] == 42
            assert raw_key_2 not in r_rot.text

            # 4c. Speaking submission validations + valid submission + BYOK disconnect cancelling queued job
            assert (
                await c1.post(
                    "/api/v2/speaking/submissions",
                    headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "spk-sub-mismatch"},
                    json={
                        "task": "part1",
                        "mode": "daily",
                        "parts": [{"part": "part2", "prompt": "Mismatch", "audio_artifact_id": art2_id}],
                        "consent": {"cloud_text": True, "cloud_audio": True},
                    },
                )
            ).status_code == 422

            assert (
                await c1.post(
                    "/api/v2/speaking/submissions",
                    headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "spk-sub-art-mismatch"},
                    json={
                        "task": "part1",
                        "mode": "daily",
                        "parts": [{"part": "part1", "prompt": "Wrong part artifact", "audio_artifact_id": art2_id}],
                        "consent": {"cloud_text": True, "cloud_audio": True},
                    },
                )
            ).status_code == 422

            # User 2 referencing User 1's audio artifact -> 404 anti-BOLA
            assert (
                await c2.post(
                    "/api/v2/speaking/submissions",
                    headers={"X-CSRF-Token": csrf2, "Idempotency-Key": "spk-sub-bola"},
                    json={
                        "task": "part1",
                        "mode": "daily",
                        "parts": [{"part": "part1", "prompt": "BOLA probe", "audio_artifact_id": art1_id}],
                        "consent": {"cloud_text": True, "cloud_audio": True},
                    },
                )
            ).status_code == 404

            r_sub = await c1.post(
                "/api/v2/speaking/submissions",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "spk-sub-ok-1"},
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [
                        {
                            "part": "part1",
                            "prompt": f"[{SYNTHETIC_DISCLAIMER}] Do you prefer trains or buses?",
                            "question_id": "spk-p1-1",
                            "audio_artifact_id": art1_id,
                        }
                    ],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                    "byok_connection_id": conn_id,
                },
            )
            assert r_sub.status_code == 201, r_sub.text
            spk_sub_id = r_sub.json()["submission_id"]
            assert r_sub.json()["skill"] == "speaking"

            # Enqueue a queued job tied to conn_id, then disconnect conn_id -> cancels job & stamps OutboxEvent
            aid_q, jid_q = uuid7_str(), uuid7_str()
            now_q = utc_now()
            async with app.state.session_factory() as db, db.begin():
                db.add(
                    Assessment(
                        id=aid_q,
                        user_id=u1["user_id"],
                        submission_id=spk_sub_id,
                        is_materialized=False,
                        limitations_json="[]",
                        created_at=now_q,
                    )
                )
                await db.flush()
                db.add(
                    AssessmentJob(
                        id=jid_q,
                        user_id=u1["user_id"],
                        assessment_id=aid_q,
                        byok_connection_id=conn_id,
                        state="queued",
                        created_at=now_q,
                        updated_at=now_q,
                    )
                )
                await db.flush()
                db.add(
                    OutboxEvent(
                        event_type="assessment.requested",
                        job_id=jid_q,
                        payload_json="{}",
                        created_at=now_q,
                        dispatched_at=None,
                    )
                )

            r_disc = await c1.post(
                f"/api/v2/byok/connections/{conn_id}/disconnect",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "byok-disc-1"},
            )
            assert r_disc.status_code == 200
            assert r_disc.json()["status"] == "disconnected"
            assert r_disc.json()["cancelled_pending_jobs"] == 1

            # New Speaking submission referencing disconnected BYOK connection -> 409 byok_disconnected
            r_sub_disc = await c1.post(
                "/api/v2/speaking/submissions",
                headers={"X-CSRF-Token": csrf1, "Idempotency-Key": "spk-sub-after-disc"},
                json={
                    "task": "part1",
                    "mode": "daily",
                    "parts": [{"part": "part1", "prompt": "After disconnect", "audio_artifact_id": art1_id}],
                    "consent": {"cloud_text": True, "cloud_audio": True},
                    "byok_connection_id": conn_id,
                },
            )
            assert r_sub_disc.status_code == 409
            assert r_sub_disc.json()["error"]["code"] == "byok_disconnected"

            # Delete audio artifact 2 cleanly
            r_del = await c1.delete(
                f"/api/v2/speaking/audio-artifacts/{art2_id}",
                headers={"X-CSRF-Token": csrf1},
            )
            assert r_del.status_code == 200
            assert r_del.json()["db_deleted"] is True
            assert r_del.json()["storage_cleanup_state"] == "deleted"
            assert (await c1.get(f"/api/v2/speaking/audio-artifacts/{art2_id}")).status_code == 404
    finally:
        await app_no_mk.state.engine.dispose()
        await app.state.engine.dispose()
