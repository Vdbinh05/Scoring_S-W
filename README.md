# IELTS AI Lab — Speaking & Writing Assessment Backend (`sw-api-v1`)

Modular monolith backend for **IELTS AI Lab (Scoring S&W)** built with **Python 3.13 (`uv`)**, **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.1 + Alembic**, **PostgreSQL 16**, **Redis 7**, and a transactional outbox worker.

> **Scope & Honesty Posture**:
> - `overall_estimate` is strictly task-scoped (e.g., single Writing Task 2 submission) and is **never** a 4-skill IELTS Overall Band Score.
> - Unassessed or withheld bands are represented as `null` (**never `0`**).
> - Automated scores without a human-calibrated cohort report `quality: "provisional"` (`versions.calibration: null`).
> - Synthetic test and benchmark fixtures carry `"synthetic_input; not an accuracy measurement"` and are never counted as accuracy evidence (`accuracy_status: "not_measured"` when `labeled_human_count == 0`).

---

## 1. Repository Layout (Backend Ownership)

- `packages/contracts/` — Canonical `sw-api-v1` OpenAPI `3.1.0` contract (`openapi.json`), SHA-256 `contract.lock`, 30 validated examples (including `unicode_crlf_submission.json`), `capabilities.md`, and `validate.py`.
- `apps/api/` — FastAPI HTTP layer, Argon2id invitation-only auth, `HttpOnly`/`SameSite=lax` cookie sessions, `X-CSRF-Token` + CORS allowlist, BOLA ownership guards, Alembic migrations (`0001` + `0002`), and `pytest` / Hypothesis / Schemathesis test suites.
- `services/` — Domain modules:
  - `services/scoring/` — Clean-room `sw-rubric-v1`, Okapi BM25 reference retriever (blocking `locked_test`), untrusted-prompt nonce isolation, dual-examiner blind adjudication, Task 1 visual/register guards, `1:2` Writing composite (`sw-rounding-v1`), and Speaking guards.
  - `services/verifier/` — Deterministic 0-based Unicode code-point quote/offset verifier (`end` exclusive, preserving `\r\n`, non-BMP emoji, and Vietnamese NFD combining sequences).
  - `services/providers/` — Real `httpx` adapters (`groq`, `gemini` Dec 2026 allowlist + free-tier privacy gate, `openrouter` `:free` allowlist + `data_collection: "deny"`), circuit breaker, and opt-in test fixture examiner.
  - `services/byok/` — Personal Azure Speech `AES-256-GCM` AEAD vault (`F0`-only, SSRF-blocking allowlist, write-only secrets, key rotation without meter reset, clean disconnect).
  - `services/quota/` — Atomic quota reservation & pre/post-dispatch timeout reconciliation without blind quota refunds.
  - `services/worker/` — Short-transaction outbox worker and stale-lease reaper.
  - `services/benchmark/` — `sw-bench` manifest validator, split-leakage detector, and agreement/QWK metrics CLI.
- `infrastructure/docker-compose.yml` — Loopback-only (`127.0.0.1`) PostgreSQL `16.6-alpine3.21` and Redis `7.4.1-alpine3.21`.
- `datasets/` — JSON schemas and de-identified synthetic fixtures.
- `scripts/dev_smoke.py` — End-to-end zero-key loopback smoke walkthrough.

---

## 2. Loopback Ports & Environment Variable Names

All local services bind strictly to `127.0.0.1` (never `0.0.0.0`):
- API Server (`uvicorn`): `127.0.0.1:8000`
- PostgreSQL 16 (Docker Compose): `127.0.0.1:5432`
- Redis 7 (Docker Compose): `127.0.0.1:6379`

