# Capabilities Truth Matrix (`sw-api-v1`)

> **Honesty Policy**: Capabilities reported here and via `GET /api/v1/capabilities` distinguish contract definition (`B0`), planned runtime implementation (`B2`–`B5`), feature-gated schemas, and unconfigured cloud providers (`docs_only`). Zero secrets or fabricated provider quotas are exposed.

## 1. Feature Matrix (Milestone B0 Checkpoint)

| Feature ID | Skill / Task | B0 Status | Target Milestone | Reason / Scope Notes |
| --- | --- | --- | --- | --- |
| `auth.invitation_session` | Platform | `unavailable` (Contract Ready) | `B2` (`ready` in loopback) | OpenAPI 3.1 contract locked (`/api/v1/auth/csrf`, `login`, `logout`, `me`); FastAPI cookie + CSRF implementation lands in B2. |
| `writing.task2.scoring` | Writing / Task 2 | `unavailable` (Contract Ready) | `B2`–`B3` (`ready` / `experimental`) | Primary vertical (`TR`, `CC`, `LR`, `GRA`), blind rubric protocol + deterministic 0-based Unicode code-point verifier lands in B2/B3. |
| `writing.task1.scoring` | Writing / Task 1 | `unavailable` (Feature-Gated) | Schema-ready only | `TA`, `CC`, `LR`, `GRA` criteria supported in `openapi.json`; runtime intentionally gated in v1. |
| `speaking.assessment` | Speaking / Full | `unavailable` (Feature-Gated) | Schema-ready only | `FC`, `LR`, `GRA`, `P` + millisecond `AudioEvidence` on raw audio defined in `openapi.json`; runtime gated in v1. |
| `disputes.intake` | Platform | `unavailable` (Contract Ready) | `B2`–`B3` (`ready` in loopback) | Supports `self_report`, `human_same_submission`, and `observable_error` without auto-inflating predicted bands. |

## 2. Provider Matrix (Host Environment Snapshot)

| Provider ID | Modality | B0 Status | Requires `consent.cloud_text` | Supports BYOK | Truthful Runtime Reason |
| --- | --- | --- | --- | --- | --- |
| `deterministic-synthetic-stub` | `text` | `experimental` (Planned B2) | `false` | `false` | Local deterministic test/fixture engine for contract, offset, and pipeline verification; never marketed as a calibrated IELTS examiner. |
| `groq` | `text` / `audio_asr` | `unavailable` | `true` | `true` | No `GROQ_API_KEY` present in environment; researched as `docs_only`. |
| `gemini` | `text` | `unavailable` | `true` | `true` | No `GEMINI_API_KEY` present in environment; researched as `docs_only`. |
| `openrouter` | `text` | `unavailable` | `true` | `true` | No `OPENROUTER_API_KEY` present in environment; researched as `docs_only`. |
| `azure-speech` | `pronunciation` | `unavailable` | `true` | `false` | No `AZURE_SPEECH_KEY` present in environment; Speaking runtime feature-gated. |

## 3. Contract Lock Reference
- `contract_version`: `sw-api-v1`
- `openapi_path`: `packages/contracts/openapi.json`
- `sha256`: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`
