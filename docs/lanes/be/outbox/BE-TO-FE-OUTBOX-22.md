# Campaign 22R-F05 backend handoff for frontend

Backend base `c5a763738a28e991667352f194f907ff43bdd1be` (`overnight/be`). Frontend reference `cd0071349eb94251e3b5e782f05a513a1e896a8d` (`overnight/fe`, Modern Focus Lab v1). Paths for contracts, examples and runbooks below are relative to the backend checkout root.

`FE_V2_INTEGRATION=PENDING_FE_ACK` · `CUSTOM_PRACTICE_FE=NOT_STARTED` · `OCR_AUTO=UNAVAILABLE` · `LIVE_PROVIDER=NOT_TESTED` · `IELTS_ACCURACY=NOT_MEASURED` · `CALIBRATION=CLOSED` · `MOCK_LIVE=GATED` · `DEPLOY=NOT_TESTED`

Academic Task 1 can use private-upload evidence when local verification confirms a readable, matching visual. The supported scope is labeled single-series vertical bar charts and line graphs with linear axes, and numeric tables with distinct rows and columns. Synthetic practice scores in this handoff use fixture or mock text scoring. The private visual verifier reads the submitted pixels. See the F05 test ledger and support matrix for evidence and readiness.

## 1. Contract pins and choosing the V2 representation

| Contract or artifact | C21 base SHA-256 | 22R-FIX SHA-256 |
| --- | --- | --- |
| `packages/contracts/openapi.json` | `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` | `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` |
| `packages/contracts/v2/openapi.json` | `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8` | `23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd` |
| `packages/contracts/v2/contract-v2.lock` | `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2` | `119b0e686648536716bf4ea97a5ef49e8d9c6e24dbc73880009bc0cbadb9eb3e` |
| `packages/contracts/v2/generated/sw-api-v2.types.ts` | `deb16205e2ed2fddfd09fc4b57d372fdbbfe4c9e4c88e15bfb0b2f1c566153b7` | `46bb0d59f3cb4377cbbd2a00ca307ddab2b102155de1419ceef56795b1ff9f20` |
| `packages/contracts/v2/generated/sw-api-v2.schemas.json` | `4486ed215c0d038c8899928d410f6115072dbcaf4da54f351d5d59290b0581af` | `1d265ddd7bfaa4616bc96c86fead577670a0717db54fb3f7084b3301aa60f37e` |

V1 has 10 paths, 10 operations and 30 examples. V2 moves from 33 paths, 39 operations and 26 examples to 34 paths, 43 operations and 33 examples. Runtime `GET /openapi.json` publishes both namespaces, totaling 44 paths and 53 operations. The four added V2 operations are create, get, update and delete for Question Bank. The historical C22 outbox corresponds to rejected V2 spec SHA-256 `ce0e625ff15bad566bd0faa4afc99cf46afe6cc23562838b230ed411f5b447dc`. Use the pins above with this handoff.

- Omit `X-SW-API-Profile` on shared V2 routes for the strict C21 wire. Legacy generated names and public schema pointers such as `#/components/schemas/CreateSpeakingSubmissionV2Request` stay available. The default Questions list exposes the C21 catalog shape. Default history filters single-question attempts and their dependent resources before pagination, and direct lookups of those concealed resources return `404 not_found`.
- Send `X-SW-API-Profile: custom-practice-v1` on every shared route marked **supported** in the matrix when operating a Custom Practice workflow, including assessment, job, history, dispute and export follow-ups. Consume the extended types in the contract for these calls. A Custom Practice-only field or query parameter without the header returns `422 api_profile_required`. An unsupported header value on a shared route returns `422 unsupported_api_profile`. Negotiated responses use `Cache-Control: no-store`, and the CORS allowlist supports the header.
- Question Bank create and item routes use their one published representation with no profile header needed. The profile-enabled shared Questions list returns `{items, next_cursor, has_more}`.

## 2. Session, request headers and quota