Copy `.env.example` locally if needed (never commit `.env` or secret values). Supported environment variable **names**:
- **Core / Loopback**: `APP_ENV`, `HOST`, `PORT`, `DATABASE_URL`, `REDIS_URL`
- **Session / CSRF / Limits**: `SESSION_COOKIE_NAME`, `PRE_CSRF_COOKIE_NAME`, `SESSION_TTL_SECONDS`, `COOKIE_SECURE`, `CORS_ALLOWED_ORIGINS`, `MAX_BODY_SIZE_BYTES`, `RATE_LIMIT_RPM`, `PRIVATE_STORAGE_DIR`
- **Scoring & Feature Gates**: `CALIBRATION_VERSION`, `ENABLE_DUAL_EXAMINER`, `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER`, `ALLOW_TRAINING_TIER_PROVIDERS`, `ENABLE_CLAUDE_PROVIDER`, `ENABLE_OLLAMA_LOCAL`, `ENABLE_LEARNING_FEATURES`, `ENABLE_PRIVACY_SELF_SERVICE`
- **Provider & BYOK Keys (unset by default)**: `GROQ_API_KEY`, `GROQ_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_TIER`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `CLAUDE_API_KEY`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION`, `BYOK_MASTER_KEY_B64`

---

## 3. End-to-End Local Walkthrough (Windows PowerShell, Zero API Keys Required)

### Quick One-Command Smoke Walkthrough
```powershell
uv sync --project apps/api
uv run --project apps/api python scripts/dev_smoke.py
```

### Step-by-Step Manual Walkthrough (`127.0.0.1:8000`)

1. **Setup & Validate Canonical Contract**:
   ```powershell
   uv sync --project apps/api
   uv run python packages/contracts/validate.py
   ```

2. **Initialize Database & Seed Ephemeral Invitation User**:
   - With Docker running (`docker compose -f infrastructure/docker-compose.yml up -d`), use default PostgreSQL `DATABASE_URL`.
   - Without Docker, point `DATABASE_URL` explicitly at a disposable local SQLite file (note: SQLite is for local HTTP dev only and is never used to claim PostgreSQL row-lock verification):
   ```powershell
   New-Item -ItemType Directory -Force -Path ".\tmp" | Out-Null
   $env:DATABASE_URL = "sqlite+aiosqlite:///./tmp/dev_loopback.db"
   # Optional: set "true" to score offline via deterministic fixture examiner; leave "false" to observe honest `deferred: missing_credentials`
   $env:ENABLE_DETERMINISTIC_FIXTURE_EXAMINER = "true"

   uv run --project apps/api alembic upgrade head
   uv run --project apps/api seed-dev-users
   ```

3. **Start Loopback API & Worker**:
   ```powershell
   # Terminal 1 — Loopback HTTP API
   $apiProc = Start-Process -FilePath "uv" -ArgumentList @("run","--project","apps/api","uvicorn","app.main:app","--host","127.0.0.1","--port","8000") -PassThru -NoNewWindow
   ```

4. **Submit Writing Task 2 -> Drain Worker -> Poll -> Read Assessment -> Submit Dispute**:
   - Call `GET http://127.0.0.1:8000/api/v1/auth/csrf` -> `POST /api/v1/auth/login` with `X-CSRF-Token` and ephemeral credentials printed by `seed-dev-users`.
   - Call `POST /api/v1/submissions` (`Idempotency-Key` + `X-CSRF-Token`), then `POST /api/v1/assessments`.
   - Drain queued jobs once:
     ```powershell
     uv run --project apps/api python -m app.worker --once
     ```
   - Poll `GET /api/v1/jobs/{job_id}` (`succeeded` with fixture examiner, or `deferred` with `reason_code: "missing_credentials"` when zero providers are enabled), read `GET /api/v1/assessments/{assessment_id}`, and submit a learner dispute via `POST /api/v1/assessments/{assessment_id}/disputes`.

5. **Run Benchmark Manifest Validation, Dry-Run (`0` Inference Calls), & Deterministic Fixture Simulation**:
   ```powershell
   uv run --project apps/api sw-bench validate-manifest datasets/synthetic/task2_benchmark_manifest.json
   uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run
   uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --allow-fixture-examiner --no-cache --output-json .\tmp\bench-fixture.json --output-md .\tmp\bench-fixture.md
   ```

6. **Clean Project-Only Stop**:
   ```powershell
   if ($apiProc -and -not $apiProc.HasExited) { Stop-Process -Id $apiProc.Id }
   # If Docker Compose was started:
   # docker compose -f infrastructure/docker-compose.yml down
   ```

---

## 4. Quality Gates & Test Commands

```powershell
# Lint all backend & contract Python code
uv run --project apps/api ruff check apps/api services packages/contracts scripts

# Verify offline PostgreSQL 16 DDL generation (migrations 0001 + 0002)
uv run --project apps/api alembic upgrade head --sql

# Run full unit, contract, Hypothesis property, security/BOLA, BYOK/quota, and Schemathesis suites
uv run --project apps/api pytest -v
```
