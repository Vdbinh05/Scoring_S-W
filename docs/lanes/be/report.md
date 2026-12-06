# Backend Lane Final Report (`overnight/be`)

- **Date**: `2026-12-07`
- **Repository**: `https://github.com/Vdbinh05/Scoring_S-W`
- **Seed Root Commit (`base_sha` on `main`)**: `f01dba49995254e49756b302c6425604c65174d4` (verified untouched single empty commit)
- **B0 Contract Checkpoint (`b0_commit_sha`)**: `9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0`
- **B2 Vertical Slice Checkpoint (`b2_commit_sha`)**: `21852273f6404962325db940439e6792bb1adfe8`
- **Observed Frontend Lane Tip (`fe_sha` on `origin/overnight/fe`)**: `b00668e9a9c712f688a1ca233686e52887752743` (read-only cross-lane ACK verified via `git show`; ACKed in `docs/lanes/be/outbox/ack-fe-contract-sync-and-b5-runtime-ready.md`)
- **Active Lane Branch**: `overnight/be` (final `HEAD` == `origin/overnight/be` SHA posted on swarm board upon push)
- **Canonical Contract**: `sw-api-v1` (`packages/contracts/openapi.json`, OpenAPI `3.1.0`, SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`)
- **Frontend Path Isolation**: `0` writes to `apps/web/`, `packages/ui/`, or `docs/lanes/fe/`

---

## 1. Swarm Model Pinning & Slash-Command Telemetry (Honest Ledger)

### Model History & Quota Telemetry
- **Coordinator (`coordinator`)**: Turn 1 preflight started on `Gemini 4 Neon (High)` and immediately switched via `swarm model` to `Gemini 4 Carbon (High)`.
- **Swarm Workers (`builder`, `researcher`, `tester`, `learner`, `monitor`)**: All 5 workers spawned, pinned, and verified on `Gemini 4 Carbon (High)` throughout the entire run.
- **Quota / Billing Posture**: `99%` quota available at preflight; exact per-turn token and dollar billing is `unknown` (not exposed by runtime environment and never fabricated).

### Slash-Command Execution Log
| Slash Command | Status | Execution Notes |
| --- | --- | --- |
| `/swarm` | **Active** | Native swarm orchestration used across `coordinator`, `builder`, `researcher`, `tester`, `learner`, and `monitor`. |
| `/teamwork` | `not invoked` | Not invoked as a UI slash command (superseded by native `/swarm`). |
| `/plan` | `not invoked` | Not invoked as a UI slash command (architectural plan authored directly in `docs/lanes/be/plan.md`). |
| `/browser` | `not invoked` | Backend lane is server/API/SQL/CLI only (`0` browser automation needed). |
| `/run-workflow` | `not invoked` | Not invoked as a UI slash command; verification pipelines executed via `pytest`, `sw-bench`, and `scripts/dev_smoke.py`. |
| `/boost` | `not invoked` (as UI command) | `/boost`-grade concurrency race, post-dispatch timeout reconciliation, cross-tenant quota BOLA, and BYOK disconnect reproducers were executed directly by independent `@tester` + `@learner` verification (`BE-TKT-008`..`BE-TKT-010`). |

---

## 2. Milestone Delivery Summary (B0–B5)

| Milestone | Scope | Key Artifacts | Verification Status |
| --- | --- | --- | --- |
| **B0** | Git seed, `sw-api-v1` OpenAPI 3.1 contract, 30 examples (`unicode_crlf_submission.json`), SHA-256 lock, validator, FE outbox event | `packages/contracts/*`, `docs/lanes/be/bootstrap.md`, `plan.md`, `outbox/contract-v1-ready.md` | **`PASS`** (`9ad3ccdf4bfb9934ebf2175da7d78929208dc4d0`) |
| **B1** | Skill inventory & official IELTS / cloud provider policy audit (`docs_only`, `2026-12-07`) | `docs/lanes/be/skills.md`, `docs/lanes/be/sources.md` | **`PASS`** (`@researcher`) |
| **B2** | Writing Task 2 vertical slice, PostgreSQL/Alembic `0001`, Argon2id + cookie + CSRF + CORS + BOLA, short-tx outbox worker, clean-room `sw-rubric-v1`, 0-based Unicode code-point verifier, real `httpx` adapters, disputes | `apps/api/*`, `services/scoring/*`, `services/verifier/*`, `services/providers/*`, `services/worker/*`, `services/storage/*` | **`PASS`** (`21852273f6404962325db940439e6792bb1adfe8`) |
| **B3** | Reproducible benchmark CLI (`sw-bench`), manifest JSON schema, split-leakage guards (`writer_group`, `prompt_group`, 4-gram duplicates), agreement/QWK metrics, `not_measured` honesty rule | `services/benchmark/*`, `datasets/schema/manifest.schema.json`, `datasets/synthetic/task2_benchmark_manifest.json` | **`PASS`** (`@tester` #26, `@learner` #25) |
| **B4** | Academic Task 1 visual guard, GT Task 1 register detector, `1:2` Writing composite (`sw-rounding-v1`), Speaking guards, `AES-256-GCM` Azure BYOK vault + SSRF block + rotate/disconnect, atomic quota & pre/post-dispatch timeout reconciliation, Alembic `0002`, deny-by-default routes | `services/scoring/writing_composite.py`, `speaking_guards.py`, `services/byok/*`, `services/quota/*`, `apps/api/alembic/versions/0002_*`, `app/routers/gated.py` | **`PASS`** (`@tester` #26, `@learner` #25) |
| **B5** | Ruff lint clean, Hypothesis property tests, unauthenticated + authenticated Schemathesis 4.35 OpenAPI 3.1 fuzzing, compulsory security/concurrency/adversarial gates, `scripts/dev_smoke.py`, `README.md`, cross-lane FE ACK | `ruff.toml`, `scripts/dev_smoke.py`, `README.md`, `apps/api/tests/*`, `docs/lanes/be/outbox/ack-fe-contract-sync-and-b5-runtime-ready.md` | **`PASS`** (`34 passed, 1 skipped`) |

---

## 3. Truthful Evidence & Gate Matrix

> Following `AGENTS.md` Rule 5 & Rule 7, every check distinguishes `PASS`, `BLOCKED`, `LIVE_MODEL_NOT_TESTED` (`docs_only`), `not_measured`, `feature-gated`, `fixture`, and `live` loopback execution. SQLite is **never** used to claim PostgreSQL row-lock verification.

| Gate / Check | Command | Mode | Status & Notes |
| --- | --- | --- | --- |
| Contract Lock, OpenAPI 3.1 & Unicode/CRLF Offsets | `uv run python packages/contracts/validate.py` | `contract` / `fixture` | **`PASS`** — `openapi-spec-validator` + `jsonschema` Draft2020-12 + 30 examples + 0-based Unicode code points (`550` cps vs `553` UTF-16 units vs `567` UTF-8 bytes). |
| Python Static Linting | `uv run --project apps/api ruff check apps/api services packages/contracts scripts` | `static` | **`PASS`** — `All checks passed!` (`0` errors). |
| PostgreSQL 16 Offline DDL & FK Index Coverage | `uv run --project apps/api alembic upgrade head --sql` | `static_ddl` | **`PASS`** — Verified `0001` + `0002` emit `BIGINT GENERATED ALWAYS AS IDENTITY`, `TIMESTAMPTZ`, `NUMERIC(2,1) >= 1.0`, partial queue/outbox indexes, and explicit B-tree index on every FK. |
| Live PostgreSQL `127.0.0.1:5432` & Redis `6379` (`FOR UPDATE SKIP LOCKED`) | `uv run --project apps/api pytest -m postgres` | `live_postgres` | **`BLOCKED`** (`SKIPPED`) — Host `com.docker.service` is stopped (`127.0.0.1:5432` & `6379` closed). |
| Automated Unit, Property, Security, BYOK, Quota & Schemathesis Suite | `uv run --project apps/api pytest -v` | `fixture` + `asgi` | **`PASS`** — **`34 passed, 1 skipped` in 7.8s** (`0` warnings, `0` `5xx` across unauth + auth Schemathesis fuzzing). |
| Zero-Key + Fixture Live Loopback Smoke Walkthrough | `uv run --project apps/api python scripts/dev_smoke.py` | `live` loopback TCP | **`PASS`** — Verified both 0-key `deferred: missing_credentials` and opt-in fixture `submit -> worker -> poll -> result -> dispute -> sw-bench --dry-run -> clean child stop`. |
| Benchmark Accuracy & Split-Leakage Dry-Run (`0` Human Labels) | `uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run` | `cli` | **`PASS` (`not_measured`)** — `labeled_human_count=0 -> accuracy_status="not_measured"` (`exact_agreement=null`; synthetic inputs excluded from accuracy). |
| External Cloud LLM / Azure Speech Live API Calls | N/A (`0` env API keys) | `docs_only` | **`LIVE_MODEL_NOT_TESTED`** — Real `httpx` adapters, rate-limit `429 Retry-After`, privacy gates, and SSRF allowlists verified via `MockTransport`; `/api/v1/capabilities` reports `unavailable` (`missing_credentials`). |
| Writing Task 1 & Speaking Runtime HTTP Endpoints | `POST /api/v1/submissions` (`task="task1"`) | `feature-gated` | **`PASS` (`feature-gated`)** — Domain guards unit-tested; HTTP runtime rejects Task 1 with `403 feature_unavailable` matching `/api/v1/capabilities`. |

---

## 4. Independent Defect & Ticket Ledger (`docs/lanes/be/tickets/`)

All **10** defect tickets logged by `@tester` and `@learner` were fixed with dedicated automated regression tests (`test_ticket_regressions_b2.py`, `test_ticket_regressions_b5.py`) and independently closed to `state: retested`:

1. **`BE-TKT-001` (`S1` Security — `retested`)**: Unconditional pre-auth IP rate-limit bucket + post-auth verified `user:<id>` bucket + bounded `max_buckets` LRU eviction (`app/deps.py`, `app/security.py`).
2. **`BE-TKT-002` (`S1` Reliability — `retested`)**: Hardened `parse_structured_examiner_json` and upstream candidate extractors against safety-blocked (`finishReason: "SAFETY"`), empty, `null`, and `bool` fields so bounded repair -> `needs_human_review` runs without crashing the worker.
3. **`BE-TKT-003` (`S1` Privacy/Consent — `retested`)**: Propagated `consent_cloud_text` into `build_examiner_resolver` (never routing `consent.cloud_text=false` to cloud adapters) and enforced upfront `403 consent_required` when only cloud providers exist.
4. **`BE-TKT-004` (`S1` Contract/Schemathesis — `retested`)**: Replaced lax scalar coercion with `BeforeValidator` + `StrictBool` + `StrictStr` on request DTOs (`reported_band: true/"7.5"` and `cloud_text: 1/"yes"` rejected with `422`).
5. **`BE-TKT-005` (`S2` Unicode NFD — `retested`)**: Prevented mid-grapheme splitting across Vietnamese NFD combining marks (`unicodedata.combining > 0`) in both `text_verifier.py` and `fixture_examiner.py`.
6. **`BE-TKT-006` (`S2` Capabilities Honesty — `retested`)**: Reported `writing.task2.scoring` as `"unavailable"` (`missing_credentials`) when zero scoring providers are active.
7. **`BE-TKT-007` (`S2` Architecture — `retested`)**: Eliminated circular package imports between `services.providers` and `services.scoring` via PEP 562 lazy `__getattr__`.
8. **`BE-TKT-008` (`S1` Security/Quota — `retested`)**: Enforced `(user_id, ledger_id)` ownership on `QuotaManager.reserve()` `usage_event_key` lookup and blocked retries on `provider_auth_halted` reservations cleanly.
9. **`BE-TKT-009` (`S1` Security/BYOK — `retested`)**: Enforced BYOK connection ownership (`failed: cross_user_key_borrowing_forbidden`) and disconnect cancellation (`cancelled: byok_disconnected`) in `AssessmentWorker.process_one()` and `reconcile_stale_leases()`.
10. **`BE-TKT-010` (`S2` Domain/Rubric — `retested`)**: Fixed GT Task 1 `semi_formal` (`Dear Mr. <Surname>` + `Yours sincerely`) and `informal` (`Dear <FirstName>,` + `Warm wishes`) register classification rules.

---

## 5. Residual Risks & Next Operator Steps

1. **Live PostgreSQL & Redis Verification**: Start Docker Desktop (`com.docker.service`), bring up `docker compose -f infrastructure/docker-compose.yml up -d` (`127.0.0.1:5432` and `127.0.0.1:6379`), run `uv run --project apps/api alembic upgrade head`, and execute `uv run --project apps/api pytest -m postgres` to confirm multi-connection `FOR UPDATE SKIP LOCKED` claims on live PostgreSQL 16.
2. **Human-Scored Calibration Cohort**: Automated rubric assessments remain `quality: "provisional"` (`versions.calibration: null`) and `mock` mode defers (`mock_calibration_unavailable`) until a licensed human-scored anchor dataset is evaluated via `sw-bench` and `CALIBRATION_VERSION` is configured.
3. **Cross-Lane Integration**: Frontend (`overnight/fe` at `b00668e9a9c712f688a1ca233686e52887752743`) already verified `sw-api-v1` (`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`); merge into `main` remains gated on explicit human approval per `AGENTS.md`.
