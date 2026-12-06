# Backend Lane Bootstrap (`overnight/be`)

## 1. Git Anchor & Branch Isolation
- **Remote**: `https://github.com/Vdbinh05/Scoring_S-W`
- **Seed Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4`
- **Active Lane Branch**: `overnight/be` (branched directly from `base_sha`)
- **Branch Policy**:
  - `main` stays frozen at `f01dba49995254e49756b302c6425604c65174d4` throughout the autonomous run (no merges, no PRs, no tags, no force-pushes).
  - Backend commits exclusively to `overnight/be` using explicit file paths (`git add <paths>`), gated by independent `@tester` verification before push.

## 2. Repository Ownership Map (BE Lane)
| Path | Owner | Purpose |
| --- | --- | --- |
| `AGENTS.md`, `HANDOFF.md`, `README.md`, `.gitignore`, `.gitattributes` | `@builder` | Workspace rules, <100-line session handoff, VCS hygiene |
| `packages/contracts/` | `@builder` | Canonical `sw-api-v1` OpenAPI 3.1.0 spec, lockfile, examples, validator |
| `apps/api/` | `@builder` | FastAPI modular monolith HTTP layer, auth/CSRF/CORS, Alembic migrations, tests |
| `services/` | `@builder` | Domain scoring engine, deterministic quote/offset verifier, outbox/worker, provider adapters |
| `infrastructure/` | `@builder` | Loopback-bound dev Docker Compose (`127.0.0.1` Postgres & Redis) |
| `datasets/` | `@builder` | Dataset JSON schemas & safe synthetic fixtures (`synthetic_input; not an accuracy measurement`) |
| `docs/lanes/be/bootstrap.md`, `plan.md`, `outbox/`, `HANDOFF.md`, `report.md` | `@builder` | BE architecture, cross-lane outbox notices, lane handoff & final report |
| `docs/lanes/be/sources.md`, `docs/lanes/be/skills.md` | `@researcher` | Verified IELTS/provider policies & skill audit |
| `docs/lanes/be/tickets/` | `@tester` | De-identified independent verification & defect tickets |
| `apps/web/`, `packages/ui/`, `docs/lanes/fe/` | FE Lane | **Strictly read-only / untouched by BE** |

## 3. How Frontend (`overnight/fe`) Consumes `sw-api-v1`
Frontend does **not** merge `overnight/be`. Instead, FE fetches `overnight/be` and reads or extracts the immutable contract snapshot by commit SHA (`<BE_SHA>` announced in `docs/lanes/be/outbox/contract-v1-ready.md`):

```powershell
git fetch origin overnight/be
# Inspect lock metadata
git show <BE_SHA>:packages/contracts/contract.lock
# Read canonical OpenAPI 3.1.0 JSON directly from BE commit
git show <BE_SHA>:packages/contracts/openapi.json > apps/web/src/contracts/openapi.json
# Optional: inspect verified Unicode + CRLF payload/evidence fixture
git show <BE_SHA>:packages/contracts/examples/unicode_crlf_submission.json
```

FE TypeScript generators (e.g., `openapi-typescript`) should verify that the SHA-256 of the extracted `openapi.json` matches `sha256` in `contract.lock`.

## 4. Loopback Run & Verification Plan
All local processes bind strictly to `127.0.0.1` (never `0.0.0.0`).

```powershell
# 1. Validate OpenAPI 3.1 contract, examples, Unicode/CRLF offsets, and SHA-256 lock (B0+)
uv run python packages/contracts/validate.py

# 2. Optional local infrastructure (when Docker Desktop / com.docker.service is running)
docker compose -f infrastructure/docker-compose.dev.yml up -d

# 3. Sync backend dependencies & run migrations (B2+)
uv sync --project apps/api
uv run --project apps/api alembic upgrade head

# 4. Start API server on loopback only (B2+)
uv run --project apps/api uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5. Start background assessment worker (B2+)
uv run --project apps/api python -m app.worker

# 6. Run automated test suites (unit, contract, property, security)
uv run --project apps/api pytest
```
