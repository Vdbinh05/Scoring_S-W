"""Cross-platform local loopback smoke walkthrough (`scripts/dev_smoke.py`).

Works on Windows PowerShell, macOS, and Linux with ZERO external cloud API keys and without Docker:
1. Runs Alembic `upgrade head` (`0001` + `0002`) against a disposable temporary SQLite database.
2. Seeds ephemeral Argon2id dev accounts via `seed-dev-users`.
3. Starts loopback `uvicorn` (`127.0.0.1:<port>`), exercises:
   - Phase A (Zero-Key Default Mode): `capabilities` -> `submit` -> `assess` -> `worker --once` -> `deferred (missing_credentials)`.
   - Phase B (Opt-in Fixture Mode): `submit` -> `assess` -> `worker --once` -> `poll job succeeded` -> `read assessment` -> `submit dispute` (immutable score).
4. Runs `sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run` -> `accuracy_status == "not_measured"`.
5. Terminates ONLY the child `uvicorn` process it spawned and removes its temporary workspace directory cleanly.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"


def _pick_free_loopback_port(preferred_start: int | None = None) -> int:
    if preferred_start is not None:
        for candidate in range(preferred_start, preferred_start + 50):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind(("127.0.0.1", candidate))
                    return candidate
                except OSError:
                    continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(base_url: str, timeout_s: float = 12.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/api/v1/capabilities", timeout=1.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Loopback API server at {base_url} did not become ready within {timeout_s}s.")


def _stop_process_cleanly(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3.0)


def _base_clean_env(db_url: str, *, enable_fixture: bool) -> dict[str, str]:
    env = os.environ.copy()
    # Ensure zero cloud keys interfere with deterministic smoke verification
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "CLAUDE_API_KEY", "AZURE_SPEECH_KEY"):
        env.pop(k, None)
    env["DATABASE_URL"] = db_url
    env["HOST"] = "127.0.0.1"
    env["COOKIE_SECURE"] = "false"
    env["ENABLE_DETERMINISTIC_FIXTURE_EXAMINER"] = "true" if enable_fixture else "false"
    return env


def run_smoke(port: int | None = None) -> dict[str, object]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="sw_dev_smoke_"))
    db_path = tmp_dir / "smoke.db"
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    py_exe = sys.executable

    server_proc: subprocess.Popen[bytes] | None = None
    try:
        env_zero = _base_clean_env(db_url, enable_fixture=False)

        # 1. Run Alembic migrations (`0001` + `0002`)
        subprocess.run(
            [py_exe, "-m", "alembic", "upgrade", "head"],
            cwd=str(REPO_ROOT),
            env=env_zero,
            check=True,
            capture_output=True,
        )

        # 2. Seed ephemeral dev users
        seed_res = subprocess.run(
            [py_exe, "-m", "app.cli"],
            cwd=str(REPO_ROOT / "apps" / "api"),
            env=env_zero,
            check=True,
            capture_output=True,
            text=True,
        )
        accounts = json.loads(seed_res.stdout)["ephemeral_dev_accounts"]
        learner = next(a for a in accounts if a["email"] == "learner1@example.invalid")

        # 3. Phase A — Zero-key honest deferral walkthrough
        port_a = port or _pick_free_loopback_port()
        base_a = f"http://127.0.0.1:{port_a}"
        server_proc = subprocess.Popen(
            [py_exe, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port_a)],
            cwd=str(REPO_ROOT / "apps" / "api"),
            env=env_zero,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_server(base_a)

        with httpx.Client(base_url=base_a, timeout=10.0) as client:
            cap_zero = client.get("/api/v1/capabilities").json()
            t2_zero = next(f for f in cap_zero["features"] if f["id"] == "writing.task2.scoring")
            assert t2_zero["status"] == "unavailable", t2_zero

            pre_csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            login = client.post(
                "/api/v1/auth/login",
                headers={"X-CSRF-Token": pre_csrf},
                json={"email": learner["email"], "password": learner["password"]},
            )
            assert login.status_code == 200, login.text
            csrf = login.json()["csrf_token"]

            sub_a = client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "smoke-zero-sub-1"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": "[synthetic_input; not an accuracy measurement] Public transit vs highway expansion.",
                    "answer": "[synthetic_input; not an accuracy measurement] Investing in public transit reduces urban congestion.",
                    "consent": {"cloud_text": False},
                },
            )
            assert sub_a.status_code == 201, sub_a.text
            ass_a = client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "smoke-zero-ass-1"},
                json={"submission_id": sub_a.json()["submission_id"]},
            )
            assert ass_a.status_code == 202, ass_a.text

            subprocess.run(
                [py_exe, "-m", "app.worker", "--once"],
                cwd=str(REPO_ROOT / "apps" / "api"),
                env=env_zero,
                check=True,
                capture_output=True,
            )
            job_a = client.get(f"/api/v1/jobs/{ass_a.json()['job_id']}").json()
            assert job_a["state"] == "deferred" and job_a["reason_code"] == "missing_credentials", job_a

        _stop_process_cleanly(server_proc)
        server_proc = None

        # 4. Phase B — Opt-in deterministic fixture full E2E (`submit -> poll -> result -> dispute`)
        env_fix = _base_clean_env(db_url, enable_fixture=True)
        port_b = _pick_free_loopback_port(port_a + 1 if port is not None else None)
        base_b = f"http://127.0.0.1:{port_b}"
        server_proc = subprocess.Popen(
            [py_exe, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port_b)],
            cwd=str(REPO_ROOT / "apps" / "api"),
            env=env_fix,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_server(base_b)

        with httpx.Client(base_url=base_b, timeout=10.0) as client:
            pre_csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            login = client.post(
                "/api/v1/auth/login",
                headers={"X-CSRF-Token": pre_csrf},
                json={"email": learner["email"], "password": learner["password"]},
            )
            csrf = login.json()["csrf_token"]

            essay_text = (
                "Note: synthetic_input; not an accuracy measurement.\r\n"
                "Dedicated metro and bus rapid transit lines reduce commuter delays 🌍 and improve air quality across growing cities."
            )
            sub_b = client.post(
                "/api/v1/submissions",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "smoke-fix-sub-1"},
                json={
                    "skill": "writing",
                    "task": "task2",
                    "mode": "daily",
                    "prompt": "[synthetic_input; not an accuracy measurement] Public transit vs highway expansion.",
                    "answer": essay_text,
                    "consent": {"cloud_text": False},
                    "locale": "vi",
                },
            )
            assert sub_b.status_code == 201, sub_b.text
            ass_b = client.post(
                "/api/v1/assessments",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "smoke-fix-ass-1"},
                json={"submission_id": sub_b.json()["submission_id"]},
            )
            assert ass_b.status_code == 202, ass_b.text

            subprocess.run(
                [py_exe, "-m", "app.worker", "--once"],
                cwd=str(REPO_ROOT / "apps" / "api"),
                env=env_fix,
                check=True,
                capture_output=True,
            )
            job_b = client.get(f"/api/v1/jobs/{ass_b.json()['job_id']}").json()
            assert job_b["state"] == "succeeded", job_b

            result_b = client.get(f"/api/v1/assessments/{ass_b.json()['assessment_id']}").json()
            assert result_b["quality"] == "provisional"
            for ev in result_b["evidence"]:
                assert essay_text[ev["start"] : ev["end"]] == ev["quote"]

            dispute = client.post(
                f"/api/v1/assessments/{ass_b.json()['assessment_id']}/disputes",
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": "smoke-fix-disp-1"},
                json={
                    "criterion": "TR",
                    "reason": "smoke_dispute_check",
                    "description": "[synthetic_input; not an accuracy measurement] Verifying dispute receipt.",
                    "reference_kind": "self_report",
                    "reported_band": 7.5,
                },
            )
            assert dispute.status_code == 201 and dispute.json()["status"] == "new", dispute.text
            after_disp = client.get(f"/api/v1/assessments/{ass_b.json()['assessment_id']}").json()
            assert after_disp["overall_estimate"] == result_b["overall_estimate"]

        _stop_process_cleanly(server_proc)
        server_proc = None

        # 5. Benchmark dry-run (`0` inference calls, `not_measured`)
        bench_proc = subprocess.run(
            [py_exe, str(REPO_ROOT / "services" / "benchmark" / "cli.py"), "run", str(MANIFEST_PATH), "--dry-run"],
            cwd=str(REPO_ROOT),
            env=env_zero,
            check=True,
            capture_output=True,
            text=True,
        )
        bench_out = json.loads(bench_proc.stdout)
        assert bench_out["accuracy_status"] == "not_measured"
        assert bench_out["counts"]["scored_count"] == 0

        return {
            "status": "PASS",
            "zero_key_deferred_verified": True,
            "fixture_e2e_and_dispute_verified": True,
            "benchmark_dry_run_status": bench_out["accuracy_status"],
            "clean_project_only_stop": True,
        }
    finally:
        _stop_process_cleanly(server_proc)
        time.sleep(0.15)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local loopback smoke walkthrough for IELTS AI Lab.")
    parser.add_argument("--port", type=int, default=None, help="Optional loopback port for Phase A.")
    args = parser.parse_args()
    summary = run_smoke(port=args.port)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
