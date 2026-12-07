# Backend Architecture & Execution Plan (`overnight/be`)

## 1. Architectural Style: Modular Monolith (`sw-api-v1`)
We implement a clean modular monolith in Python 3.13 managed via `uv`:
- **HTTP Layer (`apps/api/`)**: FastAPI + strict Pydantic v2 DTOs (`extra="forbid"` on request payloads), standardized error envelope `{error: {code, message, retryable, request_id}}`, correlation `X-Request-Id`, structured JSON logging with secret redaction.
- **Domain & Application Services (`services/`)**:
  - `scoring/`: IELTS Writing Task 2 rubric protocol (`TR`, `CC`, `LR`, `GRA`), Task 1 (`TA`, `CC`, `LR`, `GRA` schema-ready, feature-gated), Speaking (`FC`, `LR`, `GRA`, `P` schema-ready, feature-gated), deterministic 0.5-band rounding & `overall_estimate` calculation (strictly task-scoped, **never** fabricating a 4-skill IELTS overall score, and keeping unassessed bands `null` rather than `0`).
  - `verifier/`: Deterministic evidence & schema post-processor. Checks that every text evidence item `{id, kind:"text", criterion, quote, start, end}` indexes the exact raw unmodified learner submission by **0-based Unicode code-point offsets (`end` exclusive)** (`submission_text[start:end] == quote`). On mismatch or fabricated quote: executes at most 1 bounded repair pass (exact unique substring relocalization or single repair prompt); if still invalid, transitions assessment quality to `needs_human_review` without fabricating offsets.
  - `providers/`: Strict adapter port (`ScoringProviderPort`) with deterministic offline synthetic stub for contract/loopback testing (explicitly marked `experimental`/`unavailable` for live cloud scoring when provider keys are absent) and BYOK/provider adapters isolated behind explicit `consent.cloud_text == true` checks.
  - `outbox/`: Transactional outbox + idempotent job dispatcher.
  - `disputes/`: Learner dispute intake distinguishing `self_report` (recorded as `new` / unverified signal, never auto-inflating predicted band), `human_same_submission` (records human reference delta for calibration investigation while preserving original model prediction), and `observable_error` (flags deterministic verification/evidence review).
- **Persistence & Queue**:
  - **ORM & Migrations**: SQLAlchemy 2.0 + Alembic targeting PostgreSQL 16 (UUIDv7/UUIDv4 primary keys, explicit foreign keys with indexes, `TIMESTAMPTZ` UTC timestamps, `CHECK` constraints on bands/states, composite unique index on `(owner_id, scope, idempotency_key)`).
  - **Active Runtime Worker (`OPS-002`)**: SQL transactional outbox DB-polling runner (`python -m app.worker` / `services/worker/runner.py`) claiming due `assessment_jobs` rows directly from PostgreSQL/SQLite. Redis 7 and `arq` are provisioned in dependencies/Compose for future queue relay only and are **not on the active runtime consumer path** in this milestone.

## 2. Authentication, Session, CSRF & CORS
- **Invitation-Only Auth**: No open anonymous signup or unauthenticated cloud-costing endpoints. Users authenticate with pre-provisioned invitation credentials (`POST /api/v1/auth/login`) verified via Argon2id (`argon2-cffi` / `pwdlib`).
- **Cookie Session**: Server-backed session row (`session_id` high-entropy 256-bit token stored hashed in DB) set via `Set-Cookie: sw_session=...; HttpOnly; SameSite=Lax; Path=/` (`Secure` enabled automatically outside loopback dev).
- **CSRF Protection**:
  - `GET /api/v1/auth/csrf` (and `/api/v1/auth/me` / login metadata) issues a session-bound CSRF token (`csrf_token`).
  - Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) requires `X-CSRF-Token` matching the active session's CSRF secret using `hmac.compare_digest` (exempting initial `POST /api/v1/auth/login` ONLY if origin/CSRF pre-session token or strict JSON `Content-Type: application/json` + Origin allowlist check passes; we support pre-session double-submit CSRF cookie/endpoint `/api/v1/auth/csrf` across all `POST` routes including login/logout for uniform browser safety).
- **CORS Allowlist**: Explicit origin allowlist (`http://127.0.0.1:3000`, `http://localhost:3000`, `http://127.0.0.1:5173`, `http://localhost:5173` configurable via env); `allow_credentials=True` is never paired with wildcard `*`.

