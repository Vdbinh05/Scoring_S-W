# BE-TO-FE-OUTBOX-V2.md — Backend `sw-api-v2` Contract & Integration Package for Frontend Lane

- **Date**: `2026-12-09`
- **From**: Backend Lane (`Campaign 22 — Custom Practice`, base `c5a763738a28e991667352f194f907ff43bdd1be`, branch `feat/be-custom-practice-c22`)
- **To**: Frontend Lane (independent FE session — **zero FE files modified by BE; `FE_V2_INTEGRATION=PENDING_FE_ACK`; `CUSTOM_PRACTICE_FE=NOT_STARTED`**)
- **Frozen `sw-api-v1` OpenAPI (`packages/contracts/openapi.json`)**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (`50,112` bytes, `10` paths / `10` operations, `30` examples — **100% preserved**)
- **Previous C21 `sw-api-v2` OpenAPI**: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8` (`33` path keys / `39` operations; lock `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2`)
- **Locked C22 `sw-api-v2` OpenAPI (`packages/contracts/v2/openapi.json`)**: `23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd` (**`34` path keys / `43` operations**, `33` verified examples)
- **Locked `contract-v2.lock` SHA-256**: `119b0e686648536716bf4ea97a5ef49e8d9c6e24dbc73880009bc0cbadb9eb3e`
- **Generated TypeScript Types (`packages/contracts/v2/generated/sw-api-v2.types.ts`)**: `46bb0d59f3cb4377cbbd2a00ca307ddab2b102155de1419ceef56795b1ff9f20`
- **Generated JSON Schemas (`packages/contracts/v2/generated/sw-api-v2.schemas.json`)**: `1d265ddd7bfaa4616bc96c86fead577670a0717db54fb3f7084b3301aa60f37e`
- **Contract Changelogs & Detailed Custom Practice Guide**: `packages/contracts/v2/CHANGELOG-C22.md`, `docs/lanes/be/outbox/BE-TO-FE-OUTBOX-22.md`

## 1. Key Campaign 21-LQ & Campaign 22 Contract & Behavioral Guarantees for FE
1. **Body Limits (`C13-FE-01`)**: `GET /api/v2/capabilities` publishes `endpoint_limits_bytes` (`default_json_bytes=65536`, `visual_asset_upload_bytes=5242880`, `audio_artifact_upload_bytes=26214400`).
2. **Speaking Audio Multipart Upload (`T18` / `C22-22B`)**: `POST /api/v2/speaking/audio-artifacts` (`multipart/form-data`) requires BOTH `file` and `part` (`"part1" | "part2" | "part3"`), plus optional `question_id`, `question_version`, `source_recording`, `custom_question_id`, `question_item_id`, `question_text`, or alternate `metadata_json`. Missing `part` returns HTTP `422 validation_error`.
3. **Runtime Published OpenAPI Parity (`T19` / `C22-22D`)**: `GET /openapi.json` publishes the route-parity-verified canonical `sw-api-v1` (10/10) + `sw-api-v2` (34/43) OpenAPI 3.1.0 schema including both multipart bodies, `cookieAuth` + `csrfHeader` security schemes, required headers (`X-CSRF-Token`, `Idempotency-Key`), and error envelopes.
4. **Honest Null / Partial / Terminal Scoring Semantics (`T04`, `T07`, `T08`, `T09`, `C22-22A/B`)**:
   - Academic Task 1 without verified visual grounding (`missing_visual_incomplete` or `unverified_incomplete`, including missing/blank visual, unbound caller `structured_visual_context`, or synthetic fixture visual extraction) returns `quality="incomplete"`, `TA=null`, `overall_estimate=null` while preserving `CC`/`LR`/`GRA`.
   - Speaking assessments without a validated acoustic Pronunciation rubric return `quality="incomplete"`, `P=null`, `overall_estimate=null` while preserving `FC`/`LR`/`GRA`, `pa_summary`, and verified `azure_pa_unscripted` audio evidence separately.
   - Single-question Speaking practice (`assessment_scope="single_question"`) ALWAYS keeps `overall_estimate=null`, emits limitation `single_question_speaking_practice_only`, and NEVER returns `quality="calibrated"`. Part 2 cue cards require `assessment_scope="single_part"` (`422 part2_cue_card_must_be_single_part`).
   - Untimed ASR responses keep `segments=[]`, `words=[]`, and emit zero fabricated timed `asr_transcript` evidence items while preserving `raw_text` / `normalized_text`.
   - Full Writing `1:2` composite (`POST /api/v2/writing/composites`) weights exact unrounded criterion means and rounds once (`is_four_skill_ielts_overall=false`), with UTC RFC3339 `created_at` on both POST and GET.
5. **Custom Practice & My Question Bank (`C22-22A/B/C`)**:
   - Owner-scoped custom questions via `GET/POST /api/v2/questions` and `GET/PATCH/DELETE /api/v2/questions/{question_id}` (`source="catalog" | "custom"`, `MAX_CUSTOM_QUESTIONS_PER_USER=200`; catalog edits/deletes return `403 catalog_question_read_only`; foreign custom IDs return `404 not_found`).
   - Submissions freeze an immutable `prompt_snapshot` so later edits/archives/deletions of custom questions never alter history.
   - `writing.prompt_ocr` is explicitly `status="unavailable"` (`OCR_AUTO=UNAVAILABLE`); use manual paste/transcription or client-side `.txt` text import.
6. **Privacy Scope & Limitations (`T13`, `T17`, `C22-22C`)**:
   - `POST /api/v2/privacy/export` is explicitly gated as **`metadata_only`** (`X-Privacy-Export-Scope: metadata_only`, `X-Privacy-Includes-Media: false`, `X-Privacy-Full-Media-Archive-Supported: false`; `/api/v2/capabilities` exposes `privacy.media_archive_export` as `status="unavailable"`), now including `custom_questions_count` and `custom_questions`. Requests explicitly asking for full media archive export fail closed with `422 media_archive_export_unsupported`.
   - `POST /api/v2/privacy/delete` durably deletes `user_questions` alongside learner data and returns `status="erased"` when all storage deletes succeed, or `status="pending_cleanup"` when storage unlink fails and compensation retry is queued.
7. **Learning Endpoint**: Use `GET /api/v2/vocabulary` (exact canonical path).

## 2. Canonical `sw-api-v2` Operation Index (`34` Path Keys, `43` Operations; all `33` C21 paths / `39` C21 ops preserved)
Generated deterministically from pinned `packages/contracts/v2/openapi.json` (`23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd`):

| Method & Path | `operationId` | `x-max-body-bytes` | Summary |
| --- | --- | ---: | --- |
| `POST /api/v2/admin/invitations` | `createAdminInvitationV2` | `65536` | Admin invitation management (capability-gated 503 capability_disabled until invitation self-service is enabled) |
| `GET /api/v2/admin/providers` | `getAdminProvidersV2` | `65536` | Return admin-only masked provider policy, circuit-breaker, queue, and calibration readiness status |
| `GET /api/v2/assessments` | `listAssessmentsV2` | `65536` | List owner-scoped cursor-paginated assessment history |
| `POST /api/v2/assessments` | `createAssessmentV2` | `65536` | Enqueue asynchronous rubric assessment job via transactional SQL outbox |
| `GET /api/v2/assessments/{assessment_id}` | `getAssessmentV2` | `65536` | Retrieve materialized v2 assessment with verified text/audio evidence, transcript/visual grounding, and provenance |
| `GET /api/v2/assessments/{assessment_id}/disputes` | `listAssessmentDisputesV2` | `65536` | List owned learner disputes on an assessment |
| `POST /api/v2/assessments/{assessment_id}/disputes` | `createAssessmentDisputeV2` | `65536` | Record immutable learner dispute without mutating original assessment |
| `GET /api/v2/auth/csrf` | `getCsrfTokenV2` | `65536` | Issue or refresh CSRF token |
| `POST /api/v2/auth/login` | `loginSessionV2` | `65536` | Authenticate user and return role-bearing session + preferences |
| `POST /api/v2/auth/logout` | `logoutSessionV2` | `65536` | Invalidate current session |
| `GET /api/v2/auth/me` | `getCurrentSessionV2` | `65536` | Return role-bearing user profile and preferences |
| `GET /api/v2/byok/connections` | `listByokConnectionsV2` | `65536` | List owner's masked Personal Azure Speech F0 BYOK connections and quota summaries |
| `POST /api/v2/byok/connections` | `upsertByokConnectionV2` | `65536` | Connect or rotate write-only Personal Azure Speech F0 BYOK key under region-bound AES-256-GCM AAD v2 |
| `GET /api/v2/byok/connections/{connection_id}` | `getByokConnectionV2` | `65536` | Inspect masked BYOK connection metadata and stable resource quota summary |
| `POST /api/v2/byok/connections/{connection_id}/disconnect` | `disconnectByokConnectionV2` | `65536` | Zeroize stored BYOK secret, block new jobs, and cancel owned queued/deferred jobs atomically |
| `POST /api/v2/byok/connections/{connection_id}/rotate` | `rotateByokConnectionV2` | `65536` | Rotate BYOK subscription key or shared opt-in without resetting stable resource quota ledgers |
| `POST /api/v2/byok/connections/{connection_id}/verify` | `verifyByokConnectionV2` | `65536` | Verify Personal Azure BYOK policy/F0 status (defaults to zero-outbound dry check unless verified & consented) |
| `GET /api/v2/capabilities` | `getCapabilitiesV2` | `65536` | Return runtime capabilities, prerequisites, OCR_AUTO=UNAVAILABLE status, and exact per-endpoint byte limits |
| `GET /api/v2/jobs/{job_id}` | `getJobStatusV2` | `65536` | Poll owned job lifecycle, pipeline stage, and ASR/PA substage status |
| `POST /api/v2/jobs/{job_id}/cancel` | `cancelJobV2` | `65536` | Cancel owned queued or deferred job atomically with outbox synchronization |
| `POST /api/v2/jobs/{job_id}/retry` | `retryJobV2` | `65536` | Re-queue eligible owned deferred/pre-dispatch-failed job (never blind-retrying post-dispatch ambiguity) |
| `POST /api/v2/privacy/delete` | `deleteMyAccountPrivacyV2` | `65536` | Execute step-up authenticated account erasure (incl. user_questions), private media unlink compensation, and session revocation |
| `POST /api/v2/privacy/export` | `exportMyPrivacyDataV2` | `65536` | Generate owner-scoped metadata_only export (incl. custom_questions) and persisted privacy receipt |
| `GET /api/v2/questions` | `listQuestionsV2` | `65536` | List catalog clean-room prompts and/or owner-scoped custom questions with filters and cursor pagination |
| `POST /api/v2/questions` | `createCustomQuestionV2` | `65536` | Create an owner-scoped custom Writing or Speaking question in My Question Bank (C22) |
| `GET /api/v2/questions/{question_id}` | `getQuestionV2` | `65536` | Get a catalog question or an owned custom question by ID (C22) |
| `PATCH /api/v2/questions/{question_id}` | `updateCustomQuestionV2` | `65536` | Update or archive/unarchive an owned custom question (catalog read-only -> 403) (C22) |
| `DELETE /api/v2/questions/{question_id}` | `deleteCustomQuestionV2` | `65536` | Delete an owned custom question (catalog read-only -> 403; preserves past attempt snapshots) (C22) |
| `POST /api/v2/speaking/audio-artifacts` | `uploadSpeakingAudioArtifactV2` | `26214400` | Upload private owner-bound Speaking audio artifact with optional question binding (<= 25 MiB) |
| `GET /api/v2/speaking/audio-artifacts/{audio_artifact_id}` | `getSpeakingAudioArtifactV2` | `65536` | Inspect owned private Speaking audio artifact metadata |
| `DELETE /api/v2/speaking/audio-artifacts/{audio_artifact_id}` | `deleteSpeakingAudioArtifactV2` | `65536` | Delete owned private Speaking audio artifact with outside-DB cleanup compensation receipt |
| `POST /api/v2/speaking/submissions` | `createSpeakingSubmissionV2` | `65536` | Store immutable Speaking Part 1/2/3, single-question, or Full Speaking submission referencing owned audio artifacts |
| `GET /api/v2/submissions` | `listSubmissionsV2` | `65536` | List owner-scoped cursor-paginated submission history |
| `GET /api/v2/submissions/{submission_id}` | `getSubmissionSnapshotV2` | `65536` | Read back immutable owned submission snapshot (incl. frozen prompt_snapshot) |
| `GET /api/v2/users/me/preferences` | `getUserPreferencesV2` | `65536` | Get account default consent & locale preferences |
| `PATCH /api/v2/users/me/preferences` | `updateUserPreferencesV2` | `65536` | Update account default consent & locale preferences (never mutates past submissions) |
| `GET /api/v2/vocabulary` | `listVocabularyV2` | `65536` | List learner vocabulary items (honestly gated 503 capability_disabled when ENABLE_LEARNING_FEATURES=false) |
| `POST /api/v2/writing/composites` | `createWritingCompositeV2` | `65536` | Compute and persist Full Writing 1:2 composite from compatible owned Task 1 + Task 2 assessments |
| `GET /api/v2/writing/composites/{composite_id}` | `getWritingCompositeV2` | `65536` | Retrieve owned Full Writing 1:2 composite result |
| `POST /api/v2/writing/submissions` | `createWritingSubmissionV2` | `65536` | Store immutable Writing Task 1 (GT/Academic) or Task 2 submission (catalog or custom, <= 65,536 bytes) |
| `POST /api/v2/writing/visual-assets` | `uploadWritingVisualAssetV2` | `5242880` | Upload private owner-bound Academic Task 1 chart/diagram image (<= 5 MiB) |
| `GET /api/v2/writing/visual-assets/{visual_asset_id}` | `getWritingVisualAssetV2` | `65536` | Inspect owned private visual stimulus metadata |
| `DELETE /api/v2/writing/visual-assets/{visual_asset_id}` | `deleteWritingVisualAssetV2` | `65536` | Delete owned private visual stimulus (409 visual_asset_in_use if active job references it) |

## 3. Verification Commands & Integration Status
- Validate v1 lock: `uv run --project apps/api python packages/contracts/validate.py` (`PASS`, `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`)
- Validate v2 lock & examples: `uv run --project apps/api python packages/contracts/v2/validate_v2.py` (`PASS`, `23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd`)
- Integration ACK Status: **`FE_V2_INTEGRATION=PENDING_FE_ACK`**, **`CUSTOM_PRACTICE_FE=NOT_STARTED`** (zero FE files touched by BE).

## 22R-FIX integration

The [22R-FIX outbox](BE-TO-FE-OUTBOX-22.md) has the runnable Custom Practice request examples and the full route matrix. Shared endpoints default to strict C21 representation, and Custom Practice clients send `X-SW-API-Profile: custom-practice-v1`. Uncorroborated private visual evidence remains incomplete. Follow the active outbox for these flows.
