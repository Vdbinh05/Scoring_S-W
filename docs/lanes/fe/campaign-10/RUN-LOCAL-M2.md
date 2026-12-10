# RUN-LOCAL-M2 — Machine 2 Local Runbook & Runtime Ledger (`IELTS AI Lab`)

- **Campaign / Machine**: Campaign 10 on Machine 2 (Windows PowerShell 5.1)
- **Generated At**: `2026-12-08T06:08:30+07:00`
- **Current Runtime State**: **STOPPED** (`E:\Scoring_S&W\m2-campaign-10\runtime\pids.json` `"status": "stopped"`, `be_fastapi` PID `29240`, `be_worker` PID `8548`, and `fe_nextjs` PID `29328` all `terminated: true`; `0` active listeners on ports `3210..3345`, `13100`, `18080`, `18089`).
- **Safety & Governance Rules**:
  - **Double-Quote Every Path**: Because `E:\Scoring_S&W` contains `&`, ALWAYS wrap every path in double quotes (`"E:\Scoring_S&W\..."`) in Windows PowerShell 5.1!
  - **PowerShell 5.1 Chaining**: Never use `&&` or `||`; use `;` and check `$LASTEXITCODE`.
  - **Node Invocation**: Windows `ExecutionPolicy` blocks bare `npm.ps1` / `npx.ps1`. Invoke binaries directly via `node ./node_modules/...` (or `npm.cmd` / `npx.cmd` when managing packages).
  - **Immutable BE & Zero Cloud Keys**: Never modify or write bytecode/files inside `E:\Scoring_S&W\m2-campaign-10\be`. Always set `$env:PYTHONDONTWRITEBYTECODE = "1"`, keep SQLite DBs/storage/logs inside `E:\Scoring_S&W\m2-campaign-10\runtime`, and unset cloud API key variables. Never probe `ws.itupd.io.vn`.

---

## 1. Machine-2 Workspace Layout & Verified Versions

### 1.1 Absolute Checkout & Runtime Paths

| Role | Absolute Path on Machine 2 | Ref / Notes |
| --- | --- | --- |
| **Campaign Root** | `E:\Scoring_S&W\m2-campaign-10` | Dedicated isolated Campaign 10 workspace |
| **Parent Checkout (Untouched)** | `E:\Scoring_S&W` | Preserved untouched at `66b1d0ed8f54ddd0c28c9f137d048405121de398` (never edit!) |
| **Writable FE Repo** | `E:\Scoring_S&W\m2-campaign-10\fe` | Branch `fix/m2-fe-overnight` off `de5823f091deb5ad6ffd92f0f0aee21b590334aa` (`core.autocrlf=false`) |
| **FE Web App Directory** | `E:\Scoring_S&W\m2-campaign-10\fe\apps\web` | Next.js 15 App Router frontend |
| **Immutable BE Repo** | `E:\Scoring_S&W\m2-campaign-10\be` | Detached `HEAD` @ `5612d57169c0f65871a35ed79d80968bd81824f3` (`0` edits/untracked files) |
| **Disposable BE Python Venv** | `E:\Scoring_S&W\m2-campaign-10\runtime\.venv\Scripts\python.exe` | Isolated Python 3.13 virtualenv outside `be/` |
| **Disposable SQLite Directory** | `E:\Scoring_S&W\m2-campaign-10\runtime\sqlite` | e.g., `phase3c_live.db` (forward slashes in `sqlite+aiosqlite:///E:/Scoring_S&W/...`) |
| **Disposable Private Storage** | `E:\Scoring_S&W\m2-campaign-10\runtime\storage` | Local BE storage directory outside `be/` |
| **Runtime Logs & PID Ledger** | `E:\Scoring_S&W\m2-campaign-10\runtime\logs`, `E:\Scoring_S&W\m2-campaign-10\runtime\pids.json` | Campaign-owned process logs & PID ownership tracker |
| **Evidence & Handoff Outputs** | `E:\Scoring_S&W\m2-campaign-10\evidence`, `E:\Scoring_S&W\m2-campaign-10\handoff` | Test logs, screenshots, reports, and `fe-v3-from-de5823f.patch` |

### 1.2 Verified Toolchain & Locked Package Versions

