# Cross-Lane Contract Proposal: `OUTBOX-CAMPAIGN-12-NEXT-CONTRACT` (`sw-api-v2`)

- **Date**: `2026-12-08`
- **Source Lane**: Backend (`Campaign 12 Phase C3`, branch `fix/m1-be-deep-12` @ `5612d57169c0f65871a35ed79d80968bd81824f3`)
- **Target Lane**: Frontend (`overnight/fe`, FE v3 reference `fd2f423245b93ba9d113b5ddbf06cb10dd74fdfa`) & Human Contract Governance Gate
- **Active Frozen Contract**: `sw-api-v1` (`packages/contracts/openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` — **100% UNTOUCHED**)
- **Proposal Status**: `RFC_READY_FOR_CROSS_LANE_APPROVAL` (zero public `sw-api-v1` schema mutations; live Task 1, Speaking, BYOK public surface, and Privacy self-service remain fail-closed until `sw-api-v2` lock & calibration gates pass)

---

## 0. Why Writing Task 1 Was Selected for the Campaign 12 `sw-api-v1` Opt-In Local Vertical Slice

1. **Canonical `sw-api-v1` Schema Compatibility**:
   - Frozen `packages/contracts/openapi.json` (`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) already defines `CreateSubmissionRequest.skill: ["writing"]`, `CreateSubmissionRequest.task: ["task2", "task1"]`, `FeatureCapability(id="writing.task1.scoring", task="task1")`, and `CriterionCode: ["TR", "TA", "CC", "LR", "GRA", "FC", "P"]`.
   - By contrast, **Speaking** is `CONTRACT_BLOCKED` at the public `sw-api-v1` HTTP boundary because `CreateSubmissionRequest.skill` enumerates only `["writing"]`, `CreateSubmissionRequest.consent` has only `cloud_text`, and `sw-api-v1` defines no multipart/binary audio upload endpoint.
2. **Strict Fail-Closed Default (`OPS-001` & Campaign 12 §4 C3)**:
   - `ENABLE_WRITING_TASK1_LOCAL_VERTICAL` defaults to `false` (and is forbidden in `production`, `staging`, and `prod`), keeping default `GET /api/v1/capabilities` at `status: "unavailable"`, `modes: []` and `POST /api/v1/submissions` (`task="task1"`) at `403 feature_unavailable`.
   - When opted in locally (`ENABLE_WRITING_TASK1_LOCAL_VERTICAL=true` + `ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`), Task 1 runs strictly in `mode="daily"` on `deterministic-synthetic-stub` (`0` cloud calls). General Training letters and inline-grounded Academic prompts evaluate `TA/CC/LR/GRA` (`quality="provisional"`), while Academic prompts referencing external charts/diagrams/maps without grounded source data fail closed honestly with `quality="incomplete"`, `TA.band=null`, `overall_estimate=null`, and `task1_visual_context_missing` + `missing_visual_source_cannot_verify_chart_data`.

To unlock multimodal Academic Task 1 charts, end-to-end Speaking audio + BYOK Pronunciation Assessment, paginated history/admin role discovery, and self-service privacy operations without breaking `sw-api-v1` clients, Backend proposes the additive **`sw-api-v2`** contract below (`BE-OUTBOX-01` .. `BE-OUTBOX-05`).

---

## 1. Versioning & Backward-Compatibility Strategy (`sw-api-v1` Preserved)

- **Side-by-Side Coexistence**:
  - `packages/contracts/openapi.json` (`sw-api-v1`, `/api/v1/*`) and `packages/contracts/contract.lock` remain frozen during the transition window so existing FE v3 (`WritingDesk.tsx`, `contracts.ts`) continues operating with zero breaking changes.
  - New and expanded schemas publish under `packages/contracts/v2/openapi.json` (`x-contract-id: "sw-api-v2"`, OpenAPI `3.1.0`) mounted under `/api/v2/*` with its own SHA-256 `contract-v2.lock` and example validation suite.
- **Shared Auth, CSRF, Idempotency, & Error Envelope**:
  - `/api/v2/*` reuses the existing `HttpOnly` + `SameSite=Lax` cookie session (`sw_session`), `X-CSRF-Token` mutation header, full-body SHA-256 `Idempotency-Key` enforcement, `X-Request-Id` correlation, bounded `O(1)` body drain on `422 payload_too_large`, and `ErrorEnvelope` structure.
- **Non-Negotiable Honesty Invariants Carried Forward**:
  - Unassessed bands serialize strictly as `null` (`BandScoreOrNull` in `[1.0..9.0]` step `0.5`, **never `0`**).
  - `overall_estimate` on any single-task or single-skill resource is **never** presented as a 4-skill IELTS Overall Band Score (`is_four_skill_ielts_overall: false`).
  - `TextEvidence` offsets remain 0-based inclusive/exclusive **Unicode code points** on the raw unmodified `answer` (`Array.from(answer).slice(start, end).join("") === quote`); `AudioEvidence` offsets remain 0-based integer **milliseconds** on the raw uploaded audio container (`0 <= start_ms < end_ms <= duration_ms`).

---

## 2. Proposed `sw-api-v2` Contract Deltas (`BE-OUTBOX-01` .. `BE-OUTBOX-05`)

### `BE-OUTBOX-01` — Academic Task 1 Visual Stimulus Intake, Grounded Chart Context, & Full Writing `1:2` Composite Resource

#### Endpoints
1. `POST /api/v2/writing/visual-assets` (`multipart/form-data` or raw binary with `Idempotency-Key` + `X-CSRF-Token`)
   - Stores an owner-scoped private chart/diagram/map image (`image/png`, `image/jpeg`, `image/webp`, `<= 5 MiB`, verified by magic bytes, dimensions bounded, stored in `PRIVATE_STORAGE_DIR` outside any static public web root).
2. `POST /api/v2/submissions`
   - Extends Writing `task="task1"` with `task1_subtype: "gt_letter" | "academic_report"`, optional `visual_asset_id` (UUID), optional `structured_visual_context` (table/series/stages metadata + `consent.cloud_visual: boolean`), while preserving raw verbatim `prompt` and `answer`.
   - **Hard Honesty Rule**: If `task1_subtype == "academic_report"` and both `visual_asset_id` and `structured_visual_context` (or grounded inline data) are absent, Backend MUST materialize `quality: "incomplete"`, `TA.band: null`, `overall_estimate: null`, and limitation `task1_visual_context_missing`.
3. `POST /api/v2/writing/composites` & `GET /api/v2/writing/composites/{composite_id}`
   - Computes single-skill Full Writing `1:2` band `(Task 1 + 2 * Task 2) / 3` (`sw-rounding-v1`: `.25 -> .5`, `.75 -> +1.0`) via `compute_full_writing_composite_from_assessments` **only** when both `task1_assessment_id` (`TA/CC/LR/GRA` non-null) and `task2_assessment_id` (`TR/CC/LR/GRA` non-null) belong to the current user, have `quality` in `["provisional", "calibrated"]`, and share matching `versions.rubric` and `versions.protocol`. Otherwise returns `422 composite_component_ineligible`.

#### Example Payloads (`BE-OUTBOX-01`)
```json
// POST /api/v2/writing/visual-assets -> 201 Created
{
  "visual_asset_id": "0193a5f0-4b10-7c20-9a11-001122334455",
  "media_type": "image/png",
  "byte_length": 184320,
  "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "stimulus_kind": "bar_chart",
  "created_at": "2026-12-08T09:00:00Z"
}
```

```json
// POST /api/v2/submissions (Academic Task 1) -> 201 Created (request)
{
  "skill": "writing",
  "task": "task1",
  "task1_subtype": "academic_report",
  "mode": "daily",
  "prompt": "The bar chart shows household solar adoption (%) across three regions in 2018, 2021, and 2024.",
  "answer": "Overall, solar uptake expanded in every region, with Central Valley maintaining the highest share...",
  "visual_asset_id": "0193a5f0-4b10-7c20-9a11-001122334455",
  "structured_visual_context": {
    "stimulus_kind": "table",
    "unit": "percent",
    "rows": [
      {"region": "North Coast", "y2018": 12, "y2021": 24, "y2024": 39},
      {"region": "Central Valley", "y2018": 18, "y2021": 29, "y2024": 44},
      {"region": "Highland Basin", "y2018": 7, "y2021": 9, "y2024": 14}
    ]
  },
  "consent": {
    "cloud_text": false,
    "cloud_visual": false
  },
  "locale": "vi"
}
```

```json
// POST /api/v2/writing/composites -> 201 Created
{
  "composite_id": "0193a5f2-7d90-7a12-8b34-5566778899aa",
  "skill": "writing",
  "rounding_version": "sw-rounding-v1",
  "task1_assessment_id": "0193a5f1-1111-7000-8000-111111111111",
  "task2_assessment_id": "0193a5f1-2222-7000-8000-222222222222",
  "task1_band": 6.5,
  "task2_band": 7.0,
  "writing_band_estimate": 7.0,
  "quality": "provisional",
  "is_four_skill_ielts_overall": false,
  "limitations": [
    {
      "code": "writing_skill_composite_only",
      "message": "writing_band_estimate combines Task 1 and Task 2 (1:2 weight) for Writing only and is NEVER a 4-skill IELTS Overall Band Score.",
      "message_vi": "writing_band_estimate chỉ gộp Task 1 và Task 2 theo tỷ lệ 1:2 cho riêng kỹ năng Writing, tuyệt đối KHÔNG phải điểm IELTS Overall 4 kỹ năng."
    }
  ]
}
```

---

### `BE-OUTBOX-02` — Speaking Audio Artifact Intake, Speaking Submissions (`part1 | part2 | part3 | full_speaking`), Async ASR + PA Job Pipeline, & `AudioEvidence`

#### Endpoints
1. `POST /api/v2/speaking/audio-artifacts`
   - Authenticated private audio upload (`audio/wav` 16 kHz 16-bit mono PCM preferred, `audio/ogg` Opus, `audio/webm` audio-only, or `audio/mpeg`; `<= 25 MiB` Groq free-tier limit enforced by `inspect_and_validate_audio_bytes()` in `services/storage/guards.py`, rejecting video containers, 0-frame WAVs, and invalid MPEG sync headers).
   - Records `duration_ms`, `sample_rate_hz`, `channels`, `pa_short_audio_eligible` (`duration_ms <= 30000` or server VAD chunk plan `<= 30.0s` per Azure REST short-audio PA limit), and `sha256`.
2. `POST /api/v2/speaking/submissions`
   - Accepts `skill: "speaking"`, `task: "part1" | "part2" | "part3" | "speaking_full"`, `mode: "daily" | "advanced" | "mock"`, `parts: [{part, prompt, audio_artifact_id}]`, `consent: {cloud_text: boolean, cloud_audio: boolean}`, and optional `byok_connection_id` (UUID owned by the authenticated user).
   - Enforces `evaluate_audio_provider_policy()` pre-dispatch: `consent.cloud_audio == true` is mandatory before any byte of learner audio reaches Groq Whisper (`speech_stt_audio` meter) or owner-scoped Azure Speech BYOK (`speech_pa_audio` meter).
3. `GET /api/v2/jobs/{job_id}` & `GET /api/v2/assessments/{assessment_id}`
   - Adds optional `pipeline_stage: "queued" | "asr_transcribing" | "pronunciation_assessing" | "rubric_scoring" | "finalizing"` alongside canonical `state` (`queued | processing | deferred | succeeded | failed | cancelled`).
   - Materializes `SpeakingTranscriptSummary` (`raw_segments` preserving fillers `um/uh` + pause durations vs `normalized_transcript`) and `AudioEvidence` (`kind: "audio"`, `criterion` in `["FC", "LR", "GRA", "P"]`, `start_ms`, `end_ms`, `transcript_quote`).
   - **Hard Pronunciation Honesty Rule**: Whenever raw audio, verified `AudioEvidence`, or valid acoustic Pronunciation Assessment output is absent (or `task != "speaking_full"` when full Speaking is requested), `P` MUST be `null` (never `0`, never linearly rescaled from Azure `0-100`), `overall_estimate` MUST be `null`, `quality` MUST be `"incomplete"`, and `limitations` MUST include `pronunciation_requires_audio_assessment`.

#### Example Payloads (`BE-OUTBOX-02`)
```json
// POST /api/v2/speaking/submissions -> 201 Created (request)
{
  "skill": "speaking",
  "task": "speaking_full",
  "mode": "daily",
  "parts": [
    {
      "part": "part1",
      "prompt": "Do you prefer commuting by public transport or private vehicle?",
      "audio_artifact_id": "0193a600-1001-7000-8000-000000000001"
    },
    {
      "part": "part2",
      "prompt": "Describe a public library or study space you enjoy visiting.",
      "audio_artifact_id": "0193a600-1002-7000-8000-000000000002"
    },
    {
      "part": "part3",
      "prompt": "How might municipal governments balance digital archives with physical community spaces?",
      "audio_artifact_id": "0193a600-1003-7000-8000-000000000003"
    }
  ],
  "consent": {
    "cloud_text": true,
    "cloud_audio": true
  },
  "byok_connection_id": "0193a601-2000-7000-8000-aaaaaaaaaaaa",
  "locale": "vi"
}
```

```json
// GET /api/v2/assessments/{assessment_id} (Speaking transcript-only fallback when BYOK PA is omitted) -> 200 OK
{
  "assessment_id": "0193a605-3000-7000-8000-bbbbbbbbbbbb",
  "submission_id": "0193a604-3000-7000-8000-cccccccccccc",
  "skill": "speaking",
  "task": "speaking_full",
  "quality": "incomplete",
  "overall_estimate": null,
  "criteria": [
    {"code": "FC", "band": 6.5, "rationale": "Sustains multi-turn discourse with occasional hesitation markers.", "rationale_vi": "Duy trì mạch nói đa lượt, đôi chỗ ngập ngừng tự nhiên."},
    {"code": "LR", "band": 6.5, "rationale": "Uses topic-relevant urban transit collocations.", "rationale_vi": "Sử dụng cụm từ vựng giao thông đô thị phù hợp."},
    {"code": "GRA", "band": 6.5, "rationale": "Produces a mix of simple and subordinate clauses.", "rationale_vi": "Kết hợp câu đơn và mệnh đề phụ thuộc."},
    {"code": "P", "band": null, "rationale": "Pronunciation withheld as null because acoustic Pronunciation Assessment was not executed.", "rationale_vi": "Điểm Phát âm (P) giữ là null do chưa chạy đánh giá âm học."}
  ],
  "evidence": [
    {
      "id": "ev-fc-1",
      "kind": "audio",
      "criterion": "FC",
      "start_ms": 1450,
      "end_ms": 6820,
      "transcript_quote": "Um I usually take the metro line because surface traffic is unpredictable."
    }
  ],
  "limitations": [
    {
      "code": "single_task_scope_only",
      "message": "overall_estimate reflects only this single Speaking assessment and is NEVER an official 4-skill IELTS Overall Band Score.",
      "message_vi": "overall_estimate chỉ ước lượng cho riêng bài Speaking này, tuyệt đối KHÔNG phải điểm IELTS Overall 4 kỹ năng."
    },
    {
      "code": "pronunciation_requires_audio_assessment",
      "message": "Pronunciation (P) cannot be inferred from text transcripts alone; band is null (incomplete).",
      "message_vi": "Không thể suy diễn tiêu chí Phát âm (P) chỉ từ văn bản; điểm được giữ là null (incomplete)."
    }
  ],
  "versions": {
    "rubric": "sw-rubric-v1",
    "protocol": "sw-blind-protocol-v1",
    "model": "asr=groq:whisper-large-v3-turbo;examiner_a=groq:openai/gpt-oss-120b",
    "calibration": null
  }
}
```

---

### `BE-OUTBOX-03` — Per-User Azure Speech BYOK Vault Endpoints (Write-Only Secret, Verify, Masked Status, Opt-In Revocation, Disconnect)

#### Endpoints
1. `POST /api/v2/byok/connections` (Create or rotate owner's `F0` Azure Speech connection; write-only `api_key` encrypted with AES-256-GCM under out-of-DB `BYOK_MASTER_KEY_B64` and region-bound AAD `sw-byok-v2|{user_id}|{connection_id}|azure_speech|{region}`; rejects `tier != "F0"`, `enable_paid_prosody == true`, and any non-official `*.stt.speech.microsoft.com` / `*.api.cognitive.microsoft.com` host; preserves `stable_resource_key` and `speech_stt_audio` / `speech_pa_audio` quota ledgers across key rotation while syncing `shared_f0_opt_in` revocation).
2. `GET /api/v2/byok/connections` & `GET /api/v2/byok/connections/{connection_id}` (Returns masked metadata `masked_key: "****"`, `guaranteed_pa: false`, `shared_f0_opt_in`, `key_version`, `status`, and current owner `speech_pa_audio` quota snapshot — **never** returns plaintext or ciphertext).
3. `POST /api/v2/byok/connections/{connection_id}/verify` (Owner-triggered dry connectivity check against `https://<region>.stt.speech.microsoft.com` with explicit `consent_cloud_audio: true`, recording `0` learner audio persistence).
4. `POST /api/v2/byok/connections/{connection_id}/disconnect` (Zeroizes `ciphertext_b64` and `nonce_b64`, sets `status: "disconnected"`, atomically cancels all owner `queued`/`deferred` jobs bound to `connection_id` with `reason_code: "byok_disconnected"`, and stamps `OutboxEvent.dispatched_at`).

#### Example Payloads (`BE-OUTBOX-03`)
```json
// POST /api/v2/byok/connections -> 201 Created (request)
{
  "region": "southeastasia",
  "resource_slug": "learner-personal-f0",
  "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
  "api_key": "<WRITE_ONLY_AZURE_F0_SUBSCRIPTION_KEY>",
  "tier": "F0",
  "enable_paid_prosody": false,
  "shared_f0_opt_in": false
}
```

```json
// POST /api/v2/byok/connections -> 201 Created (response)
{
  "connection_id": "0193a601-2000-7000-8000-aaaaaaaaaaaa",
  "provider": "azure_speech",
  "region": "southeastasia",
  "endpoint_host": "southeastasia.stt.speech.microsoft.com",
  "stable_resource_key": "azure_speech:southeastasia:learner-personal-f0",
  "tier": "F0",
  "shared_f0_opt_in": false,
  "guaranteed_pa": false,
  "masked_key": "****",
  "key_version": 1,
  "status": "active"
}
```

---

### `BE-OUTBOX-04` — Paginated Submission/Assessment History, `UserSummary.role` (`INT-004`), Account Consent Preferences (`FE-001`), & `/api/v2/admin/providers`

#### Endpoints
1. `GET /api/v2/auth/me` & `POST /api/v2/auth/login`
   - Adds authoritative `role: "user" | "admin"` to `UserSummary` (`INT-004`), eliminating FE email-prefix heuristics (`email.startsWith("admin")`).
2. `GET /api/v2/users/me/preferences` & `PATCH /api/v2/users/me/preferences`
   - Persists server-side per-account defaults (`default_cloud_text_consent: false`, `default_cloud_audio_consent: false`, `preferred_locale: "vi" | "en"`) so `FE-001` Settings toggles synchronize across browser sessions while per-submission `consent` remains immutable once submitted.
3. `GET /api/v2/submissions?cursor=<opaque>&limit=20&skill=writing&task=task2` & `GET /api/v2/assessments?cursor=<opaque>&limit=20`
   - Strictly owner-scoped (`WHERE user_id = :current_user_id`), cursor-paginated history ordered by `(created_at DESC, id DESC)`. List items include prompt preview, word/code-point count, latest `assessment_id`, `job_state`, `quality`, and `overall_estimate` without transferring 30,000-char raw essay bodies on list views.
4. `GET /api/v2/admin/providers`
   - Enforces `ctx.user.role == "admin"` (`401 unauthenticated` when logged out, `403 forbidden` for `role == "user"`). Returns masked provider policy truth (`evaluate_provider_policy`), circuit-breaker state (`closed | open | half_open`), and aggregate non-PII quota health (`0` secret values or user essay PII).

#### Example Payloads (`BE-OUTBOX-04`)
```json
// GET /api/v2/auth/me -> 200 OK
{
  "user": {
    "user_id": "0193a500-0000-7000-8000-000000000001",
    "email": "learner1@example.invalid",
    "display_name": "Learner One",
    "role": "user",
    "locale": "vi"
  },
  "preferences": {
    "default_cloud_text_consent": false,
    "default_cloud_audio_consent": false
  },
  "csrf_token": "8b7d4e2f9a1c6b3d0e5f8a2c4d6e8f0a",
  "expires_at": "2026-12-09T09:00:00Z"
}
```

```json
// GET /api/v2/assessments?limit=2 -> 200 OK
{
  "items": [
    {
      "assessment_id": "0193a5f1-2222-7000-8000-222222222222",
      "submission_id": "0193a5f0-9999-7000-8000-333333333333",
      "skill": "writing",
      "task": "task2",
      "mode": "daily",
      "job_state": "succeeded",
      "quality": "provisional",
      "overall_estimate": 7.0,
      "created_at": "2026-12-08T08:45:00Z",
      "materialized_at": "2026-12-08T08:45:04Z"
    }
  ],
  "next_cursor": "MjAyNi0xMi0wOFQwODo0NTowMFp8MDE5M2E1ZjEtMjIyMi03MDAwLTgwMDAtMjIyMjIyMjIyMjIy",
  "has_more": false
}
```

---

### `BE-OUTBOX-05` — Self-Service Privacy Export & Irreversible Account Erasure (`/api/v2/privacy/*`)

#### Endpoints
1. `POST /api/v2/privacy/export` (`X-CSRF-Token` + `Idempotency-Key`)
   - Generates an owner-scoped machine-readable JSON export bundle containing the authenticated user's profile, preferences, submissions (verbatim prompt & answer), assessments, criteria, evidence, disputes, quota usage events, and masked BYOK connection records (`ciphertext_b64` and `nonce_b64` explicitly excluded).
2. `POST /api/v2/privacy/erasure` (`X-CSRF-Token` + `Idempotency-Key` + step-up `current_password` verification + `confirm_phrase: "DELETE MY ACCOUNT"`)
   - Executes atomic step-up re-authentication, cancels in-flight/queued `AssessmentJob` rows, unlinks all owner private media files under `PRIVATE_STORAGE_DIR` (audio artifacts & Task 1 visual assets), zeroizes BYOK keys, deletes the `User` row (`ON DELETE CASCADE` across sessions, submissions, assessments, disputes, idempotency records, BYOK connections, and quota ledgers), clears the `sw_session` cookie, and emits a non-PII tombstoned audit counter.

#### Example Payloads (`BE-OUTBOX-05`)
```json
// POST /api/v2/privacy/erasure -> 200 OK (request)
{
  "current_password": "<CURRENT_USER_PASSWORD>",
  "confirm_phrase": "DELETE MY ACCOUNT"
}
```

```json
// POST /api/v2/privacy/erasure -> 200 OK (response)
{
  "erasure_receipt_id": "0193a610-9000-7000-8000-eeeeeeeeeeee",
  "status": "erased",
  "purged_private_artifacts": 4,
  "cancelled_jobs": 0,
  "session_revoked": true,
  "completed_at": "2026-12-08T09:15:00Z"
}
```

---

## 3. Frontend Migration Checklist (Upon Joint `sw-api-v2` Approval)

1. **Contract & Type Generation**:
   - Pin `packages/contracts/v2/openapi.json` + `contract-v2.lock` while keeping `sw-api-v1` types intact until all routes switch over.
   - Replace email-prefix admin checks in `LabProvider.tsx` with `UserSummary.role === "admin"` (`BE-OUTBOX-04` / `INT-004`).
   - Hydrate Settings consent toggles from `GET /api/v2/auth/me` (`preferences`) and persist mutations via `PATCH /api/v2/users/me/preferences` (`FE-001`).
2. **Writing Task 1 & Composite Desk**:
   - Gate Task 1 modes strictly via `isFeatureModeLiveReady(findFeature("writing.task1.scoring"), mode)`.
   - Surface subtype selector (`General Training Letter` vs `Academic Chart/Process`), attach chart images via `POST /api/v2/writing/visual-assets` when Academic visual mode is enabled, and render `quality === "incomplete"` (`TA: null`, `overall_estimate: null`) as an informational "Visual Source Required" banner rather than an error or `0.0` score.
   - Render `writing_band_estimate` from `POST /api/v2/writing/composites` with explicit "Writing Skill Only (1:2) — Not 4-Skill IELTS Overall" badge.
3. **Speaking & BYOK Desk**:
   - Collect separate `consent.cloud_audio` opt-in before uploading audio to `/api/v2/speaking/audio-artifacts`.
   - Ensure `getUserMedia` tracks stop deterministically on unmount (`FE-004`), upload `<= 25 MiB` validated containers, and render `AudioEvidence` timeline chips (`start_ms..end_ms`) alongside `P: null` honesty messaging when BYOK Pronunciation Assessment is not attached.
4. **History & Privacy Settings**:
   - Wire cursor pagination (`next_cursor`) on History views and replace disabled Privacy placeholders with `/api/v2/privacy/export` download and step-up password confirmation on `/api/v2/privacy/erasure`.

---

## 4. Mandatory Acceptance Gates Before Opening Any Live `sw-api-v2` Capability

No `sw-api-v2` feature may transition from `unavailable` / `experimental` to live `ready` (or `mock`) until **all** of the following gates pass:

| Capability | Required Pre-Open Verification Gates |
|------------|--------------------------------------|
| **Academic Task 1 Live Cloud (`ready`)** | `sw-api-v2` `visual_asset_id` contract locked; multimodal chart/vision adapter SSRF + privacy/tier allowlist verified (`0` training-tier leakage); grounded visual consistency verifier benchmarked on licensed human-scored Task 1 dataset via `sw-bench`. |
| **Speaking Daily (`ready`)** | `sw-api-v2` audio intake + `consent.cloud_audio` contract locked; VAD `<= 30s` chunking & temp-file RAII cleanup verified under crash tests; separate `speech_stt_audio` & `speech_pa_audio` PostgreSQL 16 `FOR UPDATE` multi-process concurrency suite (`pytest -m postgres`) **PASS** on live PG16; `P=null` enforced whenever acoustic PA is absent. |
| **Personal Azure BYOK (`supports_byok=true`)** | `BYOK_MASTER_KEY_B64` provisioned strictly via secret manager outside DB; live PG16 row-lock + disconnect job-cancellation tests **PASS**; log-redaction audit confirms `0` key/ciphertext leaks across `scoring_sw`, `httpx`, and `httpcore`. |
| **Mock Mode (`task1`, `task2`, or `speaking_full`)** | Clean-room blind double-rated human dataset (`calibration-double-rating-protocol.md`) locked and passing `sw-bench` leakage/QWK/MAE/signed-bias/slice-parity thresholds; `>= 2` independent verified cloud model families active; artifact registered in `VERIFIED_CALIBRATION_ARTIFACTS`. |
| **Privacy Export & Erasure (`ready`)** | End-to-end PostgreSQL 16 cascade + `PRIVATE_STORAGE_DIR` orphan-blob zero-residue test **PASS**; step-up password + CSRF + rate-limit brute-force protection verified. |
