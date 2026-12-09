"""Campaign 21-LQ T14 (`C20-OPS-02` P1) tests for `scripts/live_smoke.py` diagnostic scope & app smoke.

Verifies:
1. Direct adapter checks are explicitly labeled `probe_kind="adapter_diagnostic"` (NOT full application
   E2E evidence) in CLI `--help`, JSON output, and `docs/lanes/be/SETUP-LIVE-TEST.md`.
2. Synthetic visual & audio stimuli replace the grayscale stripe and pure-silence placeholders with:
   - a valid structured synthetic bar-chart PNG (`synthesize_synthetic_bar_chart_png`),
   - a valid non-silent synthetic WAV (`synthesize_synthetic_speech_probe_wav`) explicitly labeled
     `synthetic_input; not_real_human_speech`, plus optional `--speech-wav` for consented human audio.
3. Bounded local `--suite app-smoke` runs through actual FastAPI routes + consent + BYOK vault +
   worker + persisted DB assessment output using `MockTransport` ONLY (external sockets blocked,
   0 real provider calls), while preserving T01 `--dry-run`/`--execute-live` mutual exclusion.
"""
from __future__ import annotations

import base64
import json
import socket
import struct
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts import live_smoke
from services.storage.image_guards import inspect_and_validate_image_bytes

SYNTH = "synthetic_input; not an accuracy measurement"


@pytest.fixture(autouse=True)
def _block_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_connect = socket.socket.connect
    orig_socketpair = socket.socketpair
    allow_self_pipe = False

    def _safe_socketpair(*args: Any, **kwargs: Any) -> Any:
        nonlocal allow_self_pipe
        allow_self_pipe = True
        try:
            return orig_socketpair(*args, **kwargs)
        finally:
            allow_self_pipe = False

    def _deny_connect(self: socket.socket, address: Any) -> Any:
        if allow_self_pipe:
            return orig_connect(self, address)
        raise AssertionError(f"External sockets are strictly forbidden in T14 tests (attempted {address!r}).")

    def _deny_create_connection(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"External sockets are strictly forbidden in T14 tests (attempted {args!r}).")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


def _write_fake_all_env(tmp_path: Path) -> Path:
    env_file = tmp_path / "c21_t14_fake.env"
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=development",
                "ALLOW_PAID_PROVIDERS=false",
                "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false",
                "GROQ_API_KEY=gsk_synthetic_t14_never_real",
                "GROQ_FREE_TIER_VERIFIED=true",
                "AZURE_SPEECH_KEY=az_synthetic_t14_never_real_key_1234",
                "AZURE_SPEECH_REGION=southeastasia",
                "AZURE_SPEECH_FREE_TIER_VERIFIED=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return env_file


@pytest.mark.unit
def test_c21_ops02_cli_help_and_docs_distinguish_adapter_diagnostic_from_app_e2e() -> None:
    help_text = live_smoke.build_arg_parser().format_help().lower()
    assert "adapter_diagnostic" in help_text or "adapter-diagnostic" in help_text
    assert "app-smoke" in help_text
    assert "--speech-wav" in help_text

    repo_root = Path(__file__).resolve().parents[3]
    doc_text = (repo_root / "docs" / "lanes" / "be" / "SETUP-LIVE-TEST.md").read_text(encoding="utf-8").lower()
    assert "adapter_diagnostic" in doc_text or "adapter diagnostic" in doc_text
    assert "app-smoke" in doc_text
    assert "--speech-wav" in doc_text


@pytest.mark.unit
def test_c21_ops02_synthetic_stimuli_are_structured_chart_and_non_silent_wav() -> None:
    # 1. Valid structured RGB bar-chart PNG (not minimal grayscale stripe)
    png_bytes = live_smoke.synthesize_synthetic_bar_chart_png()
    meta = inspect_and_validate_image_bytes(png_bytes, "image/png")
    assert meta.media_type == "image/png"
    assert meta.width_px >= 120 and meta.height_px >= 80
    # IHDR color type at byte 25 must be RGB (2) or RGBA (6), not grayscale stripe (0)
    assert png_bytes[25] in {2, 6}

    # 2. Non-silent 16kHz 16-bit mono WAV
    wav_bytes = live_smoke.synthesize_synthetic_speech_probe_wav()
    assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"
    pcm_data = wav_bytes[44:]
    assert len(pcm_data) >= 32000
    samples = struct.unpack(f"<{len(pcm_data) // 2}h", pcm_data)
    assert any(s != 0 for s in samples), "Synthetic speech probe WAV must not be pure silence (all zeros)"
    assert max(abs(s) for s in samples) >= 500