| Tool / Dependency | Verified Version |
| --- | --- |
| Git | `git version 2.56.1.windows.1` |
| Node.js | `v22.23.5` |
| Python (disposable `runtime\.venv`) | `Python 3.13.7` |
| Next.js / React / React DOM | `15.3.9` / `19.1.0` / `19.1.0` |
| TypeScript / Vitest | `5.8.3` / `3.1.3` |
| `@playwright/test` / `@axe-core/playwright` | `1.65.2` / `4.10.2` (Chromium headless + fake media stream devices) |

---

## 2. Environment Variable Names (Zero Secret Values)

### 2.1 Cloud Provider Credential Variables (MUST BE EXPLICITLY UNSET FOR LOCAL LOOPBACK)
- `GROQ_API_KEY` *(unset)*
- `GEMINI_API_KEY` *(unset)*
- `OPENROUTER_API_KEY` *(unset)*
- `AZURE_SPEECH_KEY` *(unset)*
- `BYOK_MASTER_KEY_B64` *(unset)*
- `CLAUDE_API_KEY` *(unset)*

### 2.2 Backend (`be/apps/api`) & Worker Runtime Variable Names
- `PYTHONDONTWRITEBYTECODE` (`"1"` — mandatory so Python writes zero `.pyc` files into `be/`)
- `PYTHONPATH` (`"E:\Scoring_S&W\m2-campaign-10\be\apps\api;E:\Scoring_S&W\m2-campaign-10\be"`)
- `TEMP` / `TMP` (`"E:\Scoring_S&W\m2-campaign-10\runtime\tmp"`)
- `APP_ENV` (`"development"` — permits local invitation user seeding)
- `HOST` (`"127.0.0.1"` — loopback-only bind)
- `PORT` (`"18080"` — verified free loopback API port)
- `DATABASE_URL` (`"sqlite+aiosqlite:///E:/Scoring_S&W/m2-campaign-10/runtime/sqlite/local_dev.db"` — note forward slashes after `///`)
- `PRIVATE_STORAGE_DIR` (`"E:\Scoring_S&W\m2-campaign-10\runtime\storage\local_dev"`)
- `CORS_ALLOWED_ORIGINS` (`"http://127.0.0.1:13100"`)
- `COOKIE_SECURE` (`"false"` — HTTP loopback cookie transport)
- `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER` (`"true"` — enables deterministic local Task 2 fixture examiner without cloud LLM inference)
- `ENABLE_DUAL_EXAMINER` (`"false"`)

### 2.3 Frontend (`fe/apps/web`) Runtime & Test Variable Names
- `NEXT_PUBLIC_API_MODE` (`"live"` for real BE or HTTP-stub loopback; `"fixture"` for standalone in-browser `StatefulFixtureEngine`)
- `NEXT_PUBLIC_API_BASE_URL` (`""` — leave empty so the browser uses same-origin relative `/api/v1/*` rewrites and embeds zero loopback ports in `.next/static`)
- `SW_API_UPSTREAM_ORIGIN` (`"http://127.0.0.1:18080"` — server-side Next.js `/api/v1/:path*` rewrite target)
- `NEXT_DIST_DIR` (`".next-local-m2"` — optional custom Next build/dev directory)
- `PW_FIXTURE_PORT` / `PW_STUB_PORT` (`"3320"` / `"3321"` — loopback ports for Playwright suites)

---

## 3. Dependency & Import Origin Verification

Dependencies are already installed in `E:\Scoring_S&W\m2-campaign-10\fe\apps\web\node_modules` (from `package-lock.json`) and `E:\Scoring_S&W\m2-campaign-10\runtime\.venv` (from BE `uv.lock` requirements). To re-verify offline/locked state without mutating lockfiles:

```powershell
# 1. Verify FE locked node_modules & contract/lint health
Push-Location -LiteralPath "E:\Scoring_S&W\m2-campaign-10\fe\apps\web"
node ./scripts/lint-check.mjs
if ($LASTEXITCODE -ne 0) { throw "FE lint-check failed" }
Pop-Location

# 2. If recreating FE node_modules from lockfile (offline-first):
# Push-Location -LiteralPath "E:\Scoring_S&W\m2-campaign-10\fe\apps\web"
# npm.cmd ci --prefer-offline --no-audit --no-fund
# Pop-Location

# 3. Verify BE imports resolve strictly inside E:\Scoring_S&W\m2-campaign-10\be (zero bytecode)
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = "E:\Scoring_S&W\m2-campaign-10\be\apps\api;E:\Scoring_S&W\m2-campaign-10\be"
& "E:\Scoring_S&W\m2-campaign-10\runtime\.venv\Scripts\python.exe" -B -c "import app.main, services.worker.runner; print(app.main.__file__); print(services.worker.runner.__file__)"
```

