# Capabilities Truth Matrix (`sw-api-v1`)

> **Honesty Policy**: Capabilities reported here and via `GET /api/v1/capabilities` distinguish implemented loopback runtime (`B2`), feature-gated schemas, and unconfigured cloud providers (`docs_only` / `missing_credentials`). Zero secrets or fabricated provider quotas are exposed.

## 1. Feature Matrix (Milestone B2 Checkpoint)

| Feature ID | Skill / Task | B2 Status | Reason / Scope Notes |
| --- | --- | --- | --- |
| `auth.invitation_session` | Platform | `ready` | Invitation-only Argon2id accounts, `HttpOnly` + `SameSite=lax` cookie session with logout revocation, `X-CSRF-Token` validation, and explicit CORS allowlist active. |
| `writing.task2.scoring` | Writing / Task 2 | `unavailable` (0 providers) / `experimental` (fixture stub) / `ready` (live provider) | Raw byte-exact submission intake (`POST /api/v1/submissions`), transactional outbox + worker (`POST /api/v1/assessments`, `GET /api/v1/jobs/{id}`), clean-room `sw-rubric-v1` + 0-based Unicode code-point verifier (`GET /api/v1/assessments/{id}`) active. Reports `unavailable` (`missing_credentials`) when zero providers are configured; uncalibrated `mock` mode defers honestly (`mock_calibration_unavailable`). |
| `writing.task1.scoring` | Writing / Task 1 | `unavailable` (Feature-Gated) | `TA`, `CC`, `LR`, `GRA` criteria supported in `openapi.json`; rejected with `403 feature_unavailable` at runtime in v1. |
| `speaking.assessment` | Speaking / Full | `unavailable` (Feature-Gated) | `FC`, `LR`, `GRA`, `P` + millisecond `AudioEvidence` on raw audio defined in `openapi.json`; runtime intentionally feature-gated. |
| `disputes.intake` | Platform | `ready` | Owner-scoped, idempotent `POST /api/v1/assessments/{id}/disputes` active (`409 result_not_ready`, `422 unknown_evidence_id`, distinct `self_report` / `human_same_submission` / `observable_error` handling without mutating historical scores). |

## 2. Provider Matrix (Default Host Environment Snapshot — 0 Keys Set)

| Provider ID | Modality | Default Status (No Env Keys) | Requires `consent.cloud_text` | Supports BYOK | Truthful Runtime Reason |
| --- | --- | --- | --- | --- | --- |
| `groq` | `text` | `unavailable` | `true` | `true` | `missing_credentials`: `GROQ_API_KEY` not configured; real `httpx` adapter (`llama-3.3-70b-versatile`) + `retry-after` -> `deferred` implemented. |
| `gemini` | `text` | `unavailable` | `true` | `true` | `missing_credentials` (and `training_tier_blocked` on unpaid tier unless `ALLOW_TRAINING_TIER_PROVIDERS=true`); active Dec 2026 allowlist (`gemini-3.8-flash` etc.) enforced, deprecated `gemini-2.5-*` rejected. |
| `openrouter` | `text` | `unavailable` | `true` | `true` | `missing_credentials`: `OPENROUTER_API_KEY` not configured; strict `:free` allowlist + `provider: {"data_collection": "deny", "allow_fallbacks": false}` enforced. |
| `azure-speech` | `pronunciation` | `unavailable` | `true` | `false` | `missing_credentials` and Speaking pipeline is feature-gated. |
| `claude` | `text` | `unavailable` | `true` | `false` | `disabled_by_policy`: `ENABLE_CLAUDE_PROVIDER=false`. |
| `ollama_local` | `text` | `unavailable` | `false` | `false` | `disabled_by_policy`: `ENABLE_OLLAMA_LOCAL=false` (no local model pulled). |
| `deterministic-synthetic-stub` | `text` | Opt-in test/dev only (`experimental`) | `false` | `false` | Only active when explicitly injected in `pytest` or `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`; never silently substituted in production mode. |

## 3. Contract Lock Reference
- `contract_version`: `sw-api-v1`
- `openapi_path`: `packages/contracts/openapi.json`
- `sha256`: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`
