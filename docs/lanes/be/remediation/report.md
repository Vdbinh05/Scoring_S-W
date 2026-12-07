# Backend Remediation Report (`overnight/be` Candidate on `95a4aec`)

- **Date**: `2026-12-07`
- **Active Branch & Base SHA**: `overnight/be` @ `95a4aec39d9eed8d63ef2f728ad844670d235f03`
- **Working-Tree Posture**: Uncommitted candidate patch applied on top of `95a4aec39d9eed8d63ef2f728ad844670d235f03` (`0` commits created, `.git/index` untouched, `git diff --cached` empty).
- **Contract Lock (`sw-api-v1`)**: `packages/contracts/openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (**unchanged**).
- **Frontend Boundary Isolation**: `0` modifications to `apps/web/`, `packages/ui/`, or `docs/lanes/fe/`.
- **Machine-Readable Ledger**: `docs/lanes/be/remediation/findings-status.json` (`31` entries: `BE-001`..`BE-014`, `FE-001`..`FE-006`, `INT-001`..`INT-008`, `OPS-001`..`OPS-002`, and `SEC-001`).
- **Dataset Honesty Label**: `synthetic_input; not an accuracy measurement` (`labeled_human_count == 0` -> `accuracy_status = "not_measured"`).

---

## 1. Integrated Verification Evidence Matrix

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| OpenAPI 3.1 Lock & Examples | `uv run python packages/contracts/validate.py` | **`PASS`** | SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`; `10` routes, `30` examples, `4` Unicode/CRLF quotes. |
| Static Lint | `uv run --project apps/api ruff check apps/api services packages/contracts scripts` | **`PASS`** | `All checks passed!` (`0` errors). |
| Full Automated Test Suite | `uv run --project apps/api pytest -q -ra` | **`PASS`** | **`88 passed, 4 skipped`** (`0` failures). All `4` skips are `@pytest.mark.postgres` in `test_postgres_skip_locked.py` (`PG_RUNTIME_BLOCKED: SW_TEST_POSTGRES_DSN is not set`, `0` port-5432 probes). |
| Alembic `0003` Migration Cycle | `alembic upgrade head` -> `downgrade -1` -> `upgrade head` (disposable outside-repo SQLite) + `alembic upgrade head --sql` | **`PASS`** | Verifies `0003_quota_overage_decouple` PostgreSQL `ALTER TABLE` DDL and SQLite `batch_alter_table` round-trip; disposable temp DB deleted. |
| Loopback Zero-Key & Fixture Smoke | `uv run --project apps/api python scripts/dev_smoke.py` | **`PASS`** | Zero-key `deferred: missing_credentials` + fixture E2E `submit -> worker -> poll -> result -> dispute` + clean process stop. |
| Benchmark CLI Dry-Run | `uv run --project apps/api sw-bench run datasets/synthetic/task2_benchmark_manifest.json --dry-run` | **`PASS` (`not_measured`)** | `scored_count=0`, `live_rerun_count=0`, `fixture_simulation_count=0`, `accuracy_status="not_measured"`. |
| Live PostgreSQL 16 Multi-Process Locks | `uv run --project apps/api pytest -m postgres` | **`BLOCKED`** (`IMPLEMENTED / PG_RUNTIME_BLOCKED`) | Host `com.docker.service` stopped and `SW_TEST_POSTGRES_DSN` unset; SQLite is never used to claim PostgreSQL row-lock verification. |
| Live Cloud LLM / Speech Calls | N/A (`0` API keys) | **`LIVE_MODEL_NOT_TESTED`** | Real `httpx` adapters, policy gates, and `Retry-After` verified offline via `MockTransport`. |

---

## 2. Complete Findings Disposition Summary (`30` Audit Findings + `SEC-001`)

> Full per-finding `audit_evidence`, `root_cause`, `modules`, `regression_tests_and_commands`, `before_result`, `after_result`, and `residual_risks` are recorded in `docs/lanes/be/remediation/findings-status.json`.

