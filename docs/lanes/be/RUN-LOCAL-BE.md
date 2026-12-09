# RUN-LOCAL-BE.md — Reproducible Local Backend Runbook (`sw-api-v1` + `sw-api-v2` Campaign 22R-FIX)

## 1. Prerequisites & Loopback Safety Boundaries
- **Runtime**: Python `3.13.x`, `uv`, Docker Desktop (for local PostgreSQL 16; SQLite supported for single-process zero-Docker smoke).
- **Network Binding**: All development services bind strictly to **`127.0.0.1`** (never `0.0.0.0`).
- **Contract Preservation & Pins**:
  - `sw-api-v1` (`packages/contracts/openapi.json`): SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (`50,112` bytes, `10` paths / `10` ops — **100% untouched**).
  - `sw-api-v2` (`packages/contracts/v2/openapi.json`): SHA-256 `23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd` (`34` `/api/v2/*` paths / `43` HTTP operations, `33` examples; `contract-v2.lock` SHA-256 `119b0e686648536716bf4ea97a5ef49e8d9c6e24dbc73880009bc0cbadb9eb3e`).
  - Previous C21 `sw-api-v2` reference: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8` (`33` paths / `39` ops).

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

## 2.1 Local chart evidence runtime

Set the same runtime paths in both the API and SQL worker shells to enable private Academic Task 1 image verification. Keep the two paths unset for the original upload and partial-feedback workflow. Normal no-key execution still defers scoring. The deterministic examiner is only for explicit local fixture testing.

- Install FFmpeg from the distribution's verified package or existing local setup. `ffmpeg -version` should run from the worker shell. The local verifier reads one bounded frame through pipes.
- Supply Tesseract 5.4 or 5.5. On Windows the verified package was [UB Mannheim 5.4.0.20240606](https://github.com/UB-Mannheim/tesseract/releases/tag/v5.4.0.20240606), installer SHA-256 `c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9`. On Ubuntu 26.04 the verified command-line package was `tesseract-ocr=5.5.0-1build1`. See [Tesseract installation](https://tesseract-ocr.github.io/tessdoc/Installation) for package support.
- Place the [English fast model](https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/923915d4ced2a7235221788285785a29c4a42d4a/eng.traineddata) in a separate operator-controlled model directory as `eng.traineddata`. SHA-256 must be `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`. Tesseract and this trained-data project use Apache 2.0. The application performs no downloads.

```powershell
$env:SW_CHART_TESSERACT_PATH = 'C:/local-ocr/tesseract/tesseract.exe'
$env:SW_CHART_TESSDATA_DIR = 'C:/local-ocr/tessdata'
Get-FileHash (Join-Path $env:SW_CHART_TESSDATA_DIR 'eng.traineddata')
& $env:SW_CHART_TESSERACT_PATH --tessdata-dir $env:SW_CHART_TESSDATA_DIR --list-langs
```

On Linux use the installed absolute executable path, typically `/usr/bin/tesseract`, and an absolute model directory. The API capability `writing.task1.private_visual_verification` reports readiness for chart evidence. Check `writing.task1.scoring` separately. Restart the API and worker after replacing dependencies or settings.

Supported intake is readable English-labeled, opaque, single-frame PNG/JPEG/WebP up to 3,072 pixels on either side and at most 4,194,304 pixels for verification. Upload limits still follow the API. Numeric tables need a complete rectangular grid of readable rows and distinct columns. Charts need single-series marks, legible labels, sufficient scale evidence and a matching prompt. Unsupported, unreadable or contradictory visuals can keep partial feedback with TA and overall unavailable. Prompt transcription remains manual (`OCR_AUTO=UNAVAILABLE`). Upgrade through `0008_c22_visual_evidence` before starting the new code.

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

# Apply Alembic migrations through 0008_c22_visual_evidence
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

# Optional custom question bank per-user cap (default 200):
# $env:MAX_CUSTOM_QUESTIONS_PER_USER = "200"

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
# Check v1 and v2 runtime capabilities, OCR_AUTO=UNAVAILABLE, & byte limits
Invoke-RestMethod http://127.0.0.1:8000/api/v1/capabilities | ConvertTo-Json -Depth 5
Invoke-RestMethod http://127.0.0.1:8000/api/v2/capabilities | ConvertTo-Json -Depth 5

# Zero-key end-to-end loopback smoke walkthrough (spawns & cleans up its own temp DB + server)
uv run --project apps/api python -B scripts/dev_smoke.py

# Zero-outbound live-config preflight check (0 external network calls)
uv run --project apps/api python -B scripts/live_smoke.py --dry-run

# Offline unit / contract / MockTransport test suite (includes C22 Custom Practice tests)
uv run --project apps/api pytest -c apps/api/pyproject.toml -m "not postgres"

# PostgreSQL 16 concurrency, SKIP LOCKED, multi-process PID & migration suite (including the 0006 through 0008 downgrade guards)
$env:SW_TEST_POSTGRES_DSN = "postgresql+asyncpg://sw_app:sw_local_change_me_dev@127.0.0.1:55432/scoring_sw_test"
uv run --project apps/api pytest -c apps/api/pyproject.toml -m postgres -v

# Benchmark harness validation (zero inference & deterministic fixture math check)
uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run
```

---

### Custom Practice wire và scoring local

- Với API V2 dùng chung, gửi `X-SW-API-Profile: custom-practice-v1` để sử dụng fields và history Custom Practice. Bỏ header để nhận wire C21. Các route HTTP được liệt kê trong BE-to-FE outbox.
- Trong fixture mode, Writing Academic dùng stimulus trong registry có thể nhận TA. Ảnh upload riêng chưa có nguồn đối chứng cho facts, nên TA và overall ở `null`. Có thể kiểm tra payload và rubric language feedback với dữ liệu synthetic. OCR tự động vẫn unavailable.
- Speaking theo từng câu yêu cầu artifact bind với item và text khi upload. Worker chấm theo snapshot đã được chấp nhận. Các đường part-only C21 tiếp tục dùng trường `part`.
- Sau khi sửa OpenAPI hoặc examples, đồng bộ lock, bundle và TypeScript bằng `uv run --offline --locked --project apps/api python packages/contracts/v2/generate_v2.py`, rồi chạy lại validator V2.
- Rollback qua `0007` hoặc `0008` cần kiểm tra DB online và dừng trước khi mất binding hoặc bằng chứng visual. Xem `MIGRATION-ROLLBACK-POLICY.md`.
## 6. Private Media Paths, Backup/Restore & Clean Teardown
- **Private Media Directory**: Controlled by `PRIVATE_STORAGE_DIR` (default `./storage/private`, gitignored), partitioned into `visual/` (`<= 5 MiB` PNG/JPEG/WebP) and `audio/` (`<= 25 MiB` WAV/Ogg/WebM/FLAC/MP3), owner-checked on every read/delete with outside-DB compensation receipts (`privacy_receipts`) and active-job conflict protection (`409 visual_asset_in_use`).
- **PostgreSQL Backup / Restore (Synthetic/Local)**:
  - Dump: `docker exec sw-local-pg16 pg_dump -U sw_app -Fc scoring_sw > scoring_sw.dump`
  - Restore: `cat scoring_sw.dump | docker exec -i sw-local-pg16 pg_restore -U sw_app -d scoring_sw --clean --if-exists`
- **Teardown Owned Disposable Container**:
  ```powershell
  docker rm -f sw-local-pg16
  ```