1. Use `GET /api/v2/auth/csrf` before login. Send its token as `X-CSRF-Token` on `POST /api/v2/auth/login`. Retain the login response token for authenticated writes. The invitation-only login sets the default `sw_session` cookie with `HttpOnly` and `SameSite=Lax`. Use `credentials: "include"` for browser requests and `X-CSRF-Token` on authenticated `POST`, `PATCH` and `DELETE`.
2. For every row marked **required** below, send `Idempotency-Key` of 1–128 visible ASCII characters. A fresh UUID per learner action works. Preserve the exact intent, profile and key for a transport retry. Separate upload, submit, enqueue and deliberate retry actions each use a separate key. Missing key on a required submission route returns `400 bad_request`.
3. Use `Content-Type: application/json` for JSON. Send multipart with a browser `FormData` body and let the client attach the multipart boundary. Default caps are 65,536 bytes for JSON, 5,242,880 bytes per visual file and 26,214,400 bytes per audio file. Read advertised endpoint limits in `GET /api/v2/capabilities`. API errors use the `error.code`, `error.message`, `error.request_id` and `error.details` envelope.
4. Enqueue with `POST /api/v2/assessments` and the literal `assessment_create_v2_request.json` body `{"submission_id":"<accepted submission ID>"}`. The submission carries `mode`, for example `"daily"`. Adding `assessment_mode` to the assessment body returns `422 validation_error`. The `202` enqueue response supplies `job_id` and `assessment_id`. Poll `GET /api/v2/jobs/{job_id}`. On `succeeded`, fetch `GET /api/v2/assessments/{assessment_id}`. Stop normal polling on `failed` or `cancelled`. For `deferred`, show the reason and use `retry_after_seconds` when present.
5. Read `state` and `reason_code` from the job. The zero-key Speaking case with audio consent was `{"state":"deferred","reason_code":"missing_credentials"}`, with zero dispatch. The exhausted Speaking budget case was `{"state":"failed","reason_code":"quota_exhausted"}`, with zero new dispatch or usage. Treat those values as job status. Separate question attempts may each consume quota when providers are called. Preserve and display `pipeline_stage`, `asr_status` and `pa_status` for Speaking.

## 3. Frontend flows and result handling

### Writing

- Task 2 uses `task:"task2"`, `module:"academic"` with `task_subtype:"academic_essay"` or `module:"general_training"` with `task_subtype:"gt_essay"`, plus `mode`, prompt or compatible saved question, answer, and explicit consent. GT Task 1 uses `task:"task1"`, `module:"general_training"`, `task_subtype:"gt_letter"`, and a `gt_letter_context` containing `purpose`, `required_bullets` and `expected_register`. The literal GT request in §4 supplies all fields. Missing GT context in that inline flow returns `422 validation_error`.
- Submission creation is `POST /api/v2/writing/submissions` → `201`. Supply `custom_question_id` for a saved question or a `prompt` for inline practice. BE derives `question_source` as `catalog`, `custom_saved` or `custom_inline`, and returns it in the extended submission history and prompt snapshot. An input `question_source` field returns `422 validation_error`. Reuse catalog identifiers from the contract or Questions API when sending catalog practice.
- For a private Academic Task 1 visual, send the image as multipart field `file` (PNG/JPEG/WebP). Send a text form field named `metadata_json` with the literal value `{"stimulus_kind":"line_graph"}`. The returned `visual_asset_id` can be read back with `GET /api/v2/writing/visual-assets/{visual_asset_id}`, where `stimulus_kind` stays `line_graph`. Use that ID and `stimulus_source:"private_upload"` in the Writing request. Collect manual typed or pasted prompt text and set `visual_prompt_transcription_confirmed:true` after learner confirmation. Use the current prompt from the submission or saved item in history.
- An unsupported private upload yields `visual_grounding.grounding_status:"unverified_incomplete"`. Missing visual evidence yields `missing_visual_incomplete`. Both can give partial CC/LR/GRA feedback with `quality:"incomplete"`, the `TA` criterion's `band:null`, and `overall_estimate:null`. Show unassessed criteria as unavailable. When available, the worker checks the frozen prompt and asset identity, reads local image regions and verifies the chart or table structure. A valid result can be `grounded` with provisional TA and a Task 1 overall estimate. Display `visual_grounding.extraction_provenance` as a stable reason when the submission remains unverified. Private pie, map, process and mixed graphics keep partial feedback. A chart with unreadable, mislabeled, cropped or conflicting data can also return incomplete. Registered sources retain their own positive path.
- The approved source uses `stimulus_source:"approved_dataset"` with a registered `approved_stimulus_id`. The canonical registered Academic example in §4 has grounded, `provisional` fixture feedback. Structured visual claims need an exact match to canonical registered evidence to ground. Use the catalog wording, a verified equivalent, or an explicit source reference such as `Summarise the registered bar chart.` with the matching registered kind. A mismatched prompt returns `unverified_incomplete` with null TA and overall. For optional full Writing feedback use `POST /api/v2/writing/composites` with compatible materialized Task 1 and Task 2 assessment IDs. An incomplete Task 1 is ineligible for that composite. See `writing_composite_create_request.json` in the V2 examples.
- Render assessment evidence as 0-based Unicode code-point spans on the original text. Preserve CRLF and non-BMP characters when mapping offsets to the browser string. Null values represent unavailable bands. A single-task estimate is practice feedback. Respect `quality`, `limitations` and `is_four_skill_ielts_overall`.

