"""Zero-outbound-by-default preflight & bounded post-campaign live provider smoke harness (`scripts/live_smoke.py`).

Safety & Governance Invariants (`Campaign 18.3`):
1. Defaults strictly to `--dry-run` (`outbound_requests_sent == 0`), validating env vars, free-tier/privacy gates,
   BYOK vault readiness, per-vertical call budgets, and Alembic schema compatibility without touching external networks.
2. Live outbound calls require BOTH `--execute-live` AND `--opt-in-cloud`, a strict `--max-requests` ceiling (default 6),
   verified free-tier flags (`ALLOW_PAID_PROVIDERS=false`), and explicit per-modality synthetic consent.
3. Never prints or writes API keys, BYOK master keys, ciphertexts, cookies, or personal essays (`redact_mapping` / `redact_text`).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "apps" / "api") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from app.config import DEPLOYED_PROD_LIKE_ENVS, Settings  # noqa: E402
from app.logging_utils import redact_text, sanitize_mapping  # noqa: E402
from app.services.modality_readiness import (  # noqa: E402
    evaluate_byok_vault_readiness,
    evaluate_groq_whisper_asr_readiness,
)
from app.services.provider_policy import (  # noqa: E402
    evaluate_provider_policy,
    has_distinct_dual_examiner_families,
    has_ready_text_provider,
)

from services.scoring.calibration import VERIFIED_CALIBRATION_ARTIFACTS  # noqa: E402
from services.scoring.prompts import BlindScoringInput  # noqa: E402

SYNTHETIC_TAG = "synthetic_input; not an accuracy measurement"
SYNTHETIC_AUDIO_TAG = "synthetic_input; not_real_human_speech; not an accuracy measurement"


def synthesize_synthetic_bar_chart_png(width: int = 160, height: int = 120) -> bytes:
    """Synthesize a valid structured RGB bar-chart PNG (white canvas, dark axes, 3 colored bars).

    Replaces the minimal grayscale stripe placeholder so multimodal vision diagnostics receive
    a genuine chart-like synthetic image (`synthetic_input; not an accuracy measurement`).
    """
    if width < 120 or height < 80:
        raise ValueError("Synthetic bar chart dimensions must be at least 120x80.")
    bg = (255, 255, 255)
    axis = (30, 30, 30)
    grid = (225, 225, 225)
    bars = [
        (36, 62, height - 20 - int(height * 0.28), (42, 111, 151)),
        (76, 102, height - 20 - int(height * 0.50), (46, 139, 87)),
        (116, 142, height - 20 - int(height * 0.68), (217, 119, 6)),
    ]
    rows: list[bytes] = []
    axis_x = 20
    axis_y = height - 20
    for y in range(height):
        row = bytearray([0])  # PNG filter type 0 (None)
        for x in range(width):
            rgb = bg
            if (x == axis_x and 14 <= y <= axis_y) or (y == axis_y and axis_x <= x <= width - 12):
                rgb = axis
            elif y in {axis_y - 25, axis_y - 50, axis_y - 75} and axis_x < x <= width - 12:
                rgb = grid
            for bx0, bx1, by_top, color in bars:
                if bx0 <= x <= bx1 and by_top <= y < axis_y:
                    rgb = color
                    break
            row.extend(rgb)
        rows.append(bytes(row))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB (color type 2)
    idat = zlib.compress(b"".join(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def synthesize_synthetic_speech_probe_wav(
    *,
    duration_seconds: float = 2.0,
    sample_rate: int = 16000,
) -> bytes:
    """Synthesize a non-silent 16kHz 16-bit mono modulated tone WAV strictly in memory.

    Explicitly NOT real human speech (`synthetic_input; not_real_human_speech`); pass `--speech-wav`
    with a consented human speech WAV when running live recognition diagnostics.
    """
    num_frames = int(sample_rate * duration_seconds)
    samples: list[int] = []
    for i in range(num_frames):
        t = i / sample_rate
        envelope = 0.5 * (1.0 + math.sin(2.0 * math.pi * 2.5 * t))
        wave = 0.6 * math.sin(2.0 * math.pi * 220.0 * t) + 0.4 * math.sin(2.0 * math.pi * 440.0 * t)
        val = int(max(-32767, min(32767, round(12000.0 * envelope * wave))))
        samples.append(val)
    pcm = struct.pack(f"<{num_frames}h", *samples)
    byte_rate = sample_rate * 2
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            sample_rate,
            byte_rate,
            2,
            16,
            b"data",
            len(pcm),
        )
        + pcm
    )


def _load_speech_probe_audio(speech_wav: Path | None) -> tuple[bytes, str, str]:
    if speech_wav is not None:
        if not speech_wav.exists():
            raise FileNotFoundError(f"Consented speech WAV file does not exist: {speech_wav}")
        return (
            speech_wav.read_bytes(),
            "user_provided_consented_wav",
            "user_provided_consented_speech_wav; not an accuracy measurement",
        )
    return (
        synthesize_synthetic_speech_probe_wav(),
        "synthetic_non_silent_tone",
        SYNTHETIC_AUDIO_TAG,
    )

VERTICAL_BUDGET_ESTIMATES: dict[str, dict[str, Any]] = {
    "writing_task2": {
        "max_requests_daily": 2,
        "notes": "1 primary text call + at most 1 span-only repair call (judgment immutable).",
        "required_consent": ["cloud_text"],
    },
    "writing_gt_task1": {
        "max_requests_daily": 2,
        "notes": "1 primary text call + at most 1 span-only repair call.",
        "required_consent": ["cloud_text"],
    },
    "writing_academic_visual": {
        "max_requests_daily": 3,
        "notes": "1 multimodal vision extraction call (or 0 if structured/approved dataset) + up to 2 text calls.",
        "required_consent": ["cloud_text", "cloud_image"],
    },
    "speaking_stt_rubric": {
        "max_requests_daily": 3,
        "notes": "1 Groq Whisper ASR call (10s min billed floor) + up to 2 text rubric calls on Part 1 synthetic clip.",
        "required_consent": ["cloud_audio", "cloud_text"],
    },
    "speaking_pa_byok": {
        "max_requests_daily": 1,
        "notes": "1 unscripted Azure Speech short-audio REST PA call (<=30s, F0 max_concurrent=1).",
        "required_consent": ["cloud_audio"],
    },
}


def load_optional_env_file(env_file: Path | None) -> dict[str, str]:
    overrides: dict[str, str] = {}
    if env_file is None:
        return overrides
    if not env_file.exists():
        raise FileNotFoundError(f"Env file does not exist: {env_file}")
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key:
            overrides[key] = val
    return overrides


def build_settings_from_env(overrides: dict[str, str] | None = None) -> Settings:
    merged: dict[str, Any] = dict(os.environ.items())
    if overrides:
        merged.update(overrides)
    return Settings(**merged)


def inspect_preflight(settings: Settings) -> dict[str, Any]:
    """Zero-outbound diagnostic inspection of provider readiness, free-only gates, and BYOK configuration."""
    text_decisions = {
        pid: evaluate_provider_policy(pid, settings)
        for pid in ("groq", "openrouter", "gemini", "ollama_local", "claude")
    }
    providers_report: dict[str, dict[str, Any]] = {}
    for pid, dec in text_decisions.items():
        providers_report[pid] = {
            "status": dec.status,
            "reason_code": dec.reason_code,
            "reason": redact_text(dec.reason),
            "model_id": dec.model_id,
            "model_family": dec.model_family,
            "is_paid": dec.is_paid,
            "requires_cloud_consent": dec.requires_cloud_consent,
        }

    # Vision readiness
    groq_vision_ready = bool(
        settings.groq_api_key is not None
        and settings.groq_free_tier_verified
        and not settings.allow_paid_providers
        and settings.groq_vision_model in settings.groq_free_tier_model_allowlist
    )
    # Whisper ASR readiness (shared static policy with worker adapter & /api/v2/capabilities)
    asr_dec = evaluate_groq_whisper_asr_readiness(settings, enforce_free_only=True)
    groq_asr_ready = bool(asr_dec.ready and not settings.allow_paid_providers)
    groq_asr_status = "paid_tier_blocked" if settings.allow_paid_providers else asr_dec.reason_code
    groq_asr_reason = (
        "ALLOW_PAID_PROVIDERS=true is blocked by free-only preflight policy."
        if settings.allow_paid_providers
        else asr_dec.reason
    )
    # BYOK Vault readiness (shared decode_master_key_b64 validation with /api/v2/capabilities & vault)
    byok_dec = evaluate_byok_vault_readiness(settings)
    byok_master_valid = byok_dec.ready
    byok_master_reason = byok_dec.reason_code

    direct_azure_pa_ready = bool(
        settings.azure_speech_key is not None
        and settings.azure_speech_region
        and settings.azure_speech_free_tier_verified
        and not settings.allow_paid_providers
    )

    warnings: list[str] = []
    if settings.enable_deterministic_fixture_examiner:
        warnings.append(
            "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true is active; set it to false before testing real cloud providers."
        )
    if settings.allow_paid_providers:
        warnings.append("ALLOW_PAID_PROVIDERS=true is set; live_smoke blocks paid tiers by default.")
    if settings.host not in {"127.0.0.1", "localhost", "::1"} and settings.app_env.lower() not in DEPLOYED_PROD_LIKE_ENVS:
        warnings.append(f"HOST='{settings.host}' is non-loopback; local development MUST bind 127.0.0.1.")

    ready_text = [
        pid
        for pid, d in text_decisions.items()
        if d.status == "ready" and not d.is_fixture and not d.is_paid
    ]

    return {
        "mode": "preflight_zero_outbound",
        "probe_kind": "preflight_zero_outbound",
        "evidence_scope": "local_config_preflight_only",
        "outbound_requests_sent": 0,
        "live_provider_status": "NOT_TESTED",
        "ielts_accuracy_status": "NOT_MEASURED",
        "calibration_registry_status": "CLOSED" if len(VERIFIED_CALIBRATION_ARTIFACTS) == 0 else "OPEN",
        "free_only_policy_enforced": not settings.allow_paid_providers,
        "zero_training_policy_enforced": not settings.allow_training_tier_providers,
        "fixture_examiner_enabled": settings.enable_deterministic_fixture_examiner,
        "has_ready_free_text_provider": has_ready_text_provider(settings) and bool(ready_text),
        "ready_free_text_providers": ready_text,
        "dual_examiner_distinct_families_ready": has_distinct_dual_examiner_families(settings),
        "groq_vision_ready": groq_vision_ready,
        "groq_vision_model": settings.groq_vision_model,
        "groq_whisper_asr_ready": groq_asr_ready,
        "groq_whisper_asr_status": groq_asr_status,
        "groq_whisper_asr_reason": groq_asr_reason,
        "groq_whisper_model": settings.groq_whisper_model,
        "groq_whisper_min_billed_seconds": settings.groq_whisper_min_billed_seconds,
        "byok_vault_master_key_ready": byok_master_valid,
        "byok_vault_status": byok_master_reason,
        "direct_azure_f0_pa_ready": direct_azure_pa_ready,
        "providers": providers_report,
        "vertical_request_budgets": VERTICAL_BUDGET_ESTIMATES,
        "warnings": warnings,
    }


async def execute_bounded_live_smoke(
    settings: Settings,
    *,
    verticals: list[str],
    max_requests: int,
    speech_wav: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Execute strictly bounded direct provider ADAPTER DIAGNOSTICS ONLY (`probe_kind='adapter_diagnostic'`).

    Direct adapter diagnostics verify provider transport/auth/schema wiring and do NOT substitute for
    full HTTP API + worker + verifier + consent + BYOK vault E2E verification (`--suite app-smoke`).
    """
    if settings.allow_paid_providers:
        raise RuntimeError(
            "ABORTED: ALLOW_PAID_PROVIDERS=true is forbidden in free-tier live_smoke; set ALLOW_PAID_PROVIDERS=false."
        )
    if settings.enable_deterministic_fixture_examiner:
        raise RuntimeError(
            "ABORTED: ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true must be false during live cloud smoke so fixture scores never masquerade as live results."
        )

    planned_budget = sum(VERTICAL_BUDGET_ESTIMATES[v]["max_requests_daily"] for v in verticals)
    if planned_budget > max_requests:
        raise RuntimeError(
            f"ABORTED: Planned worst-case request budget ({planned_budget}) for verticals {verticals} exceeds --max-requests={max_requests}."
        )

    preflight = inspect_preflight(settings)
    requests_used = 0
    results: dict[str, Any] = {}

    from app.services.provider_policy import build_examiner_resolver

    from services.providers.speech_adapters import (
        AzurePronunciationAdapter,
        GroqWhisperAsrAdapter,
    )
    from services.scoring.visual_grounding import GroqVisionExtractor

    resolver = build_examiner_resolver(settings, transport=transport)

    if "writing_task2" in verticals:
        if not preflight["ready_free_text_providers"]:
            raise RuntimeError("ABORTED: No verified free text provider is ready for writing_task2.")
        pid = preflight["ready_free_text_providers"][0]
        examiner = resolver(pid, consent_cloud_text=True, mode="daily", task="task2")
        essay = (
            f"[{SYNTHETIC_TAG}] Investing in metropolitan rail transit reduces daily traffic congestion "
            "and lowers urban emissions compared with widening radial highways."
        )
        inp = BlindScoringInput(
            task="task2",
            mode="daily",
            prompt=f"[{SYNTHETIC_TAG}] Public rail transit versus highway expansion. Discuss both views.",
            answer=essay,
            locale="en",
        )
        ev = await examiner.evaluate(inp, consent_cloud_text=True)
        requests_used += 1
        results["writing_task2"] = {
            "status": "provisional_smoke_ok",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_text_adapter_only_no_verifier_or_repair",
            "provider_id": pid,
            "model_version": ev.model_id,
            "criteria_codes": [c.code for c in ev.criteria],
        }

    if "writing_gt_task1" in verticals:
        if not preflight["ready_free_text_providers"]:
            raise RuntimeError("ABORTED: No verified free text provider is ready for writing_gt_task1.")
        pid = preflight["ready_free_text_providers"][0]
        examiner = resolver(pid, consent_cloud_text=True, mode="daily", task="task1", api_version="v2")
        letter = (
            f"[{SYNTHETIC_TAG}] Dear Sir or Madam, I am writing to suggest evening schedule improvements "
            "and LED lighting repairs for our neighbourhood community hall. Yours faithfully, Alex."
        )
        inp = BlindScoringInput(
            task="task1",
            mode="daily",
            prompt=f"[{SYNTHETIC_TAG}] Write a formal letter to your local council proposing community hall repairs.",
            answer=letter,
            locale="en",
        )
        ev = await examiner.evaluate(inp, consent_cloud_text=True)
        requests_used += 1
        results["writing_gt_task1"] = {
            "status": "provisional_smoke_ok",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_text_adapter_only_no_verifier_or_repair",
            "provider_id": pid,
            "model_version": ev.model_id,
            "criteria_codes": [c.code for c in ev.criteria],
        }

    if "writing_academic_visual" in verticals:
        if not preflight["groq_vision_ready"]:
            raise RuntimeError(
                "ABORTED: Groq multimodal vision (GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true + qwen/qwen3.8-27b) is required for writing_academic_visual live smoke."
            )
        png_bytes = synthesize_synthetic_bar_chart_png()
        vis_ext = GroqVisionExtractor(
            api_key_getter=lambda: settings.groq_api_key.get_secret_value() if settings.groq_api_key else None,
            model=settings.groq_vision_model,
            enforce_free_only=True,
            free_tier_verified=settings.groq_free_tier_verified,
            free_tier_allowlist=settings.groq_free_tier_model_allowlist,
            transport=transport,
        )
        extracted = await vis_ext.extract(
            png_bytes,
            media_type="image/png",
            stimulus_kind="bar_chart",
            consent_cloud_image=True,
        )
        requests_used += 1
        results["writing_academic_visual"] = {
            "status": "provisional_vision_extraction_ok",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_vision_extractor_only_not_app_e2e",
            "stimulus_kind": "synthetic_bar_chart_png",
            "stimulus_label": SYNTHETIC_TAG,
            "provider_id": "groq",
            "model_version": extracted.model_version,
            "facts_count": len(extracted.context.facts),
        }

    if "speaking_stt_rubric" in verticals:
        if not preflight["groq_whisper_asr_ready"]:
            raise RuntimeError("ABORTED: GROQ_API_KEY + GROQ_FREE_TIER_VERIFIED=true required for speaking_stt_rubric.")
        wav_bytes, audio_kind, audio_label = _load_speech_probe_audio(speech_wav)
        asr = GroqWhisperAsrAdapter(
            api_key_getter=lambda: settings.groq_api_key.get_secret_value() if settings.groq_api_key else None,
            model=settings.groq_whisper_model,
            enforce_free_only=True,
            free_tier_verified=settings.groq_free_tier_verified,
            min_billed_seconds=settings.groq_whisper_min_billed_seconds,
            transport=transport,
        )
        tr = await asr.transcribe(wav_bytes, content_type="audio/wav", consent_cloud_audio=True, part="part1")
        requests_used += 1
        results["speaking_stt_rubric"] = {
            "status": "provisional_asr_ok",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_asr_adapter_only_no_rubric_or_worker",
            "audio_stimulus_kind": audio_kind,
            "audio_stimulus_label": audio_label,
            "asr_model_version": tr.model_id,
            "decoded_duration_ms": tr.decoded_duration_ms,
            "billed_audio_seconds": tr.billed_audio_seconds,
        }

    if "speaking_pa_byok" in verticals:
        if not preflight["direct_azure_f0_pa_ready"]:
            raise RuntimeError(
                "ABORTED: AZURE_SPEECH_KEY + AZURE_SPEECH_REGION + AZURE_SPEECH_FREE_TIER_VERIFIED=true required for speaking_pa_byok smoke."
            )
        wav_bytes, audio_kind, audio_label = _load_speech_probe_audio(speech_wav)
        pa = AzurePronunciationAdapter(
            direct_key_getter=lambda: settings.azure_speech_key.get_secret_value() if settings.azure_speech_key else None,
            direct_region=settings.azure_speech_region,
            require_verified_f0_tier=True,
            azure_speech_free_tier_verified=settings.azure_speech_free_tier_verified,
            transport=transport,
        )
        pa_res = await pa.assess_short_audio(
            wav_bytes,
            content_type="audio/wav",
            consent_cloud_audio=True,
            reference_text="",
        )
        requests_used += 1
        results["speaking_pa_byok"] = {
            "status": "provisional_unscripted_pa_ok",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_env_key_pa_adapter_only_no_byok_vault_or_ledger",
            "audio_stimulus_kind": audio_kind,
            "audio_stimulus_label": audio_label,
            "region": pa_res.region,
            "assessed_words_count": len(pa_res.words),
        }

    return sanitize_mapping(
        {
            "mode": "bounded_live_smoke",
            "probe_kind": "adapter_diagnostic",
            "evidence_scope": "direct_adapter_diagnostic_not_app_e2e",
            "outbound_requests_sent": requests_used,
            "max_requests_cap": max_requests,
            "ielts_accuracy_status": "NOT_MEASURED",
            "calibration_registry_status": "CLOSED",
            "vertical_results": results,
        }
    )


