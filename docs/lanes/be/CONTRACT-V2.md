# CONTRACT-V2.md — Canonical `sw-api-v2` Specification & Acceptance Matrix

- **Contract ID**: `sw-api-v2` (`OpenAPI 3.1.0`)
- **Canonical Spec**: `packages/contracts/v2/openapi.json` (SHA-256: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8`)
- **Lockfile**: `packages/contracts/v2/contract-v2.lock`
- **Generated TypeScript Artifact (BE-owned, outside FE tree)**: `packages/contracts/v2/generated/sw-api-v2.types.ts` (SHA-256: `deb16205e2ed2fddfd09fc4b57d372fdbbfe4c9e4c88e15bfb0b2f1c566153b7`)
- **Generated JSON Schema Bundle**: `packages/contracts/v2/generated/sw-api-v2.schemas.json` (SHA-256: `4486ed215c0d038c8899928d410f6115072dbcaf4da54f351d5d59290b0581af`)
- **Preserved `sw-api-v1` OpenAPI**: `packages/contracts/openapi.json` (`50,112` bytes, SHA-256: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` — **100% unchanged**)

## 1. Domain Terminology, Envelope & Byte Limits
- **Namespace Coexistence**: `/api/v1/*` remains frozen byte-for-byte. All v2 capabilities mount strictly under `/api/v2/*`.
- **Auth & CSRF**: `sw_session` (`HttpOnly`, `SameSite=Lax`) + `X-CSRF-Token` on every `POST`, `PATCH`, `DELETE`.
- **Idempotency & Replay**: `Idempotency-Key` (`1..128` visible ASCII) required on all resource-creating/transitioning `POST` routes. Identical `(user_id, route_key, idempotency_key, request_sha256)` replays the original status & body; mutated payload returns `409 idempotency_conflict`.
- **Anti-BOLA Ownership**: Foreign or non-existent user resources return `404 not_found`.
- **Exact Per-Endpoint Byte Limits (`x-max-body-bytes` & `/api/v2/capabilities.endpoint_limits_bytes`)**:
  - Default JSON endpoints (`/api/v2/writing/submissions`, `/api/v2/speaking/submissions`, `/api/v2/assessments`, `/api/v2/byok/*`, `/api/v2/privacy/*`, etc.): **`65,536` bytes (64 KiB)** (`65,537` bytes -> `422 payload_too_large` with CORS headers).
  - Visual stimulus upload (`POST /api/v2/writing/visual-assets`): **`5,242,880` bytes (5 MiB)** (`image/png`, `image/jpeg`, `image/webp` verified by magic bytes + header pixel dimensions).
  - Speaking audio artifact upload (`POST /api/v2/speaking/audio-artifacts`): **`26,214,400` bytes (25 MiB)** (`audio/wav`, `audio/ogg`, `audio/webm`, `audio/flac`, `audio/mpeg` verified by magic bytes + actual decoded duration).
- **Job State vs Assessment Quality**:
  - `JobState`: `queued | processing | deferred | succeeded | failed | cancelled` (plus `pipeline_stage`, `asr_status`, `pa_status`).
  - `AssessmentQuality`: `provisional | calibrated | incomplete | needs_human_review`.
  - Unassessed bands serialize strictly as `null` (**never `0`**); `is_four_skill_ielts_overall` is strictly `false`.
- **Outside-DB Media Compensation**: Deleting private media (`DELETE /api/v2/writing/visual-assets/{id}`, `DELETE /api/v2/speaking/audio-artifacts/{id}`, `POST /api/v2/privacy/delete`) never claims SQL transactions atomically unlink filesystem blobs; responses return explicit `storage_cleanup_state: "deleted" | "pending_compensation_retry"` (`pending_storage_compensations`) with retryable cleanup tombstones.

## 2. Operation Acceptance Matrix
| Package / Operation | Two Owners (BOLA) | Missing / Invalid Input | Stale / In-Flight Job | Replay / Conflict | Capability / Consent / Key Gate |
| --- | --- | --- | --- | --- | --- |
| **Writing Visual Assets & Submissions** (`POST /api/v2/writing/visual-assets`, `POST /api/v2/writing/submissions`) | User B reading/attaching User A `visual_asset_id` -> `404 not_found` | Polyglot/wrong magic bytes or `>5 MiB` -> `422`; Academic missing visual -> materializes `quality="incomplete"`, `TA=null`, `overall_estimate=null` | Immutable submission snapshot once created | Same key+body -> `201`; altered body -> `409 idempotency_conflict` | Cloud vision requires `consent.cloud_image=true` + verified multimodal provider; zero-key defers `missing_credentials` unless dev fixture opted in |
| **Full Writing 1:2 Composite** (`POST /api/v2/writing/composites`) | Foreign assessment ID -> `404 not_found` | Missing task, `incomplete` component, module or rubric/protocol mismatch -> `422 composite_component_ineligible` | Unmaterialized assessment -> `409 result_not_ready` | Deterministic replay `201` / `409` on mismatch | `(T1 + 2*T2)/3` rounded once via `sw-rounding-v1`; `is_four_skill_ielts_overall=false` |
| **Speaking Audio & Submissions** (`POST /api/v2/speaking/audio-artifacts`, `POST /api/v2/speaking/submissions`) | Foreign `audio_artifact_id` or wrong `part` -> `404` / `422 part_artifact_mismatch` | Truncated WAV/MP3/WebM video or `>25 MiB` -> `422`; undecodable Ogg duration -> `pa_short_audio_eligible=false` (`ineligible`), never bypasses `30s` PA limit | Cancel queued/deferred -> `cancelled`; post-dispatch expired lease -> `failed` (`post_dispatch_lease_expired_ambiguous`, `20s`/actual unknown usage held, `0` blind retry) | Same key+body -> `201`; altered -> `409` | `consent.cloud_audio=true` mandatory for Groq Whisper (`10s` min billed floor) & Azure PA; missing PA -> `P=null`, `overall_estimate=null`, `incomplete` |
| **Personal Azure BYOK** (`/api/v2/byok/connections*`) | User B read/rotate/verify/disconnect or job execution -> `404` / `cross_user_key_borrowing_forbidden`; Admin sees metadata mask `****` only | `tier != "F0"`, `enable_paid_prosody=true`, IP literal or non-Azure host -> `422` | Disconnect cancels `queued`/`deferred` via atomic `UPDATE ... RETURNING id` and stamps only matching `OutboxEvent` rows; in-flight job fenced cleanly | Rotate increments `key_version` without resetting `stable_resource_key` quota | Unverified F0 SKU (`f0_tier_verified=false`) keeps `outbound_gate_status="blocked_unverified_f0_tier"` (`0` live outbound) |
| **History, Admin & Privacy** (`/api/v2/submissions`, `/api/v2/assessments`, `/api/v2/admin/*`, `/api/v2/privacy/*`) | Cursor history strictly filtered by `user_id`; non-admin on `/api/v2/admin/*` -> `403 forbidden` | Wrong `current_password` or `confirm_phrase` on privacy delete -> `403` / `422` | Privacy delete cancels active/pending owner jobs before cascade delete | Idempotent export/delete receipt | `/api/v2/vocabulary` (when learning flag off) & `/api/v2/admin/invitations` return honest `503 capability_disabled` |