---

## 4. Disposable SQLite Migration & Ephemeral Synthetic User Seeding

- **Zero Hardcoded Passwords**: `python.exe -B -m app.cli` (`seed-dev-users`) generates fresh cryptographically random Argon2id passwords and invitation codes at runtime (`learner1@example.invalid`, `learner2@example.invalid`, `admin@example.invalid`) only when `APP_ENV` is in `{"development", "dev", "test", "review"}`. Never commit generated credentials JSON to Git.
- **Mandatory Synthetic Tag**: Any manual or automated test essay/transcript submitted to the local stack MUST include the literal string `synthetic_input; not an accuracy measurement`.

```powershell
$ErrorActionPreference = "Stop"
Remove-Item Env:GROQ_API_KEY, Env:GEMINI_API_KEY, Env:OPENROUTER_API_KEY, Env:AZURE_SPEECH_KEY, Env:BYOK_MASTER_KEY_B64, Env:CLAUDE_API_KEY -ErrorAction SilentlyContinue

New-Item -ItemType Directory -Force -Path "E:\Scoring_S&W\m2-campaign-10\runtime\sqlite", "E:\Scoring_S&W\m2-campaign-10\runtime\storage\local_dev", "E:\Scoring_S&W\m2-campaign-10\runtime\logs", "E:\Scoring_S&W\m2-campaign-10\runtime\tmp" | Out-Null

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = "E:\Scoring_S&W\m2-campaign-10\be\apps\api;E:\Scoring_S&W\m2-campaign-10\be"
$env:TEMP = "E:\Scoring_S&W\m2-campaign-10\runtime\tmp"
$env:TMP = "E:\Scoring_S&W\m2-campaign-10\runtime\tmp"
$env:APP_ENV = "development"
$env:DATABASE_URL = "sqlite+aiosqlite:///E:/Scoring_S&W/m2-campaign-10/runtime/sqlite/local_dev.db"

# Apply Alembic migrations 0001 -> 0002 -> 0003
& "E:\Scoring_S&W\m2-campaign-10\runtime\.venv\Scripts\python.exe" -B -m alembic -c "E:\Scoring_S&W\m2-campaign-10\be\alembic.ini" upgrade head
if ($LASTEXITCODE -ne 0) { throw "Alembic upgrade failed" }

# Provision ephemeral invitation dev accounts into runtime (outside repo; never commit!)
& "E:\Scoring_S&W\m2-campaign-10\runtime\.venv\Scripts\python.exe" -B -m app.cli | Set-Content -LiteralPath "E:\Scoring_S&W\m2-campaign-10\runtime\local-dev-accounts.json" -Encoding UTF8
```

---

## 5. Starting & Stopping the 3-Process Local Loopback Stack (With Strict PID Ownership)

### 5.1 Verified Loopback Ports & Readiness Endpoints
- **FastAPI Upstream (`be_fastapi`)**: `http://127.0.0.1:18080`
  - Readiness endpoint: `GET http://127.0.0.1:18080/api/v1/capabilities`
- **Continuous SQLite Outbox Worker (`be_worker`)**: `python.exe -B -m app.worker --poll-seconds 0.25` (must stay polling continuously — do **not** run `--once` before a job exists)
- **Next.js Frontend & Same-Origin Proxy (`fe_nextjs`)**: `http://127.0.0.1:13100`
  - Proxied API readiness check: `GET http://127.0.0.1:13100/api/v1/capabilities`
  - Learner Overview / Sign-In UI: `http://127.0.0.1:13100/`
  - Verified Writing Task 2 Desk: `http://127.0.0.1:13100/writing/task2`

### 5.2 Start Script (Records Campaign-Owned PIDs in `runtime\pids.json`)