### Speaking

1. For Part 1 or Part 3 single-question practice, keep the active question index and draft recording in FE state. Upload audio with `POST /api/v2/speaking/audio-artifacts` using the profile header, CSRF and an upload key. Send multipart `file` (WAV, OGG, WebM, FLAC or MP3), `part`, `question_item_id`, `question_text`, and `custom_question_id` when practicing a saved item. The multipart example in §4 uses individual form fields. Upload accepts up to 64 characters for the item ID and 2,000 for the question text. An ordered item's `text` has a 1,000-character limit.
2. Pass the exact selected question text as raw UTF-8 and preserve its whitespace, punctuation and Unicode normalization. BE computes `question_text_sha256` from those bytes and validates the persisted audio binding, part and saved question/item identity. Using `question_text` lets BE perform the hashing. Keep `parts[].prompt` and any supplied matching ordered item text consistent with the bound item. An unbound artifact or conflicting ordered item returns `422 audio_question_mismatch` in the replayed cases. An old binding against an edited saved question can return `422 stale_question_audio_mismatch` for a new submission.
3. Submit a single matching part with `task:"part1"` or `"part3"`, `assessment_scope:"single_question"`, the bound `audio_artifact_id`, a matching `question_item_id`, `mode`, and consent. Use the single-question request in §4 for the literal body. Part 2 cue-card practice uses `single_part` with one continuous response. The ordered Part 3 example uses `single_part` with an ordered question list. Part 2 with `single_question` returns `422 part2_cue_card_must_be_single_part`.
4. Poll the job and read the assessment as above. Single-question results carry `single_question_speaking_practice_only` and `overall_estimate:null`. They are ineligible for calibrated whole-skill feedback. Show `P:null` as unavailable when PA is absent, and show available PA evidence separately. A transcript with empty `segments` and `words` supports text display without clickable timestamps.
5. A learner's new attempt at the same question uploads fresh audio and uses new submission and enqueue keys. Advancing to the next question changes the binding and follows the same flow. Transport retries of a previously accepted submission reuse its existing key and request.

### Question Bank, replay and media deletion

- Use `GET /api/v2/questions?source=custom` with the profile header for the owner's bank. `source` accepts `all`, `catalog` and `custom`. The list also supports `skill`, `task`, `module`, `include_archived`, `q`, `limit` and `cursor`. Pass `next_cursor` back unchanged and use `has_more` to decide whether to fetch another page.
- Create with `POST /api/v2/questions` → `201` and store the returned `question_id`. Read with `GET /api/v2/questions/{question_id}`. Update using `PATCH` with its own key, for example `{"title":"Synthetic chart needs replacement"}`. Archiving uses `{"is_archived":true}`. Delete with `DELETE /api/v2/questions/{question_id}` and CSRF → `200`. Catalog items return `403 catalog_question_read_only` on update or delete. Foreign private items and attachments return `404 not_found`. The default owner limit is 200 custom questions.
- For Writing and Speaking, a previously accepted intent with the same owner, route, key, profile and request fields replays its original `201` and submission ID subject to the existing receipt and authenticated session. Tested cases include Writing after saved-question and visual deletion, and Speaking after saved-question edit and deletion. New attempts resolve the current references. A changed intent or profile on a reused key returns `409 idempotency_conflict` when the request passes profile and schema validation. Omitting the profile from a custom-only payload returns `422 api_profile_required`, including on replay. A new request that refers to a deleted question returns `404 not_found`. Preserve which optional fields were supplied when replaying.
- Deleting a visual with an active queued or processing job returns `409 visual_asset_in_use`. Successful deletion makes media lookup return `404` and moves every saved question sharing that visual to `stimulus_source:"none"`, `visual_asset_id:null`. Title-only edits still return `200`, and new submissions with only the saved question reference can be accepted with `201` and receive missing-visual feedback. To restore the private attachment, patch both `stimulus_source:"private_upload"` and the replacement `visual_asset_id`.
- Submission `prompt_snapshot` and materialized historical feedback retain the accepted snapshot and provenance after edits or deletion. A historical asset ID can still appear as provenance even after the media is gone. Render history from `GET /api/v2/submissions` and `GET /api/v2/submissions/{submission_id}`.
- Optional `.txt` import can read and preview text entirely in the browser before sending a normal JSON request. OCR is unavailable (`writing.prompt_ocr` is reported as `unavailable`). Use manual paste or transcription for chart prompt text.
- For configured deployments, the existing capabilities features list exposes `writing.task1.private_visual_verification`. Its readiness applies to local image facts. Scoring separately requires an examiner. With local verification enabled, use `cloud_image:false` for the upload workflow. If a cloud text examiner is selected, collect `cloud_text:true` for the answer and verified textual facts. The worker sends no image bytes through that path.

