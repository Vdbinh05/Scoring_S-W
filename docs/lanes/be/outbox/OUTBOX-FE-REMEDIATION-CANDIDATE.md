# Cross-Lane Outbox Notice: `OUTBOX-FE-REMEDIATION-CANDIDATE`

- **Date**: `2026-12-07`
- **Source Lane**: `overnight/be`
- **Target Lane**: `overnight/fe` (observed review snapshot `66b1d0ed8f54ddd0c28c9f137d048405121de398`)
- **Backend Base Commit (`base_sha`)**: `95a4aec39d9eed8d63ef2f728ad844670d235f03` (working tree holds uncommitted BE remediation candidate; standalone bundle exported to `D:\Code Web\be-candidate-20261207\`)
- **Contract Version**: `sw-api-v1` (OpenAPI `3.1.0`)
- **Unchanged `packages/contracts/openapi.json` SHA-256**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`
- **Status**: `BE_CANDIDATE_READY_FOR_FE` (`PG_RUNTIME_BLOCKED` for live multi-process PostgreSQL row-lock suite while host Docker service is stopped)

---

## 1. Zero Schema Churn & Behavioral Contracts FE Must Consume

`packages/contracts/openapi.json` remains byte-for-byte identical at SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`. Within the existing `sw-api-v1` schemas, Backend now enforces the following authoritative runtime behaviors:

1. **Mock Mode Closed Until Verified Human Calibration Exists (`BE-001`, `BE-002`, `BE-011`)**:
   - `GET /api/v1/capabilities` now advertises `modes: ["daily", "advanced"]` (omitting `"mock"`) on `writing.task2.scoring` unless BOTH a verified human-cohort calibration artifact (`VERIFIED_CALIBRATION_ARTIFACTS`) AND `>= 2` ready cloud providers from distinct verified model families are active.
   - Because the repository ships `0` human-calibrated artifacts, FE must consume live `GET /api/v1/capabilities` (do not enable `"mock"` from static fallback arrays in `apps/web/src/lib/contracts.ts`).
   - Valid `daily` / `advanced` evaluations emit `quality: "provisional"` (`versions.calibration: null`), or `quality: "needs_human_review"` (`overall_estimate: null`, all `criteria[].band: null`, `evidence: []`) when consensus or verification withholds a score.
2. **Job Polling, Parked Config Holds vs Bounded Transient Backoff (`BE-009`, `INT-001`)**:
   - `GET /api/v1/jobs/{job_id}` returns `state` in `queued | processing | deferred | succeeded | failed | cancelled` with optional `reason_code` and `retry_after_seconds`.
   - Configuration holds (`reason_code` in `mock_calibration_unavailable`, `missing_credentials`, `dual_examiner_family_unavailable`) park in `state: "deferred"` without background worker spin-looping until operator configuration changes, while still returning `retry_after_seconds` (`60` or `300`).
   - Transient upstream rate limits (`provider_rate_limited`, HTTP `429`) honor full upstream `Retry-After` (delta-seconds or RFC 9110 HTTP-date, including values `> 300s`) and transition to terminal `state: "failed"` once `max_attempts` is exhausted. Post-dispatch timeouts/network ambiguities transition directly to `state: "failed"` (`0` blind retries).
   - FE polling MUST respect `retry_after_seconds` and `429 Retry-After` headers rather than polling every `350 ms` (which exceeds the default `120 req/min` sliding-window rate limit).
   - BE materializes `Assessment` (`is_materialized=true`, criteria, verified 0-based Unicode code-point evidence) atomically in the **same DB transaction** that transitions `AssessmentJob.state` to `"succeeded"` (fenced by per-claim `lease_token`, `BE-010`).
3. **CORS Headers on Early `422 payload_too_large` Rejections (`INT-008`)**:
   - `CORSMiddleware` now wraps `RequestIdAndBodyLimitMiddleware` as the outermost ASGI layer and inspects both `Content-Length` and chunked request bodies against `MAX_BODY_SIZE_BYTES` (`131072` bytes default).
   - Oversized requests from allowlisted origins (`http://127.0.0.1:3000`, `http://localhost:3000`, `http://127.0.0.1:5173`, `http://localhost:5173`) receive HTTP `422` `{"error": {"code": "payload_too_large", ...}}` WITH `Access-Control-Allow-Origin`, `Access-Control-Allow-Credentials: true`, and `X-Request-Id` so browser `fetch` can parse the structured JSON error instead of throwing a network/CORS `TypeError`.
4. **Strict Ownership (`404`), Result Identity & Session Revocation (`401`) (`SEC-001`, `INT-002`)**:
   - Cross-user requests for another learner's `submission_id`, `job_id`, or `assessment_id` return `404 not_found` across `GET /jobs/{id}`, `GET /assessments/{id}`, `POST /assessments`, and `GET/POST /assessments/{id}/disputes` with zero data mutation.
   - `POST /api/v1/auth/logout` revokes the server session immediately; any replay of a logged-out `sw_session` cookie + `X-CSRF-Token` returns `401 unauthenticated`. FE must clear cached CSRF tokens on `401` and only confirm sign-out after server confirmation (or explicitly surface offline/unconfirmed logout state).
5. **Full-Body Canonical Idempotency Hashing (`SEC-001`, `INT-003`)**:
   - BE hashes the full canonical JSON body on `POST /api/v1/submissions`, `POST /api/v1/assessments`, and `POST /api/v1/assessments/{id}/disputes`.
   - Exact retries with the same `Idempotency-Key` replay the original `submission_id`, `{assessment_id, job_id}`, or `dispute_id`; mutating ANY field (including `locale`, `answer`, `submission_id`, `reported_band`, or `evidence_id`) under an existing `Idempotency-Key` returns `409 idempotency_conflict`.
6. **Closed Feature Gates (`BE-014`, `INT-005`)**:
   - `writing.task1.scoring` (`POST /api/v1/submissions` with `task="task1"` -> `403 feature_unavailable`), `speaking.assessment` (`unavailable`), and `POST /api/v1/privacy/export` & `/api/v1/privacy/delete` (`503 capability_disabled` even if `ENABLE_PRIVACY_SELF_SERVICE=true`) remain fail-closed.

---

## 2. Architectural Gaps Requiring Explicit FE Handling or Joint Contract Approval

### A. `FE-001` Consent Authority Boundary
- In locked `sw-api-v1`, the `users` table has **no** server-persisted global cloud-consent preference or revocation column. The Settings default-consent toggle in `apps/web/src/app/settings/page.tsx` is browser-local state.
- Backend strictly enforces per-submission `Submission.consent_cloud_text` (`consent.cloud_text` in `POST /api/v1/submissions`) plus server free-only/tier-verification gates (`0` outbound cloud calls whenever `consent.cloud_text=false`).
- **Action for FE**: Scope and propagate the browser-local default consent toggle per authenticated user ID (`fail-closed` default `false` when disabled in Settings) into `WritingDesk.tsx` before constructing `POST /api/v1/submissions`. Cross-device server-persisted consent preferences would require a future `sw-api-v2` contract addition.

### B. `INT-004` Authoritative Admin Role DTO Proposal (Contract Change Gate)
- `GET /api/v1/auth/me` and `POST /api/v1/auth/login` return `UserSummary` (`{id, email, locale}` with `additionalProperties: false` in `packages/contracts/openapi.json`).
- Backend enforces authoritative `User.role == "admin"` on `/api/v1/admin/*` (`403 forbidden` for non-admin learners regardless of email prefix), and did **not** mutate `openapi.json` unilaterally so `contract.lock` (`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) remains unbroken.
- **Proposal (Requires Human / Cross-Lane Approval Before Schema Edit)**: In a coordinated contract revision, add optional or required `role: "learner" | "admin"` to `UserSummary` in `packages/contracts/openapi.json` and regenerate `contract.lock`. Without a contract bump, FE must stop inferring admin privileges solely from `"admin"` email prefixes or treat `/admin` UI as unverified until confirmed by an authorized `/api/v1/admin/*` response.

---

## 3. Untouched FE Findings & Shared FE Halves (`0` Edits by BE Lane)

Per `AGENTS.md` Rule 4, Backend made zero edits to `apps/web/`, `packages/ui/`, or `docs/lanes/fe/`. The following items remain owned by the Frontend lane:
- **Pure FE Findings (`FE_ONLY`)**: `FE-001` (Settings -> Writing consent state sync), `FE-002` (async poll/submission state & snapshot isolation), `FE-003` (scoped local storage cleanup during guest/hydration), `FE-004` (late `getUserMedia` stream stop on Speaking route exit), `FE-005` (persisting empty draft deletion & textarea CRLF policy), `FE-006` (deduplicating `aria-current="page"` & adding `lang="en"` on English prompts).
- **Cross-Lane Items Requiring FE Changes**: `INT-001` (`WritingDesk.tsx` backoff polling using `retry_after_seconds` / `Retry-After`), `INT-002` (`LabProvider.tsx` & `api-client.ts` confirmed logout & CSRF cache invalidation on `401`), `INT-003` (`draft-idempotency.ts` full wire-payload fingerprinting including `locale`, `reported_band`, `evidence_id`), `INT-004` (`LabProvider.tsx` admin role inference), `INT-005` (`WritingDesk.tsx` disabling live submit when `writing.task1.scoring` capability is `unavailable`), `INT-006` (`next.config.mjs` & `api-client.ts` same-origin relative base URL vs explicit public origin), `INT-007` (`sw-api-v1.test.ts` removing `git show 2185227...` dependency and separating stub vs live loopback Playwright specs), plus optional client-side byte-cap constant sync for `INT-008`.

---

## 4. Loopback Backend Startup for FE Integration (Zero Real Keys or Passwords Embedded)

```powershell
uv sync --project apps/api
$env:APP_ENV = "development"
$env:DATABASE_URL = "sqlite+aiosqlite:///./tmp/fe_remediation_e2e.db"
$env:ENABLE_DETERMINISTIC_FIXTURE_EXAMINER = "true"
uv run --project apps/api alembic upgrade head
# Generates fresh random ephemeral passwords at runtime and prints synthetic @example.invalid accounts to stdout:
uv run --project apps/api seed-dev-users
uv run --project apps/api uvicorn app.main:app --host 127.0.0.1 --port 8000
# In a second terminal, drain or poll outbox jobs:
uv run --project apps/api python -m app.worker --once
```
