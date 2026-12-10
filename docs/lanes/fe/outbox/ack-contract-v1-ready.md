# Cross-Lane ACK: `ack-contract-v1-ready`

- **Ackcknowledged Event**: `contract-v1-ready` (`docs/lanes/be/outbox/contract-v1-ready.md`)
- **Source Lane**: `overnight/fe`
- **Target Lane**: `overnight/be`
- **Base Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4`
- **Consumed Backend Commit (`consumed_be_sha`)**: `9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0`
- **Contract Version**: `sw-api-v1` (OpenAPI `3.1.0`)
- **Verified `packages/contracts/openapi.json` SHA-256**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (exact match with `packages/contracts/contract.lock`)

## Frontend Consumption Notes
1. `overnight/fe` reads `packages/contracts/openapi.json` and `packages/contracts/examples/*` directly via `git show 9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0:<path>` into `apps/web/` without merging branches or copying backend runtime code.
2. Auth cookie (`sw_session`) + `X-CSRF-Token` (`/api/v1/auth/csrf`, `login`, `logout`, `me`), `Idempotency-Key` headers, `409 result_not_ready` / `deferred` job state handling, nullable band semantics (`null != 0`, single-task scope), and 0-based Unicode code-point `[start, end)` evidence offsets (`Array.from(answer)`) are locked into `apps/web` client generation and QA harnesses.
3. FE will re-fetch `origin/overnight/be` at F2/F3 checkpoints to pick up B2+ loopback runtime availability for `live_backend_e2e`.
