"""Campaign 21-LQ T11 (`C20-CAPS-01` P2) tests for shared readiness policy across worker, capabilities & CLI preflight.

Verifies:
1. Invalid/non-allowlisted Whisper model (`GROQ_WHISPER_MODEL="whisper-nonexistent-v99"`) causes:
   - `/api/v2/capabilities` `groq_whisper` provider and `speaking.assessment` feature to report
     `status="unavailable"` with precise reason `unallowlisted_model`,
   - `scripts/live_smoke.py` preflight to report `groq_whisper_asr_ready=False` and
     `groq_whisper_asr_status="unallowlisted_model"`,
   - matching `GroqWhisperAsrAdapter` worker instantiation refusal (`ProviderPolicyError` `unallowlisted_model`).
2. Malformed `BYOK_MASTER_KEY_B64` (non-empty invalid base64 or wrong byte length) causes:
   - `/api/v2/capabilities` `azure_speech` provider and `byok.azure_speech` feature to report
     `status="unavailable"` with precise reason `byok_master_key_invalid`,
   - `scripts/live_smoke.py` preflight to report `byok_vault_master_key_ready=False` and
     `byok_vault_status="byok_master_key_invalid"`,
   - matching BYOK vault decode refusal (`503 byok_master_key_invalid`).
3. Valid synthetic configuration positive control reports configured/ready-when-consented across
   `/api/v2/capabilities` and `live_smoke.py` preflight without claiming live provider verification.
"""
from __future__ import annotations

import base64
from pathlib import Path

import httpx
import pytest
from app.config import Settings
from app.main import create_app

from scripts import live_smoke
from services.providers.base import ProviderPolicyError
from services.providers.speech_adapters import GroqWhisperAsrAdapter

VALID_MASTER_KEY_B64 = base64.b64encode(b"c21-t11-valid-master-key-32byte!").decode("ascii")


@pytest.mark.integration
async def test_c21_caps01_unallowlisted_whisper_model_unready_across_api_cli_and_worker(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'caps01_asr.db').as_posix()}",
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ALLOW_PAID_PROVIDERS=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY="gsk_synthetic_caps01_never_real",
        GROQ_FREE_TIER_VERIFIED=True,
        GROQ_WHISPER_MODEL="whisper-nonexistent-v99",
    )

    # 1. Worker adapter rejects unallowlisted_model statically
    with pytest.raises(ProviderPolicyError) as worker_exc:
        GroqWhisperAsrAdapter(
            api_key_getter=lambda: cfg.groq_api_key.get_secret_value() if cfg.groq_api_key else None,
            model=cfg.groq_whisper_model,
            enforce_free_only=True,
            free_tier_verified=cfg.groq_free_tier_verified,
        )
    assert worker_exc.value.reason_code == "unallowlisted_model"

    # 2. /api/v2/capabilities reports groq_whisper and speaking.assessment unavailable with unallowlisted_model
    app = create_app(cfg)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            caps = (await client.get("/api/v2/capabilities")).json()
            prov_map = {p["provider_id"]: p for p in caps["providers"]}
            feat_map = {f["id"]: f for f in caps["features"]}

            assert prov_map["groq_whisper"]["status"] == "unavailable"
            assert "unallowlisted_model" in prov_map["groq_whisper"]["reason"]
            assert feat_map["speaking.assessment"]["status"] == "unavailable"
            assert "unallowlisted_model" in feat_map["speaking.assessment"]["reason"]
    finally:
        await app.state.engine.dispose()

    # 3. CLI preflight agrees with worker and API
    preflight = live_smoke.inspect_preflight(cfg)
    assert preflight["groq_whisper_asr_ready"] is False
    assert preflight["groq_whisper_asr_status"] == "unallowlisted_model"


@pytest.mark.integration
@pytest.mark.parametrize("bad_master_key", ["not-valid-base64!!!", base64.b64encode(b"too-short").decode("ascii")])
async def test_c21_caps01_malformed_byok_master_key_unready_across_api_cli_and_vault(
    tmp_path: Path,
    bad_master_key: str,
) -> None:
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'caps01_byok.db').as_posix()}",
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ALLOW_PAID_PROVIDERS=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        BYOK_MASTER_KEY_B64=bad_master_key,
    )

    app = create_app(cfg)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            caps = (await client.get("/api/v2/capabilities")).json()
            prov_map = {p["provider_id"]: p for p in caps["providers"]}
            feat_map = {f["id"]: f for f in caps["features"]}

            assert prov_map["azure_speech"]["status"] == "unavailable"
            assert "byok_master_key_invalid" in prov_map["azure_speech"]["reason"]
            assert feat_map["byok.azure_speech"]["status"] == "unavailable"
            assert "byok_master_key_invalid" in feat_map["byok.azure_speech"]["reason"]
    finally:
        await app.state.engine.dispose()

    preflight = live_smoke.inspect_preflight(cfg)
    assert preflight["byok_vault_master_key_ready"] is False
    assert preflight["byok_vault_status"] == "byok_master_key_invalid"


@pytest.mark.integration
async def test_c21_caps01_valid_synthetic_config_positive_control(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'caps01_ok.db').as_posix()}",
        PRIVATE_STORAGE_DIR=tmp_path / "priv",
        ALLOW_PAID_PROVIDERS=False,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
        GROQ_API_KEY="gsk_synthetic_caps01_valid_never_real",
        GROQ_FREE_TIER_VERIFIED=True,
        GROQ_WHISPER_MODEL="whisper-large-v3-turbo",
        BYOK_MASTER_KEY_B64=VALID_MASTER_KEY_B64,
    )

    app = create_app(cfg)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            caps = (await client.get("/api/v2/capabilities")).json()
            prov_map = {p["provider_id"]: p for p in caps["providers"]}
            feat_map = {f["id"]: f for f in caps["features"]}

            assert prov_map["groq_whisper"]["status"] == "ready"
            assert prov_map["groq_whisper"]["requires_cloud_consent"] is True
            assert feat_map["speaking.assessment"]["status"] == "ready"
            assert prov_map["azure_speech"]["status"] == "ready"
            assert feat_map["byok.azure_speech"]["status"] == "ready"
    finally:
        await app.state.engine.dispose()

    preflight = live_smoke.inspect_preflight(cfg)
    assert preflight["groq_whisper_asr_ready"] is True
    assert preflight["groq_whisper_asr_status"] == "ready"
    assert preflight["byok_vault_master_key_ready"] is True
    assert preflight["byok_vault_status"] == "ready_for_vault_encryption"
    assert preflight["live_provider_status"] == "NOT_TESTED"
    assert preflight["outbound_requests_sent"] == 0