@pytest.mark.unit
async def test_c21_ops02_adapter_diagnostic_labels_scope_and_supports_speech_wav(tmp_path: Path) -> None:
    env_file = _write_fake_all_env(tmp_path)
    cfg = live_smoke.build_settings_from_env(live_smoke.load_optional_env_file(env_file))

    captured_audio_payloads: list[bytes] = []

    def _mock_handler(req: httpx.Request) -> httpx.Response:
        url_s = str(req.url)
        if url_s.endswith("/openai/v1/chat/completions"):
            body = json.loads(req.content.decode("utf-8"))
            if isinstance(body["messages"][-1]["content"], list):
                vis_json = json.dumps(
                    {
                        "stimulus_kind": "bar_chart",
                        "title": "Synthetic Bar Chart",
                        "unit": "percent",
                        "time_points": ["2020", "2024"],
                        "facts": ["Synthetic bar A increased from 20% to 60%."],
                        "stages": [],
                    }
                )
                return httpx.Response(
                    200,
                    json={
                        "model": "qwen/qwen3.8-27b",
                        "usage": {"total_tokens": 120},
                        "choices": [{"message": {"content": vis_json}}],
                    },
                )
            raise AssertionError("Unexpected text completion in this subset")
        if url_s.endswith("/openai/v1/audio/transcriptions"):
            captured_audio_payloads.append(req.content)
            return httpx.Response(
                200,
                json={
                    "text": f"[{SYNTH}] Synthetic probe response.",
                    "language": "en",
                    "duration": 2.0,
                    "segments": [{"id": 0, "start": 0.0, "end": 2.0, "text": f"[{SYNTH}] Synthetic probe response."}],
                    "words": [{"word": "Synthetic", "start": 0.0, "end": 0.6}],
                },
            )
        if "stt.speech.microsoft.com" in url_s:
            captured_audio_payloads.append(req.content)
            pa_hdr = json.loads(base64.b64decode(req.headers["Pronunciation-Assessment"]).decode("utf-8"))
            assert "ReferenceText" not in pa_hdr
            return httpx.Response(
                200,
                json={
                    "RecognitionStatus": "Success",
                    "Duration": 20_000_000,
                    "DisplayText": "Synthetic probe",
                    "NBest": [
                        {
                            "PronunciationAssessment": {"AccuracyScore": 80.0, "FluencyScore": 80.0, "PronScore": 80.0},
                            "Words": [
                                {
                                    "Word": "Synthetic",
                                    "Offset": 0,
                                    "Duration": 8_000_000,
                                    "PronunciationAssessment": {"AccuracyScore": 80.0, "ErrorType": "None"},
                                }
                            ],
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected URL: {url_s}")

    report = await live_smoke.execute_bounded_live_smoke(
        cfg,
        verticals=["writing_academic_visual", "speaking_stt_rubric", "speaking_pa_byok"],
        max_requests=7,
        transport=httpx.MockTransport(_mock_handler),
    )
    assert report["probe_kind"] == "adapter_diagnostic"
    assert "adapter" in report["evidence_scope"].lower()
    assert "not_app_e2e" in report["evidence_scope"].lower()
    assert report["vertical_results"]["writing_academic_visual"]["probe_kind"] == "adapter_diagnostic"
    assert report["vertical_results"]["writing_academic_visual"]["stimulus_kind"] == "synthetic_bar_chart_png"
    assert report["vertical_results"]["speaking_stt_rubric"]["probe_kind"] == "adapter_diagnostic"
    assert "not_real_human_speech" in report["vertical_results"]["speaking_stt_rubric"]["audio_stimulus_label"]
    assert report["vertical_results"]["speaking_pa_byok"]["probe_kind"] == "adapter_diagnostic"
    assert "not_real_human_speech" in report["vertical_results"]["speaking_pa_byok"]["audio_stimulus_label"]
    assert "no_byok_vault" in report["vertical_results"]["speaking_pa_byok"]["evidence_scope"]

    # Custom consented --speech-wav is accepted and labeled accordingly
    custom_wav = tmp_path / "consented_sample.wav"
    custom_wav.write_bytes(live_smoke.synthesize_synthetic_speech_probe_wav())
    report_custom = await live_smoke.execute_bounded_live_smoke(
        cfg,
        verticals=["speaking_pa_byok"],
        max_requests=2,
        speech_wav=custom_wav,
        transport=httpx.MockTransport(_mock_handler),
    )
    assert report_custom["vertical_results"]["speaking_pa_byok"]["audio_stimulus_kind"] == "user_provided_consented_wav"


@pytest.mark.integration
def test_c21_ops02_bounded_app_vertical_smoke_runs_real_routes_vault_worker_mock_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # --suite app-smoke + --execute-live MUST be rejected before doing any work
    with pytest.raises(SystemExit) as exc_info:
        live_smoke.main(["--suite", "app-smoke", "--execute-live", "--opt-in-cloud"])
    assert exc_info.value.code != 0

    # --suite app-smoke runs local FastAPI + consent + BYOK vault + worker + persisted DB under MockTransport (0 real calls)
    rc = live_smoke.main(["--suite", "app-smoke"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["probe_kind"] == "app_vertical_smoke"
    assert payload["evidence_scope"] == "local_app_worker_mock_transport_only"
    assert payload["real_provider_calls"] == 0
    assert payload["outbound_requests_sent"] == 0
    assert payload["mock_transport_calls"] >= 2
    assert payload["byok_vault_verified"] is True
    assert payload["job_state"] == "succeeded"
    assert payload["persisted_assessment_id"] is not None
    assert payload["verified_spans_count"] >= 4
    assert payload["ielts_accuracy_status"] == "NOT_MEASURED"
    assert payload["calibration_registry_status"] == "CLOSED"
