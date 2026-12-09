# `sw-api-v2` Contract Changelog — Campaign 22 (Custom Practice Backend)

- **Previous C21 `packages/contracts/v2/openapi.json` SHA-256**: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8` (`33` paths / `39` HTTP operations, `26` examples; previous `contract-v2.lock` SHA-256 `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2`)
- **Current C22 `packages/contracts/v2/openapi.json` SHA-256**: `ce0e625ff15bad566bd0faa4afc99cf46afe6cc23562838b230ed411f5b447dc` (`34` paths / `43` HTTP operations, `33` examples)
- **Current C22 `packages/contracts/v2/contract-v2.lock` SHA-256**: `f8b0a35181f19eee35da70194b5fc5b4e633f97821a9f1b1c5aa6922b1fe825c`
- **Generated TypeScript Types (`packages/contracts/v2/generated/sw-api-v2.types.ts`)**: `febad365db06ed617a2c90638be52b5dfe7906d41b6e613c74bd0f9ce0e75a4a`
- **Generated JSON Schema Bundle (`packages/contracts/v2/generated/sw-api-v2.schemas.json`)**: `31b65dba9d09ee17bc553426dc47823751f408531a9a5e51d2bd531baeb4b70f`
- **Preserved `sw-api-v1` OpenAPI (`packages/contracts/openapi.json`)**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (`50,112` bytes, `10` paths / `10` operations — **100% byte-identical**)

## 1. Additive Route & Operation Changes (`33 -> 34` paths, `39 -> 43` HTTP operations)
All 33 C21 paths and 39 C21 HTTP operations are preserved without breaking changes. Added:
1. `POST /api/v2/questions` (`createCustomQuestionV2`, `x-max-body-bytes: 65536`, requires `cookieAuth`, `csrfHeader`, `Idempotency-Key`) — create an owner-scoped custom Writing or Speaking question in My Question Bank (cap `MAX_CUSTOM_QUESTIONS_PER_USER=200`).
2. `GET /api/v2/questions/{question_id}` (`getQuestionV2`, `x-max-body-bytes: 65536`) — inspect a catalog question (`source="catalog"`) or owned custom question (`source="custom"`); foreign/missing returns `404 not_found`.
3. `PATCH /api/v2/questions/{question_id}` (`updateCustomQuestionV2`, `x-max-body-bytes: 65536`, requires `cookieAuth`, `csrfHeader`) — edit or archive/unarchive an owned custom question; catalog questions fail closed with `403 catalog_question_read_only`; never mutates historical submission snapshots.
4. `DELETE /api/v2/questions/{question_id}` (`deleteCustomQuestionV2`, `x-max-body-bytes: 65536`, requires `cookieAuth`, `csrfHeader`) — hard-delete an owned custom question; catalog questions fail closed with `403 catalog_question_read_only`; historical submission snapshots remain intact via `prompt_snapshot_json`.

## 2. Additive Query Parameters, Request Fields, and Response Fields
- **`GET /api/v2/questions`**: added optional query parameters `source` (`all | catalog | custom`), `skill` (`writing | speaking`), `task`, `module` (`academic | general_training`), `include_archived`, `q` (search substring), `limit`, `cursor`; response includes `items`, `next_cursor`, `has_more`, and unified `QuestionBankItemV2` metadata (`source`, `title`, `speaking_context`, `tags`, `version_num`, `is_archived`, `archived_at`).
- **`PATCH /api/v2/questions/{question_id}`**: requires `cookieAuth`, `csrfHeader`, and `Idempotency-Key`.
- **`POST /api/v2/writing/submissions`**: added optional `prompt_title`, `custom_question_id`, `visual_prompt_transcription_confirmed` (`prompt` nullable when `custom_question_id` resolves from My Question Bank); derives `question_source` (`catalog | custom_saved | custom_inline`) server-side and freezes immutable `prompt_snapshot` on `SubmissionSnapshotV2Response`.
- **`POST /api/v2/speaking/audio-artifacts`**: added optional multipart fields `custom_question_id`, `question_item_id`, `question_text` (also accepted inside `metadata_json`); response exposes `custom_question_id`, `question_item_id`, `question_text_sha256`.
- **`POST /api/v2/speaking/submissions`**: added optional `assessment_scope` (`single_question | single_part | full_speaking`, orthogonal to `mode`), `prompt_title`, `custom_question_id`, and per-part `prompt` (nullable when resolved from saved bank), `question_item_id`, `questions` (`SpeakingQuestionItemV2[]` with `question_item_id`, `position`, `text`), `topic_context` (Part 3), `cue_card_topic`, `cue_card_bullets`, `preparation_seconds` (Part 2); enforces Part 2 cue card `single_part` (`422 part2_cue_card_must_be_single_part`) and audio-to-question binding; single-question speaking assessments keep `overall_estimate=null` with limitation `single_question_speaking_practice_only` and non-calibrated posture.
- **`GET /api/v2/capabilities`**: added `writing.prompt_ocr` capability entry (`status="unavailable"`, reason `OCR_AUTO=UNAVAILABLE` — manual paste/transcription fallback).
- **`POST /api/v2/privacy/export`**: added `custom_questions_count` and `custom_questions` (`QuestionBankItemV2[]`) inside the `metadata_only` export payload; `POST /api/v2/privacy/delete` durably deletes owned `user_questions`.
- **`DELETE /api/v2/writing/visual-assets/{visual_asset_id}`**: fails closed with `409 visual_asset_in_use` while an active (`queued` / `processing`) assessment job references the asset.

## Campaign 22R-FIX

The C22 artifact hashes above describe the superseded review candidate. The fixed OpenAPI SHA-256 is `23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd`, with 34 paths, 43 operations and 33 examples. `X-SW-API-Profile: custom-practice-v1` selects the extended representation on shared operations. C21 remains the default. The generated bundle resolves C21 public component pointers. The extended pathway enforces question-bound Speaking and keeps Academic TA null for unsupported private visuals.