### Consent, cancellation, BYOK and privacy

- Send explicit per-submission Writing consent `{cloud_text,cloud_image}` or Speaking consent `{cloud_text,cloud_audio}`. Settings at `/api/v2/users/me/preferences` provide defaults for future requests. An accepted submission carries its own consent snapshot. The API has no operation to revoke consent on an already accepted submission, and general in-flight consent revocation is `NOT_TESTED`.
- Missing modality consent blocks that cloud dispatch. Cancel queued work with `POST /api/v2/jobs/{job_id}/cancel` using its own key and the same profile for Custom Practice. Queued cancellation transitions the job to `cancelled` without dispatch. A deferred or failed job is a separate state for the client to display.
- Personal Azure Speech F0 BYOK keys are write-only server credentials. Use `/api/v2/byok/connections` for owner management and keep keys out of frontend persistence. The worker gates Azure dispatch on a verified owned F0 connection and audio consent. Disconnect revokes the server-side key and cancels related queued/deferred jobs. The BYOK fence is specific to that connection.
- Use `POST /api/v2/privacy/export` with the extended profile for a metadata-only export containing custom question metadata. Use `POST /api/v2/privacy/delete` for account erasure with the contract's confirmation fields. Both require CSRF and an idempotency key.

## 4. Canonical request files

Read the JSON directly from `packages/contracts/v2/examples/`. Replace only placeholder IDs with IDs returned by earlier calls. The replay harness uses fixture files and mock transports. Run the flows under the profile and header rules above.

| Request file | Route and setup |
| --- | --- |
| `writing_submission_gt_request.json` | `POST /api/v2/writing/submissions` → 201. The request supplies the entire GT letter context. |
| `writing_custom_submission_request.json` | `POST /api/v2/writing/submissions` → 201. Upload the graph and create its owned Academic Task 1 bank item first. Insert the returned `visual_asset_id` and `question_id` as `custom_question_id`. For the bank create, use the request's `module`, `task`, `task_subtype`, `prompt` and `stimulus_source`, add `skill:"writing"`, use its `prompt_title` as `title`, and supply the same visual ID. |
| `writing_submission_academic_visual_request.json` | `POST /api/v2/writing/submissions` → 201. Uses a registered stimulus and includes Unicode/CRLF answer evidence for the fixture. |
| `question_bank_create_request.json` | `POST /api/v2/questions` → 201. The file creates the saved Part 1 set used for the binding flow. |
| `speaking_single_question_submission_request.json` | `POST /api/v2/speaking/submissions` → 201. Replace `custom_question_id` and the part's `audio_artifact_id` with IDs from bank creation and the bound upload. |
| `speaking_part2_cue_card_submission_request.json` | `POST /api/v2/speaking/submissions` → 201. Upload Part 2 audio and substitute its artifact ID. |
| `speaking_part3_ordered_submission_request.json` | `POST /api/v2/speaking/submissions` → 201. Upload Part 3 audio and substitute its artifact ID. |
| `assessment_create_v2_request.json` | `POST /api/v2/assessments` → 202. Substitute the accepted `submission_id`. |

The two tested multipart bodies can be assembled with browser `FormData`. Use the saved item's exact text for `item.text`.

```js
const visual = new FormData();
visual.append("file", chartFile, "synthetic-line.png");
visual.append("metadata_json", '{"stimulus_kind":"line_graph"}');

const speech = new FormData();
speech.append("file", recordingFile, "synthetic-q1.wav");
speech.append("part", "part1");
speech.append("custom_question_id", savedQuestionId);
speech.append("question_item_id", item.question_item_id);
speech.append("question_text", item.text);
```

Send `visual` to `POST /api/v2/writing/visual-assets` and `speech` to `POST /api/v2/speaking/audio-artifacts`. Both return `201`. The Speaking upload uses the profile header. Both uploads use CSRF and a key.

## 5. Local validation and smoke