| ID | Heuristic | Owner | Status | Summary of Remediation / Boundary Posture |
| --- | --- | --- | --- | --- |
| `BE-001` | `H1` | `SHARED` | **`RETESTED`** | Added authoritative `services/scoring/calibration.py` (`VERIFIED_CALIBRATION_ARTIFACTS` closed/empty; requires `>=2` distinct verified model families pre-dispatch). Fixture/unverified configs never emit `calibrated` (`provisional` in daily/advanced; `deferred`/`needs_human_review` with `overall_estimate=None` in mock). `/api/v1/capabilities` exposes `modes=["daily", "advanced"]`. |
| `BE-002` | `H2` | `BE` | **`RETESTED`** | Added canonical `resolve_model_family` & `infer_provider_model_family` (`groq:llama-*` and `openrouter:meta-llama/*` share `"meta-llama"`; `gemini-*` and `google/gemma-*` share `"google"`; `openrouter/free`, `unverified-config:*`, and fixtures rejected). Wired `build_dual_examiner_resolvers`, recorded `examiner_a/b[/c]` provenance, and merged `extra_limitations` across all invoked examiners. |
| `BE-003` | `H3` | `BE` | **`RETESTED`** | Enforced strict `< Decimal("0.5")` agreement across overall and all 4 Task 2 criteria (`TR`, `CC`, `LR`, `GRA`) with zero averaging; adopts agreeing consensus peer with already-verified quotes with `0` repair calls; withholds to `needs_human_review` (`overall_estimate=None`) when tie-breaker is absent or fails alignment. |
| `BE-004` | `H4` | `BE` | **`RETESTED`** | Dispatched quote repair to `selected_eval`'s actual owner (`examiner_a/b/c_repair`) with `LOCKED_BANDS`; rejected numeric band drift, `model_id` drift, conflicting `Band X.Y` claims, sharp polarity inversions, and dropped criteria (`score_drift_on_repair` / `evidence_verification_failed`); kept adjudicated bands & rationales immutable on valid Unicode/CRLF/NFD span repairs. |
| `BE-005` | — | `BE` | **`RETESTED`** | `normalize_band_or_none` rejects off-step bands (`6.03`); `verify_text_evidence_batch` rejects empty/`>128`-char IDs, NUL/bool offsets, and cross-skill/unknown criteria (`P`, `FC`, `TA`); worker isolates DB persistence errors per job (`persistence_invariant_error`). |
| `BE-006` | — | `BE` | **`RETESTED`** | Wired `QuotaManager` into `AssessmentWorker` & `create_worker_from_settings` via `QuotaMeteredExaminer` across primary, secondary, tie-breaker, and repair cloud calls (`consent_cloud_text` gate, active lease check, `reserve` -> `mark_dispatch_started` -> `commit_usage`, `0` blind post-dispatch refunds/retries). |
| `BE-007` | `H5` | `BE` | **`RETESTED`** | Removed `min(r.amount, ...)` clipping in `QuotaManager.commit_usage` and added Alembic migration `0003_quota_overage_decouple` (`ck_quota_ledgers_quota_reserved_within_budget`) so full actual usage & `overage_usage` persist accurately and block subsequent admissions when over budget. |
| `BE-008` | `H6` | `BE` | **`PARTIAL`** | **`IMPLEMENTED / PG_RUNTIME_BLOCKED`**: Removed `_local_lock`; added PostgreSQL `SELECT ... FOR UPDATE` ordering, conditional reservation transition `UPDATE`, and atomic SQL delta expressions; verified on multi-engine SQLite (`90/90` updates, `0` lost) + PG SQL compilation; rewrote `test_postgres_skip_locked.py` to require explicit `SW_TEST_POSTGRES_DSN` (`0` port-5432 probes). Live PG multi-process barrier execution remains `BLOCKED` until Docker/PostgreSQL runs. |
| `BE-009` | — | `BE` | **`RETESTED`** | Separated `CONFIG_HOLD_REASONS` (`mock_calibration_unavailable`, `missing_credentials`, `dual_examiner_family_unavailable`) into unscheduled `deferred` holds (`next_attempt_at=None` until `release_config_holds()`), enforced `max_attempts` on HTTP `429`, and honored `Retry-After > 300s` & RFC 9110 HTTP-date headers. |
| `BE-010` | — | `BE` | **`PARTIAL`** | **`IMPLEMENTED / PG_RUNTIME_BLOCKED`**: Issued unique per-claim fencing tokens (`worker_id:hex`) and enforced conditional atomic `UPDATE ... WHERE state='processing' AND lease_owner=:lease_token` inside result materialization, non-success transitions, and stale-lease reaper (`RETESTED` on SQLite two-worker stale-lease simulation + PG `FOR UPDATE` SQL compilation; live multi-process PostgreSQL race execution `BLOCKED`). |
| `BE-011` | — | `BE` | **`RETESTED`** | Unified `/api/v1/capabilities`, `build_examiner_resolver`, and `sw-bench` behind `evaluate_provider_policy()` enforcing free-only default (`ALLOW_PAID_PROVIDERS=false`), retired Groq free-tier model rejection + `GROQ_FREE_TIER_VERIFIED=true`, `GEMINI_TIER_VERIFIED=true` + `ALLOW_TRAINING_TIER_PROVIDERS=true` on free tier, OpenRouter `:free` allowlist, and disabled `claude`/`ollama_local` parity. |
| `BE-012` | `H7` | `BE` | **`RETESTED`** | Wired `sw-bench` (`--provider`, `--opt-in-cloud` default `False`) to `provider_policy` with triple cloud consent/policy gating and marked fixture runs `cache_mode="fixture_simulation"`, `live_rerun_count=0`, `accuracy_status="not_measured"`. |
| `BE-013` | — | `BE` | **`RETESTED`** | Added `_BudgetedExaminerWrapper` counting every `evaluate()` call (including repairs) against `--max-requests`, and decoupled `stratified.by_criterion` pairing from `human_overall` with explicit `denominator_human_labeled`. |
| `BE-014` | — | `BE` | **`RETESTED`** | Kept `POST /api/v1/privacy/export` and `/api/v1/privacy/delete` fail-closed (`503 capability_disabled`) even when `ENABLE_PRIVACY_SELF_SERVICE=True`. |
| `FE-001` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`apps/web/src/app/settings/page.tsx`, `WritingDesk.tsx`). BE strictly enforces per-submission `consent_cloud_text` (`CONSENT_AUTHORITY_NOTE`). |
| `FE-002` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`WritingDesk.tsx` async state scoping). BE strict job/submission/quote binding verified in `SEC-GUARD-01`. |
| `FE-003` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`settings/page.tsx` & `draft-idempotency.ts` guest vs user local storage purge scope). |
| `FE-004` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`speaking/page.tsx` late `getUserMedia` stream cleanup). |
| `FE-005` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`WritingDesk.tsx` empty-draft deletion & textarea CRLF handling). |
| `FE-006` | — | `FE` | **`FE_ONLY`** | Untouched FE lane (`AppShell.tsx` `aria-current="page"` & `lang="en"` prompt attributes). |
| `INT-001` | — | `SHARED` | **`PARTIAL`** | BE half `RETESTED` (atomic `succeeded` + `Assessment` write, `retry_after_seconds`, parked config holds); FE `WritingDesk.tsx` 350 ms polling loop untouched. |
| `INT-002` | — | `SHARED` | **`PARTIAL`** | BE half verified `PASS` (`SEC-GUARD-03` server session revocation -> `401` on replay); FE `LabProvider.tsx` / `api-client.ts` optimistic logout & CSRF cache untouched. |
| `INT-003` | — | `SHARED` | **`PARTIAL`** | BE half verified `PASS` (`SEC-GUARD-04` full-body canonical SHA-256 idempotency -> `409` on field mutation); FE `draft-idempotency.ts` fingerprint fields untouched. |
| `INT-004` | — | `SHARED` | **`PARTIAL`** | BE enforces authoritative `User.role` on `/api/v1/admin/*` and preserves locked `sw-api-v1` `UserSummary` schema; contract proposal documented in FE outbox; FE `LabProvider.tsx` untouched. |
| `INT-005` | — | `SHARED` | **`FE_ONLY`** | BE already advertises `writing.task1.scoring` as `unavailable` and returns `403 feature_unavailable`; FE `WritingDesk.tsx` submit-button gating untouched. |
| `INT-006` | — | `SHARED` | **`FE_ONLY`** | Next.js rewrite vs `NEXT_PUBLIC` API base resolution lives in `apps/web/**`; BE production cookie/origin posture hardened in `OPS-001`. |
| `INT-007` | — | `SHARED` | **`FE_ONLY`** | `apps/web/tests/unit/sw-api-v1.test.ts` Git object dependency & FE Playwright labels live in `apps/web/**` and `docs/lanes/fe/**`. |
| `INT-008` | — | `SHARED` | **`RETESTED`** | Registered `CORSMiddleware` outermost and bounded chunked streams so `422 payload_too_large` carries CORS headers for allowlisted origins. |
| `OPS-001` | — | `BE` | **`RETESTED`** | Added fail-closed `Settings` validator for `production`/`staging`/`prod` (`COOKIE_SECURE=true`, fixture disabled, non-default DB password) and guarded `seed-dev-users` outside `development`/`dev`/`test`/`review`. |
| `OPS-002` | — | `BE` | **`RETESTED`** | Clarified in `docs/lanes/be/plan.md` and `app/worker.py` that `python -m app.worker` (SQL transactional-outbox DB-polling runner) is the active runtime consumer. |
| `SEC-001` | — | `BE` | **`ALREADY_FIXED_ON_TIP`** | Verified `4/4` guards (`SEC-GUARD-01`..`04`) on `95a4aec` and post-patch (`13/13` in `test_remediation_security_guards.py`): reverse-order materialization identity, cross-user BOLA `404`, post-logout `401`, and full-body idempotency conflicts. |

---

## 3. Residual Risks & Operational Gates

1. **PostgreSQL 16 Multi-Process Concurrency (`BE-008` / `BE-010`)**: Marked `PARTIAL` (`IMPLEMENTED / PG_RUNTIME_BLOCKED`). Before multi-worker production rollout, start PostgreSQL 16 and execute `SW_TEST_POSTGRES_DSN="postgresql+asyncpg://.../scoring_sw_test" uv run --project apps/api pytest -m postgres` to confirm live `FOR UPDATE` / `SKIP LOCKED` barrier tests.
2. **Closed Calibration & Cloud Gates (`BE-001` / `BE-002` / `BE-011` / `BE-012`)**: `VERIFIED_CALIBRATION_ARTIFACTS` is empty (`0` human calibration cohorts) and `0` cloud API keys are present; Mock mode, `quality="calibrated"`, Task 1, Speaking, and Privacy self-service remain fail-closed.
3. **Cross-Lane Frontend Integration (`FE-001`..`FE-006`, `INT-001`..`INT-007`)**: Handed off via `docs/lanes/be/outbox/OUTBOX-FE-REMEDIATION-CANDIDATE.md` and external bundle `D:\Code Web\be-candidate-20261207\`.
