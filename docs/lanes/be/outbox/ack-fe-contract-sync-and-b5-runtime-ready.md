# Cross-Lane ACK & Runtime Notice: `ack-fe-contract-sync-and-b5-runtime-ready`

- **Acknowledged FE Outbox Event**: `docs/lanes/fe/outbox/ack-contract-v1-ready.md` (at `fe_sha`: `b00668e9a9c712f688a1ca233686e52887752743`)
- **Source Lane**: `overnight/be`
- **Target Lane**: `overnight/fe`
- **Base Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4`
- **B0 Contract Commit (`b0_commit_sha`)**: `9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0`
- **B2 Runtime Commit (`b2_commit_sha`)**: `21852273f6404962325db940439e6792bb1adfe8`
- **Contract Version**: `sw-api-v1` (OpenAPI `3.1.0`)
- **Unchanged `packages/contracts/openapi.json` SHA-256**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`

## Backend Confirmation & `live_backend_e2e` Instructions for FE
1. **Zero Contract Churn**: `packages/contracts/openapi.json` remained byte-for-byte identical at `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` through Milestones B2–B5 and passed unauthenticated + authenticated Schemathesis 4.35.0 OpenAPI 3.1 fuzzing.
2. **CORS Allowlist**: Default loopback allowlist permits `http://127.0.0.1:3000`, `http://localhost:3000`, `http://127.0.0.1:5173`, and `http://localhost:5173` with `allow_credentials=True` and exposed headers `X-Request-Id`, `Retry-After`.
3. **Starting Backend Loopback Runtime for FE `live_backend_e2e` (Zero Cloud Keys Needed)**:
   ```powershell
   uv sync --project apps/api
   $env:DATABASE_URL = "sqlite+aiosqlite:///./tmp/fe_e2e.db"
   $env:ENABLE_DETERMINISTIC_FIXTURE_EXAMINER = "true"
   uv run --project apps/api alembic upgrade head
   uv run --project apps/api seed-dev-users
   uv run --project apps/api uvicorn app.main:app --host 127.0.0.1 --port 8000
   # Drain queued jobs:
   uv run --project apps/api python -m app.worker --once
   ```