Run these from the backend checkout root. The codegen command writes the lock and generated outputs from the pinned OpenAPI and canonical examples. See `docs/lanes/be/RUN-LOCAL-BE.md` for disposable database setup, migrations, invitation seed, and starting the loopback API and outbox worker.

```powershell
uv sync --locked --project apps/api
uv run --project apps/api python -B packages/contracts/v2/generate_v2.py
uv run --project apps/api python -B packages/contracts/validate.py
uv run --project apps/api python -B packages/contracts/v2/validate_v2.py
uv run --project apps/api python -B scripts/dev_smoke.py
uv run --project apps/api python -B scripts/live_smoke.py --dry-run
```

Campaign evidence is indexed in `TEST-LEDGER-F05-FINAL.md` in the isolated run directory. Run the published examples with the local API and SQL worker. Use the final PostgreSQL logs for locking, migration and rollback evidence.

## 6. Full V2 route matrix

The success column shows the published success response. The last column marks the shared routes that negotiate the C21 default or `custom-practice-v1`. All rows use the session and CSRF rules above where applicable.


| Method | Route | Success | Idempotency-Key | Extended profile |
| --- | --- | --- | --- | --- |
| POST | `/api/v2/admin/invitations` | 201 | required | — |
| GET | `/api/v2/admin/providers` | 200 | — | — |
| GET | `/api/v2/assessments` | 200 | — | supported |
| POST | `/api/v2/assessments` | 202 | required | supported |
| GET | `/api/v2/assessments/{assessment_id}` | 200 | — | supported |
| GET | `/api/v2/assessments/{assessment_id}/disputes` | 200 | — | supported |
| POST | `/api/v2/assessments/{assessment_id}/disputes` | 201 | required | supported |
| GET | `/api/v2/auth/csrf` | 200 | — | — |
| POST | `/api/v2/auth/login` | 200 | — | — |
| POST | `/api/v2/auth/logout` | 200 | — | — |
| GET | `/api/v2/auth/me` | 200 | — | — |
| GET | `/api/v2/byok/connections` | 200 | — | — |
| POST | `/api/v2/byok/connections` | 201 | required | — |
| GET | `/api/v2/byok/connections/{connection_id}` | 200 | — | — |
| POST | `/api/v2/byok/connections/{connection_id}/disconnect` | 200 | required | — |
| POST | `/api/v2/byok/connections/{connection_id}/rotate` | 200 | required | — |
| POST | `/api/v2/byok/connections/{connection_id}/verify` | 200 | required | — |
| GET | `/api/v2/capabilities` | 200 | — | — |
| GET | `/api/v2/jobs/{job_id}` | 200 | — | supported |
| POST | `/api/v2/jobs/{job_id}/cancel` | 200 | required | supported |
| POST | `/api/v2/jobs/{job_id}/retry` | 200 | required | supported |
| POST | `/api/v2/privacy/delete` | 200 | required | — |
| POST | `/api/v2/privacy/export` | 200 | required | supported |
| GET | `/api/v2/questions` | 200 | — | supported |
| POST | `/api/v2/questions` | 201 | required | — |
| DELETE | `/api/v2/questions/{question_id}` | 200 | — | — |
| GET | `/api/v2/questions/{question_id}` | 200 | — | — |
| PATCH | `/api/v2/questions/{question_id}` | 200 | required | — |
| POST | `/api/v2/speaking/audio-artifacts` | 201 | required | supported |
| DELETE | `/api/v2/speaking/audio-artifacts/{audio_artifact_id}` | 200 | — | — |
| GET | `/api/v2/speaking/audio-artifacts/{audio_artifact_id}` | 200 | — | supported |
| POST | `/api/v2/speaking/submissions` | 201 | required | supported |
| GET | `/api/v2/submissions` | 200 | — | supported |
| GET | `/api/v2/submissions/{submission_id}` | 200 | — | supported |
| GET | `/api/v2/users/me/preferences` | 200 | — | — |
| PATCH | `/api/v2/users/me/preferences` | 200 | — | — |
| GET | `/api/v2/vocabulary` | 200 | — | supported |
| POST | `/api/v2/writing/composites` | 201 | required | — |
| GET | `/api/v2/writing/composites/{composite_id}` | 200 | — | — |
| POST | `/api/v2/writing/submissions` | 201 | required | supported |
| POST | `/api/v2/writing/visual-assets` | 201 | required | — |
| DELETE | `/api/v2/writing/visual-assets/{visual_asset_id}` | 200 | — | — |
| GET | `/api/v2/writing/visual-assets/{visual_asset_id}` | 200 | — | — |
