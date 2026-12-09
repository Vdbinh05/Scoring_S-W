# RUN-LOCAL-BE.md — Reproducible Local Backend Runbook (`sw-api-v1` + `sw-api-v2`)

## 1. Prerequisites & Loopback Safety Boundaries
- **Runtime**: Python `3.13.x`, `uv`, Docker Desktop (for local PostgreSQL 16; SQLite supported for single-process zero-Docker smoke).
- **Network Binding**: All development services bind strictly to **`127.0.0.1`** (never `0.0.0.0`).
- **Contract Preservation**:
  - `sw-api-v1` (`packages/contracts/openapi.json`): SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (`50,112` bytes, untouched).
  - `sw-api-v2` (`packages/contracts/v2/openapi.json`): SHA-256 `2b653a4914ae7cbfbd1bd957fff9e31336cc29afd5085c0cbdc0f2c5a51e28f1` (`33` `/api/v2/*` paths).

---

## 2. Install Locked Dependencies & Validate Contracts
From the backend repository root (on Windows PowerShell 5.1+):

```powershell
# 1. Sync locked Python 3.13 dependencies
uv sync --locked --project apps/api

# 2. Validate locked sw-api-v1 and sw-api-v2 contracts & examples
uv run --project apps/api python -B packages/contracts/validate.py
uv run --project apps/api python -B packages/contracts/v2/validate_v2.py

# 3. Run Ruff lint check
uv run --project apps/api ruff check apps/api services packages/contracts scripts
```

---

## 3. Start Local PostgreSQL 16 (Loopback Only) & Run Migrations
You can either use `infrastructure/docker-compose.dev.yml` or start an isolated disposable PostgreSQL 16 container on a loopback port:

```powershell
# Option A: Disposable loopback PostgreSQL 16 container on 127.0.0.1:55432
docker run -d --name sw-local-pg16 `
  -p 127.0.0.1:55432:5432 `
  -e POSTGRES_USER=sw_app `
  -e POSTGRES_PASSWORD=sw_local_change_me_dev `
  -e POSTGRES_DB=scoring_sw `
  --tmpfs /var/lib/postgresql/data:rw,size=512m `
  postgres:16-alpine

$env:DATABASE_URL = "postgresql+asyncpg://sw_app:sw_local_change_me_dev@127.0.0.1:55432/scoring_sw"

# Apply Alembic migrations (0001 -> 0005_sw_api_v2_verticals)
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head

# Seed ephemeral invitation development accounts (development/test only; prints random passwords once)
uv run --project apps/api seed-dev-users
```

---

## 4. Launch Loopback API Server & Continuous SQL Outbox Worker
Open two PowerShell terminals with the same `DATABASE_URL`:

### Terminal 1 — FastAPI HTTP Server (`127.0.0.1:8000`)
```powershell
# Optional for zero-key local development with deterministic synthetic fixtures:
$env:ENABLE_DETERMINISTIC_FIXTURE_EXAMINER = "true"
$env:ENABLE_WRITING_TASK1_LOCAL_VERTICAL = "true"
$env:ENABLE_PRIVACY_SELF_SERVICE = "true"

# Optional 32-byte base64 master key (outside DB) to exercise Personal Azure Speech F0 BYOK vault locally:
$env:BYOK_MASTER_KEY_B64 = (uv run --project apps/api python -B -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())")

uv run --project apps/api uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Terminal 2 — Continuous SQL Polling Assessment Worker
> **Important**: Always run the continuous polling worker (without `--once`) during multi-job UI/API sessions so newly queued jobs, deferred retries, and stale-lease reconciliations execute automatically.
```powershell
uv run --project apps/api python -B -m app.worker --poll-seconds 0.5
```

*(For one-shot queue draining or waking parked `missing_credentials` jobs after adding API keys, use `python -B -m app.worker --release-config-holds --once`.)*

---

## 5. Health, Capabilities & Local Smoke Verification Commands
```powershell
# Check v1 and v2 runtime capabilities & byte limits
Invoke-RestMethod http://127.0.0.1:8000/api/v1/capabilities | ConvertTo-Json -Depth 5
Invoke-RestMethod http://127.0.0.1:8000/api/v2/capabilities | ConvertTo-Json -Depth 5

# Zero-key end-to-end loopback smoke walkthrough (spawns & cleans up its own temp DB + server)
uv run --project apps/api python -B scripts/dev_smoke.py

# Zero-outbound live-config preflight check (0 external network calls)
uv run --project apps/api python -B scripts/live_smoke.py --dry-run

# Offline unit / contract / MockTransport test suite
uv run --project apps/api pytest -m "not postgres"

# PostgreSQL 16 concurrency, SKIP LOCKED, multi-process PID & migration suite
$env:SW_TEST_POSTGRES_DSN = $env:DATABASE_URL
uv run --project apps/api pytest -m postgres -v

# Benchmark harness validation (zero inference & deterministic fixture math check)
uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run
uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json `
  --allow-fixture-examiner --no-cache `
  --output-json ./storage/bench-summary.json --output-md ./storage/bench-report.md
```

---

## 6. Private Media Paths, Backup/Restore & Clean Teardown
- **Private Media Directory**: Controlled by `PRIVATE_STORAGE_DIR` (default `./storage/private`, gitignored), partitioned into `visual/` (`<= 5 MiB` PNG/JPEG/WebP) and `audio/` (`<= 25 MiB` WAV/Ogg/WebM/FLAC/MP3), owner-checked on every read/delete with outside-DB compensation receipts (`privacy_receipts`).
- **PostgreSQL Backup / Restore (Synthetic/Local)**:
  - Dump: `docker exec sw-local-pg16 pg_dump -U sw_app -Fc scoring_sw > scoring_sw.dump`
  - Restore: `cat scoring_sw.dump | docker exec -i sw-local-pg16 pg_restore -U sw_app -d scoring_sw --clean --if-exists`
- **Teardown Owned Disposable Container**:
  ```powershell
  docker rm -f sw-local-pg16
  ```