```powershell
$ErrorActionPreference = "Stop"
Remove-Item Env:GROQ_API_KEY, Env:GEMINI_API_KEY, Env:OPENROUTER_API_KEY, Env:AZURE_SPEECH_KEY, Env:BYOK_MASTER_KEY_B64, Env:CLAUDE_API_KEY -ErrorAction SilentlyContinue

$pyExe = "E:\Scoring_S&W\m2-campaign-10\runtime\.venv\Scripts\python.exe"
$beApiDir = "E:\Scoring_S&W\m2-campaign-10\be\apps\api"
$feWebDir = "E:\Scoring_S&W\m2-campaign-10\fe\apps\web"
$logDir = "E:\Scoring_S&W\m2-campaign-10\runtime\logs"
$pidFile = "E:\Scoring_S&W\m2-campaign-10\runtime\pids.json"

# Snapshot tsconfig.json bytes before starting Next dev (Next appends custom NEXT_DIST_DIR types)
Copy-Item -LiteralPath "$feWebDir\tsconfig.json" -Destination "E:\Scoring_S&W\m2-campaign-10\runtime\tsconfig.before-local.json" -Force

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = "E:\Scoring_S&W\m2-campaign-10\be\apps\api;E:\Scoring_S&W\m2-campaign-10\be"
$env:TEMP = "E:\Scoring_S&W\m2-campaign-10\runtime\tmp"
$env:TMP = "E:\Scoring_S&W\m2-campaign-10\runtime\tmp"
$env:APP_ENV = "development"
$env:HOST = "127.0.0.1"
$env:PORT = "18080"
$env:DATABASE_URL = "sqlite+aiosqlite:///E:/Scoring_S&W/m2-campaign-10/runtime/sqlite/local_dev.db"
$env:PRIVATE_STORAGE_DIR = "E:\Scoring_S&W\m2-campaign-10\runtime\storage\local_dev"
$env:CORS_ALLOWED_ORIGINS = "http://127.0.0.1:13100"
$env:COOKIE_SECURE = "false"
$env:ENABLE_DETERMINISTIC_FIXTURE_EXAMINER = "true"
$env:ENABLE_DUAL_EXAMINER = "false"

$beProc = Start-Process -FilePath $pyExe -ArgumentList @("-B", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18080") -WorkingDirectory $beApiDir -PassThru -WindowStyle Hidden -RedirectStandardOutput "$logDir\local-be.out.log" -RedirectStandardError "$logDir\local-be.err.log"

$workerProc = Start-Process -FilePath $pyExe -ArgumentList @("-B", "-m", "app.worker", "--poll-seconds", "0.25") -WorkingDirectory $beApiDir -PassThru -WindowStyle Hidden -RedirectStandardOutput "$logDir\local-worker.out.log" -RedirectStandardError "$logDir\local-worker.err.log"

$env:NEXT_PUBLIC_API_MODE = "live"
$env:NEXT_PUBLIC_API_BASE_URL = ""
$env:SW_API_UPSTREAM_ORIGIN = "http://127.0.0.1:18080"
$env:NEXT_DIST_DIR = ".next-local-m2"

$feProc = Start-Process -FilePath "node" -ArgumentList @("./node_modules/next/dist/bin/next", "dev", "-H", "127.0.0.1", "-p", "13100") -WorkingDirectory $feWebDir -PassThru -WindowStyle Hidden -RedirectStandardOutput "$logDir\local-fe.out.log" -RedirectStandardError "$logDir\local-fe.err.log"

@{
  campaign = "10-M2-FE-OVERNIGHT"
  phase = "manual-local-m2-run"
  status = "running"
  recorded_at = (Get-Date).ToUniversalTime().ToString("o")
  processes = @{
    be_fastapi = @{ pid = $beProc.Id; host = "127.0.0.1"; port = 18080; terminated = $false }
    be_worker  = @{ pid = $workerProc.Id; terminated = $false }
    fe_nextjs  = @{ pid = $feProc.Id; host = "127.0.0.1"; port = 13100; dist_dir = ".next-local-m2"; terminated = $false }
  }
} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $pidFile -Encoding UTF8

# Verify documented readiness endpoint via both direct FastAPI and Next same-origin proxy
Start-Sleep -Seconds 4
Invoke-RestMethod -Uri "http://127.0.0.1:18080/api/v1/capabilities" -Method Get | Out-Null
Invoke-RestMethod -Uri "http://127.0.0.1:13100/api/v1/capabilities" -Method Get | Out-Null
Write-Output "READY: http://127.0.0.1:13100 (PIDs: BE=$($beProc.Id), Worker=$($workerProc.Id), FE=$($feProc.Id))"
```