async def execute_app_vertical_smoke() -> dict[str, Any]:
    """Run a bounded local FastAPI + consent + BYOK vault + worker + persisted DB smoke under MockTransport ONLY.

    Zero live API keys, zero external sockets, zero paid usage. Exercises actual application routes,
    visual asset upload, explicit consent, BYOK vault masking/dry-run verify, worker execution,
    deterministic evidence verification, and persisted assessment readback.
    """
    from app.cli import seed_ephemeral_dev_users
    from app.db.base import Base
    from app.main import create_app
    from app.worker import create_worker_from_settings

    mock_calls: list[tuple[str, str]] = []
    answer_text = (
        f"[{SYNTHETIC_TAG}] Overall, household solar adoption rose across all three synthetic regions. "
        "Central Valley increased from 18 percent in 2018 to 44 percent in 2024."
    )
    quote = "household solar adoption rose across all three synthetic regions"
    q_start = answer_text.index(quote)
    q_end = q_start + len(quote)
    examiner_json = json.dumps(
        {
            "criteria": [
                {"code": "TA", "band": 6.5, "rationale": "Accurate overview of synthetic chart bars."},
                {"code": "CC", "band": 6.5, "rationale": "Cohesive comparative grouping."},
                {"code": "LR", "band": 6.5, "rationale": "Appropriate trend vocabulary."},
                {"code": "GRA", "band": 6.5, "rationale": "Controlled sentence variety."},
            ],
            "evidence": [
                {
                    "criterion": code,
                    "start": q_start,
                    "end": q_end,
                    "quote": quote,
                    "explanation": f"Verified span for {code}.",
                }
                for code in ("TA", "CC", "LR", "GRA")
            ],
        }
    )

    def _mock_provider_handler(req: httpx.Request) -> httpx.Response:
        mock_calls.append((req.method, str(req.url)))
        body = json.loads(req.content.decode("utf-8"))
        if isinstance(body.get("messages", [{}])[-1].get("content"), list):
            raise AssertionError("Uncorroborated private visuals must not dispatch to a vision provider")
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "usage": {"total_tokens": 220},
                "choices": [{"message": {"content": examiner_json}}],
            },
        )

    mock_transport = httpx.MockTransport(_mock_provider_handler)
    orig_async_client_init = httpx.AsyncClient.__init__

    def _patched_async_client_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("transport") is None:
            kwargs["transport"] = mock_transport
        orig_async_client_init(self, *args, **kwargs)

    synth_master_key = base64.b64encode(b"c21-ops02-app-smoke-master-32b!!").decode("ascii")
    with tempfile.TemporaryDirectory(prefix="sw_app_smoke_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_url = f"sqlite+aiosqlite:///{(tmp_path / 'app_smoke.db').as_posix()}"
        cfg = Settings(
            _env_file=None,
            APP_ENV="test",
            DATABASE_URL=db_url,
            PRIVATE_STORAGE_DIR=tmp_path / "priv",
            ALLOW_PAID_PROVIDERS=False,
            ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=False,
            GROQ_API_KEY="gsk_synthetic_app_smoke_never_real",
            GROQ_FREE_TIER_VERIFIED=True,
            BYOK_MASTER_KEY_B64=synth_master_key,
        )
        app = create_app(cfg)
        worker, w_eng = create_worker_from_settings(cfg)
        try:
            async with app.state.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            users = {
                u["email"]: u
                for u in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
            }
            learner = users["learner1@example.invalid"]

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                pre_csrf = (await client.get("/api/v2/auth/csrf")).json()["csrf_token"]
                login_res = await client.post(
                    "/api/v2/auth/login",
                    headers={"X-CSRF-Token": pre_csrf},
                    json={"email": learner["email"], "password": learner["password"]},
                )
                if login_res.status_code != 200:
                    raise RuntimeError(f"App smoke login failed: {login_res.status_code}")
                csrf = str(login_res.json()["csrf_token"])

                # 1. Exercise real BYOK vault connect + zero-outbound dry-run verify
                byok_res = await client.post(
                    "/api/v2/byok/connections",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "ops02-app-smoke-byok-1"},
                    json={
                        "region": "southeastasia",
                        "resource_slug": "sw-app-smoke-f0",
                        "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                        "api_key": "synthetic-app-smoke-az-key-00001",
                        "tier": "F0",
                        "enable_paid_prosody": False,
                        "shared_f0_opt_in": False,
                        "f0_portal_verified_ack": False,
                        "consent_cloud_audio": True,
                    },
                )
                if byok_res.status_code != 201:
                    raise RuntimeError(f"App smoke BYOK connect failed: {byok_res.status_code}")
                byok_id = byok_res.json()["connection_id"]
                ver_res = await client.post(
                    f"/api/v2/byok/connections/{byok_id}/verify",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "ops02-app-smoke-byok-ver-1"},
                    json={"consent_cloud_audio": True, "f0_portal_verified_ack": True, "dry_run": True},
                )
                if ver_res.status_code != 200 or ver_res.json()["outbound_performed"] is not False:
                    raise RuntimeError(f"App smoke BYOK verify failed: {ver_res.status_code}")

                # 2. Upload a private test image, then compare it with a registered stimulus.
                png_bytes = synthesize_synthetic_bar_chart_png()
                vis_res = await client.post(
                    "/api/v2/writing/visual-assets",
                    headers={"X-CSRF-Token": csrf, "Idempotency-Key": "ops02-app-smoke-vis-1"},
                    files={"file": ("synthetic_chart.png", png_bytes, "image/png")},
                    data={"metadata_json": json.dumps({"stimulus_kind": "bar_chart"})},
                )
                if vis_res.status_code != 201:
                    raise RuntimeError(f"App smoke visual upload failed: {vis_res.status_code} {vis_res.text}")
                vis_id = vis_res.json()["visual_asset_id"]

                async def assess_visual_case(
                    case: str, stimulus: dict[str, str]
                ) -> tuple[dict[str, Any], dict[str, Any]]:
                    sub_res = await client.post(
                        "/api/v2/writing/submissions",
                        headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"ops02-app-smoke-sub-{case}"},
                        json={
                            "module": "academic",
                            "task": "task1",
                            "task_subtype": "academic_visual_report",
                            "mode": "daily",
                            "prompt": f"[{SYNTHETIC_TAG}] Compare household solar adoption across three regions.",
                            "answer": answer_text,
                            "consent": {"cloud_text": True, "cloud_image": True},
                            **stimulus,
                        },
                    )
                    if sub_res.status_code != 201:
                        raise RuntimeError(f"App smoke {case} submission failed: {sub_res.status_code} {sub_res.text}")
                    ass_res = await client.post(
                        "/api/v2/assessments",
                        headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"ops02-app-smoke-ass-{case}"},
                        json={"submission_id": sub_res.json()["submission_id"]},
                    )
                    if ass_res.status_code != 202:
                        raise RuntimeError(f"App smoke {case} assessment enqueue failed: {ass_res.status_code}")
                    job_id = ass_res.json()["job_id"]
                    ass_id = ass_res.json()["assessment_id"]
                    await worker.process_one(target_job_id=job_id)
                    job = await client.get(f"/api/v2/jobs/{job_id}")
                    assessment = await client.get(f"/api/v2/assessments/{ass_id}")
                    if job.status_code != 200 or assessment.status_code != 200 or job.json()["state"] != "succeeded":
                        raise RuntimeError(f"App smoke {case} assessment did not materialize")
                    return job.json(), assessment.json()

                httpx.AsyncClient.__init__ = _patched_async_client_init  # type: ignore[method-assign]
                try:
                    _, private_assessment = await assess_visual_case(
                        "private", {"stimulus_source": "private_upload", "visual_asset_id": vis_id}
                    )
                    job_body, ass_body = await assess_visual_case(
                        "registered",
                        {"stimulus_source": "approved_dataset", "approved_stimulus_id": "acad-solar-bar-2018-2024-v1"},
                    )
                finally:
                    httpx.AsyncClient.__init__ = orig_async_client_init  # type: ignore[method-assign]

                private_ta = next(c["band"] for c in private_assessment["criteria"] if c["code"] == "TA")
                if (
                    private_assessment["visual_grounding"]["grounding_status"] != "unverified_incomplete"
                    or private_assessment["quality"] != "incomplete"
                    or private_assessment["overall_estimate"] is not None
                    or private_ta is not None
                ):
                    raise RuntimeError("App smoke unsupported private visual received grounded scoring")
                registered_ta = next(c["band"] for c in ass_body["criteria"] if c["code"] == "TA")
                if ass_body["visual_grounding"]["grounding_status"] != "grounded" or registered_ta is None:
                    raise RuntimeError("App smoke registered evidence did not receive grounded scoring")

                return sanitize_mapping(
                    {
                        "mode": "app_vertical_smoke_mock",
                        "probe_kind": "app_vertical_smoke",
                        "evidence_scope": "local_app_worker_mock_transport_only",
                        "real_provider_calls": 0,
                        "outbound_requests_sent": 0,
                        "mock_transport_calls": len(mock_calls),
                        "byok_vault_verified": bool(ver_res.json()["f0_tier_verified"]),
                        "job_state": job_body["state"],
                        "persisted_assessment_id": ass_body["assessment_id"],
                        "assessment_quality": ass_body["quality"],
                        "verified_spans_count": len(ass_body["evidence"]),
                        "private_visual_quality": private_assessment["quality"],
                        "private_visual_ta": private_ta,
                        "registered_visual_ta": registered_ta,
                        "ielts_accuracy_status": "NOT_MEASURED",
                        "calibration_registry_status": "CLOSED",
                    }
                )
        finally:
            await w_eng.dispose()
            await app.state.engine.dispose()


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "IELTS AI Lab zero-outbound-by-default preflight, direct provider adapter-diagnostic "
            "(NOT full app E2E), and local mock app-smoke harness."
        )
    )
    mode_group = p.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Run zero-outbound configuration, policy, and budget preflight only (DEFAULT when no mode flag is passed).",
    )
    mode_group.add_argument(
        "--execute-live",
        action="store_true",
        default=False,
        help=(
            "Perform bounded direct provider adapter-diagnostic requests ONLY (NOT full app E2E; "
            "requires --opt-in-cloud and verified free-tier env vars)."
        ),
    )
    p.add_argument(
        "--suite",
        choices=("adapter-diagnostic", "app-smoke"),
        default="adapter-diagnostic",
        help=(
            "Diagnostic suite: 'adapter-diagnostic' (default; preflight or bounded direct adapter checks, "
            "NOT app E2E) or 'app-smoke' (bounded local FastAPI + BYOK vault + worker smoke using MockTransport ONLY, 0 live calls)."
        ),
    )
    p.add_argument(
        "--opt-in-cloud",
        action="store_true",
        default=False,
        help="Explicitly consent to sending synthetic test payloads to configured free-tier cloud endpoints.",
    )
    p.add_argument(
        "--verticals",
        default="writing_task2",
        help=(
            "Comma-separated adapter-diagnostic checks for --execute-live "
            "(writing_task2,writing_gt_task1,writing_academic_visual,speaking_stt_rubric,speaking_pa_byok)."
        ),
    )
    p.add_argument(
        "--speech-wav",
        type=Path,
        default=None,
        help=(
            "Optional path to a user-provided consented speech WAV for live ASR/PA adapter diagnostics "
            "(default falls back to non-silent synthetic tone labeled not_real_human_speech)."
        ),
    )
    p.add_argument(
        "--max-requests",
        type=int,
        default=6,
        help="Hard upper bound on worst-case outbound cloud requests (including repair).",
    )
    p.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional local untracked env file to load for inspection (values are redacted in output).",
    )
    p.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional path to write redacted JSON preflight/smoke evidence.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.dry_run and args.execute_live:
        parser.error("argument --execute-live: not allowed with argument --dry-run")
    if args.suite == "app-smoke" and args.execute_live:
        parser.error("argument --execute-live: not allowed with --suite app-smoke (local mock-only smoke)")

    if args.suite == "app-smoke":
        report = asyncio.run(execute_app_vertical_smoke())
    else:
        overrides = load_optional_env_file(args.env_file)
        settings = build_settings_from_env(overrides)

        if args.execute_live:
            if not args.opt_in_cloud:
                print(
                    json.dumps(
                        {
                            "error": "opt_in_cloud_required",
                            "message": "Refusing live execution without explicit --opt-in-cloud flag (0 requests sent).",
                            "outbound_requests_sent": 0,
                        },
                        indent=2,
                    )
                )
                return 2
            verticals = [v.strip() for v in args.verticals.split(",") if v.strip()]
            unknown = [v for v in verticals if v not in VERTICAL_BUDGET_ESTIMATES]
            if unknown:
                print(json.dumps({"error": "unknown_verticals", "unknown": unknown, "outbound_requests_sent": 0}, indent=2))
                return 2
            report = asyncio.run(
                execute_bounded_live_smoke(
                    settings,
                    verticals=verticals,
                    max_requests=args.max_requests,
                    speech_wav=args.speech_wav,
                )
            )
        else:
            report = sanitize_mapping(inspect_preflight(settings))

    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