## 3. Transactional Outbox, Idempotency & Job Lifecycle
1. **Idempotency Contract**:
   - Required `Idempotency-Key` header (1–128 ASCII printable chars) on `POST /api/v1/submissions`, `POST /api/v1/assessments`, and `POST /api/v1/assessments/{assessment_id}/disputes`.
   - Scoped per `(owner_user_id, route_scope, idempotency_key)` with canonical request body SHA-256.
   - **Replay (same key + same payload + same owner)**: returns original status & response (`201` / `202`) without creating duplicate rows or enqueuing duplicate jobs.
   - **Conflict (same key + mutated payload + same owner)**: returns `409` with `error.code = "idempotency_conflict"`.
   - **Concurrent in-flight duplicate**: returns `409` (`idempotency_in_progress`, `retryable: true`) or awaits lock safely.
2. **Job State Machine**:
   - States: `queued -> processing -> succeeded | deferred | failed | cancelled`.
   - `POST /api/v1/assessments` writes the `assessments` row, `assessment_jobs` (`queued`) row, and `outbox_events` row in **one atomic transaction**, returning `202 {assessment_id, job_id}`.
   - While job state is not terminal-ready (`queued`, `processing`, `deferred`, `failed`, `cancelled` without materialized assessment), `GET /api/v1/assessments/{assessment_id}` returns `409` with `error.code = "result_not_ready"` (`retryable: true` while `queued`/`processing`/`deferred`).
   - Provider rate-limit / temporary capacity exhaustion transitions job to `deferred` with `reason_code = "provider_rate_limited"` or `"provider_unavailable"` rather than silently dropping work.
   - Lease heartbeat (`locked_until`) allows a reaper routine to recover orphaned `processing` jobs safely.

## 4. Private Storage & Data Governance
- Submissions and future audio artifacts live in DB / private storage directory outside any static HTTP mount; raw bytes are never world-readable.
- Cloud transmission of learner text is blocked (`403` / `422` `consent_required`) when `consent.cloud_text` is `false` and the selected execution path requires an external cloud provider.
- Synthetic fixtures carry `"synthetic_input; not an accuracy measurement"`; zero verbatim IELTS copyrighted descriptors or prompts are stored in repo.

## 5. Resource Budget & Rate Limits
- Request body hard cap: `64 KiB` for JSON text endpoints (`413`/`422` on overflow); prompt `10..4000` code points; Task 2 answer `1..30000` code points.
- Per-user & per-IP token-bucket rate limiter returning `429 Too Many Requests` with mandatory `Retry-After` integer seconds header and `{error: {code: "rate_limited", retryable: true, ...}}`.
- Bounded DB pool (`pool_size=5, max_overflow=5`) and provider HTTP client timeouts (`connect=5s, read=25s`).

## 6. Threat Model Summary
| Threat | Mitigation & Verification |
| --- | --- |
| **BOLA / Cross-Tenant Read or Dispute** | Every `submission`, `assessment`, `job`, and `dispute` query filters by `owner_id == current_user.id` (returns `404 not_found` to prevent UUID enumeration). Tested via multi-user BOLA tests. |
| **CSRF on Cookie Session** | `HttpOnly` + `SameSite=Lax` cookie + mandatory `X-CSRF-Token` validation on all `POST` endpoints + Origin check. |
| **Prompt Injection in Essay** | Untrusted `prompt`/`answer` wrapped in data-only structured envelopes; deterministic rubric validator rejects out-of-range bands, missing criteria, or unverified quotes regardless of LLM output. |
| **UTF-16 vs Unicode Offset Drift** | Contract & Python validator enforce 0-based Unicode code-point slicing on raw unmodified string (`\r\n` preserved as 2 code points, non-BMP emoji as 1 code point, NFD base+combining marks as distinct code points). |
| **BYOK / Secret Exposure** | Secrets read from env or encrypted per-request header/vault, stripped from logs/tracebacks/capabilities responses; key rotation invalidates cached clients cleanly. |

## 7. Dev Compose & Environment Honesty Plan
- `infrastructure/docker-compose.dev.yml` defines `postgres:16.6-alpine` (`127.0.0.1:5432:5432`) and `redis:7.4-alpine` (`127.0.0.1:6379:6379`) with healthchecks and no external port exposure.
- Because `com.docker.service` is currently stopped on this host and no cloud API keys exist in env:
  - Unit, contract, property (Hypothesis), Schemathesis loopback, BOLA/CSRF, and deterministic scoring/verifier tests run locally via `uv` + FastAPI loopback server.
  - PostgreSQL-specific `SELECT ... FOR UPDATE SKIP LOCKED` concurrency tests will be gated honestly: `PASS` only if PostgreSQL is reachable, otherwise explicitly reported as `BLOCKED (Docker service stopped)` — never falsely claimed `PASS` via SQLite.