### 5.3 Stop & Cleanup Script (Terminates ONLY Owned PIDs in `runtime\pids.json`)

> **Important**: Never run blanket `Stop-Process -Name node` or `Stop-Process -Name python` on Machine 2! Always stop strictly the PIDs recorded in `E:\Scoring_S&W\m2-campaign-10\runtime\pids.json`.

```powershell
$pidFile = "E:\Scoring_S&W\m2-campaign-10\runtime\pids.json"
if (Test-Path -LiteralPath $pidFile) {
  $ledger = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
  foreach ($key in @("fe_nextjs", "be_worker", "be_fastapi")) {
    $entry = $ledger.processes.$key
    if ($null -ne $entry -and $entry.pid) {
      $proc = Get-Process -Id ([int]$entry.pid) -ErrorAction SilentlyContinue
      if ($null -ne $proc) {
        & taskkill.exe /PID ([int]$entry.pid) /T /F | Out-Null
      }
      $entry.terminated = $true
    }
  }
  $ledger.status = "stopped"
  $ledger | Add-Member -NotePropertyName "stopped_at" -NotePropertyValue ((Get-Date).ToUniversalTime().ToString("o")) -Force
  $ledger | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $pidFile -Encoding UTF8
}

# Restore tsconfig.json if Next dev modified .next-local-m2/types
$tsBackup = "E:\Scoring_S&W\m2-campaign-10\runtime\tsconfig.before-local.json"
if (Test-Path -LiteralPath $tsBackup) {
  [System.IO.File]::WriteAllBytes(
    "E:\Scoring_S&W\m2-campaign-10\fe\apps\web\tsconfig.json",
    [System.IO.File]::ReadAllBytes($tsBackup)
  )
}
```

---

## 6. Running Fast Quality Gates & Playwright Browser Suites

Execute inside `"E:\Scoring_S&W\m2-campaign-10\fe\apps\web"`:

```powershell
Push-Location -LiteralPath "E:\Scoring_S&W\m2-campaign-10\fe\apps\web"
Remove-Item Env:GROQ_API_KEY, Env:GEMINI_API_KEY, Env:OPENROUTER_API_KEY, Env:AZURE_SPEECH_KEY, Env:BYOK_MASTER_KEY_B64 -ErrorAction SilentlyContinue

# 1. Static Anti-Slop + Security + TypeScript Check
node ./scripts/lint-check.mjs

# 2. Vitest Unit & Lifecycle Suite (6 files, 39 tests)
node ./node_modules/vitest/vitest.mjs run

# 3. Playwright Fixture E2E + axe-core WCAG 2.1 AA + Anti-Slop DOM Audit (5 tests)
$env:PW_FIXTURE_PORT = "3320"
node ./node_modules/@playwright/test/cli.js test --project=fixture_e2e

# 4. Playwright HTTP-Stub & Offline E2E Suite incl. FE-06-01, FE-06-02, FE-04B-01..03 (12 tests)
$env:PW_STUB_PORT = "3321"
node ./node_modules/@playwright/test/cli.js test --project=http_stub_offline_e2e

Pop-Location
```

---

## 7. Verified Campaign Shutdown & Cleanup Confirmation

At Stage 04 handoff completion (`2026-12-08T06:08+07:00`):
1. `E:\Scoring_S&W\m2-campaign-10\runtime\pids.json` is in state **`"status": "stopped"`** (`stopped_at: "2026-12-07T22:45:31.693Z"`).
2. All three Phase C `retest-cycle1` processes (`be_fastapi` PID `29240`, `be_worker` PID `8548`, `fe_nextjs` PID `29328`) are verified **STOPPED (`terminated: true`)**, and `0` campaign `node.exe` or `python.exe` background servers remain running.
3. `E:\Scoring_S&W\m2-campaign-10\be` has **`0` modified or untracked files** at detached `HEAD = 5612d57169c0f65871a35ed79d80968bd81824f3`.
4. `E:\Scoring_S&W\m2-campaign-10\fe` remains uncommitted and unstaged at `HEAD = de5823f091deb5ad6ffd92f0f0aee21b590334aa` on branch `fix/m2-fe-overnight` (`20` working-tree candidate files matching `handoff\fe-v3-manifest.json` 100%).
