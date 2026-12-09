"""Campaign 21-LQ T01 (`C20-OPS-01`) tests for `scripts/live_smoke.py` CLI mode safety.

Verifies:
1. `--dry-run` and `--execute-live` (including abbreviated `--execute`) are mutually exclusive
   BEFORE loading env files, constructing `Settings`, or dispatching any request (nonzero exit, 0 requests).
2. Default invocation (no mode flags) and explicit `--dry-run` execute zero-outbound preflight (rc=0, 0 requests).
3. Bounded `--execute-live` requires explicit `--opt-in-cloud` (rc=2, 0 requests without it) and only dispatches
   via injected fake/mock transport when external sockets are blocked.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts import live_smoke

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
        raise AssertionError(f"External network sockets are strictly forbidden in T01 tests (attempted {address!r}).")

    def _deny_create_connection(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"External network sockets are strictly forbidden in T01 tests (attempted {args!r}).")

    monkeypatch.setattr(socket, "socketpair", _safe_socketpair)
    monkeypatch.setattr(socket.socket, "connect", _deny_connect)
    monkeypatch.setattr(socket, "create_connection", _deny_create_connection)


def _write_fake_groq_env(tmp_path: Path) -> Path:
    env_file = tmp_path / "c21_t01_fake.env"
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=development",
                "ALLOW_PAID_PROVIDERS=false",
                "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=false",
                "GROQ_API_KEY=gsk_synthetic_t01_never_real",
                "GROQ_FREE_TIER_VERIFIED=true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return env_file


def _mock_groq_task2_transport(dispatched: list[tuple[str, str]]) -> httpx.MockTransport:
    essay = (
        f"[{SYNTH}] Investing in metropolitan rail transit reduces daily traffic congestion "
        "and lowers urban emissions compared with widening radial highways."
    )
    quote = "metropolitan rail transit"
    start = essay.index(quote)
    end = start + len(quote)
    examiner_json = json.dumps(
        {
            "criteria": [
                {"code": "TR", "band": 6.5, "rationale": "Clear stance."},
                {"code": "CC", "band": 6.5, "rationale": "Cohesive flow."},
                {"code": "LR", "band": 6.5, "rationale": "Precise lexis."},
                {"code": "GRA", "band": 6.5, "rationale": "Controlled grammar."},
            ],
            "evidence": [
                {
                    "criterion": code,
                    "start": start,
                    "end": end,
                    "quote": quote,
                    "explanation": "Grounded quote.",
                }
                for code in ("TR", "CC", "LR", "GRA")
            ],
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        dispatched.append((request.method, str(request.url)))
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "usage": {"total_tokens": 180},
                "choices": [{"message": {"content": examiner_json}}],
            },
        )

    return httpx.MockTransport(_handler)


@pytest.mark.unit
@pytest.mark.parametrize(
    "conflicting_argv",
    [
        ["--dry-run", "--execute-live", "--opt-in-cloud", "--max-requests", "2"],
        ["--execute-live", "--dry-run", "--opt-in-cloud", "--max-requests", "2"],
        ["--dry-run", "--execute", "--opt-in-cloud", "--max-requests", "2"],
    ],
)
def test_c21_ops01_dry_run_and_execute_mutually_exclusive_before_settings_or_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    conflicting_argv: list[str],
) -> None:
    env_file = _write_fake_groq_env(tmp_path)
    dispatched: list[tuple[str, str]] = []
    settings_loaded = False
    env_loaded = False

    def _fail_load_env(path: Path | None) -> dict[str, str]:
        nonlocal env_loaded
        env_loaded = True
        raise AssertionError(f"load_optional_env_file must not be called on conflicting flags (got {path})")

    def _fail_build_settings(overrides: dict[str, str] | None = None) -> Any:
        nonlocal settings_loaded
        settings_loaded = True
        raise AssertionError("build_settings_from_env must not be called on conflicting flags")

    orig_execute = live_smoke.execute_bounded_live_smoke

    async def _wrapped_execute(settings: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["transport"] = _mock_groq_task2_transport(dispatched)
        return await orig_execute(settings, **kwargs)

    monkeypatch.setattr(live_smoke, "load_optional_env_file", _fail_load_env)
    monkeypatch.setattr(live_smoke, "build_settings_from_env", _fail_build_settings)
    monkeypatch.setattr(live_smoke, "execute_bounded_live_smoke", _wrapped_execute)

    with pytest.raises(SystemExit) as exc_info:
        live_smoke.main([*conflicting_argv, "--env-file", str(env_file)])

    assert exc_info.value.code != 0
    assert env_loaded is False
    assert settings_loaded is False
    assert dispatched == []


@pytest.mark.unit
def test_c21_ops01_subprocess_conflicting_flags_exit_nonzero_before_missing_env_file(
    tmp_path: Path,
) -> None:
    missing_env = tmp_path / "does_not_exist.env"
    proc = subprocess.run(
        [
            sys.executable,
            str(Path(live_smoke.__file__).resolve()),
            "--dry-run",
            "--execute-live",
            "--opt-in-cloud",
            "--env-file",
            str(missing_env),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "not allowed with argument" in proc.stderr


@pytest.mark.unit
@pytest.mark.parametrize("argv_prefix", [[], ["--dry-run"]])
def test_c21_ops01_default_and_explicit_dry_run_send_zero_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv_prefix: list[str],
) -> None:
    env_file = _write_fake_groq_env(tmp_path)
    dispatched: list[tuple[str, str]] = []

    async def _forbidden_execute(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        dispatched.append(("FORBIDDEN", "execute_bounded_live_smoke"))
        raise AssertionError("execute_bounded_live_smoke must not be called in dry-run mode")

    monkeypatch.setattr(live_smoke, "execute_bounded_live_smoke", _forbidden_execute)

    rc = live_smoke.main([*argv_prefix, "--env-file", str(env_file)])
    assert rc == 0
    assert dispatched == []
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "preflight_zero_outbound"
    assert payload["outbound_requests_sent"] == 0


@pytest.mark.unit
def test_c21_ops01_bounded_mock_execute_requires_opt_in_and_uses_mock_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_file = _write_fake_groq_env(tmp_path)
    dispatched: list[tuple[str, str]] = []
    orig_execute = live_smoke.execute_bounded_live_smoke

    async def _wrapped_execute(settings: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["transport"] = _mock_groq_task2_transport(dispatched)
        return await orig_execute(settings, **kwargs)

    monkeypatch.setattr(live_smoke, "execute_bounded_live_smoke", _wrapped_execute)

    # Without --opt-in-cloud: fail closed (rc=2, 0 requests)
    rc_denied = live_smoke.main(["--execute-live", "--max-requests", "2", "--env-file", str(env_file)])
    assert rc_denied == 2
    assert dispatched == []
    denied_payload = json.loads(capsys.readouterr().out)
    assert denied_payload["error"] == "opt_in_cloud_required"
    assert denied_payload["outbound_requests_sent"] == 0

    # With explicit --execute-live + --opt-in-cloud and mock transport: bounded 1 request
    rc_ok = live_smoke.main(
        [
            "--execute-live",
            "--opt-in-cloud",
            "--verticals",
            "writing_task2",
            "--max-requests",
            "2",
            "--env-file",
            str(env_file),
        ]
    )
    assert rc_ok == 0
    assert len(dispatched) == 1
    ok_payload = json.loads(capsys.readouterr().out)
    assert ok_payload["mode"] == "bounded_live_smoke"
    assert ok_payload["outbound_requests_sent"] == 1
    assert ok_payload["vertical_results"]["writing_task2"]["status"] == "provisional_smoke_ok"
