# CAPABILITIES-V2.md — `sw-api-v2` Feature, Provider & Prerequisite Matrix

- **`sw-api-v2` OpenAPI SHA-256**: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8`
- **Preserved `sw-api-v1` OpenAPI SHA-256**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`

## 1. Feature Capability & Prerequisite Graph
| Feature ID | Skill / Task | Local Fixture Dev Mode (`ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true`) | Default Zero-Key / Prod-Safe Posture | Live Cloud `ready` Prerequisites | `mock` / `calibrated` Prerequisites |
| --- | --- | --- | --- | --- | --- |
| `auth.invitation_session` | `platform` | `ready` | `ready` | Active (`UserSummaryV2.role` + `UserPreferencesDTO`) | N/A |
| `writing.task2.scoring` | `writing` / `task2` | `experimental` (`["daily"]`) | `unavailable` (intake queues & parks `missing_credentials`) | `>=1` verified free-only cloud text provider + `consent.cloud_text=true` (`>=2` distinct model families for `advanced`) | Locked blind double-rated human Task 2 cohort in `VERIFIED_CALIBRATION_ARTIFACTS` (currently **CLOSED**) |
| `writing.task1.scoring` | `writing` / `task1` | `experimental` (`["daily"]`, GT letter + grounded Academic visual; ungrounded Academic -> `incomplete`) | `unavailable` | Verified text provider (GT) + verified zero-training vision/structured extraction (`qwen/qwen3.8-27b` or verified Gemini paid/allowed tier) + `consent.cloud_image=true` | Locked human Task 1 GT & Academic cohort (currently **CLOSED**) |
| `writing.full_composite` | `writing` / `full_writing` | `experimental` (`["daily"]`) | `ready` for eligible materialized assessments | Same-owner compatible `task1` + `task2` assessments (`provisional`/`calibrated`, matching module/rubric/protocol) | Both components `calibrated` |
| `speaking.assessment` | `speaking` / `speaking_full`, `part1..3` | `experimental` (`["daily"]`, synthetic ASR + optional simulated PA; `P=null` when PA absent) | `unavailable` | Verified Groq Whisper ASR (`GROQ_API_KEY` + `GROQ_FREE_TIER_VERIFIED=true`) + `consent.cloud_audio=true` + verified Personal Azure F0 BYOK for `P` | Locked human Speaking cohort (currently **CLOSED**) |
| `byok.azure_speech` | `speaking` | `ready` when `BYOK_MASTER_KEY_B64` set (outbound gated until `f0_tier_verified`) | `unavailable` when `BYOK_MASTER_KEY_B64` unset | `BYOK_MASTER_KEY_B64` (32-byte base64 outside DB) + Azure Portal `F0` verification + `consent_cloud_audio=true` | N/A |
| `history.cursor_feed` | `platform` | `ready` | `ready` | Active owner-scoped cursor pagination | N/A |
| `privacy.self_service` | `platform` | `ready` (v2 `/api/v2/privacy/export` & `/delete`) | `ready` on v2 when `ENABLE_PRIVACY_SELF_SERVICE=true` (v1 `/api/v1/privacy/*` stays `503` per v1 lock) | Step-up password + `DELETE MY ACCOUNT` + storage compensation | N/A |
| `learning.question_bank` | `platform` | `ready` (clean-room synthetic prompts with provenance) | `ready` | Clean-room non-copyrighted prompts only | N/A |
| `learning.vocab_export` | `platform` | `unavailable` (`503` unless `ENABLE_LEARNING_FEATURES=true`) | `unavailable` | `ENABLE_LEARNING_FEATURES=true` | N/A |
| `admin.provider_registry` | `platform` | `ready` (`role=="admin"` only) | `ready` (`role=="admin"` only) | Admin session (`0` secrets or essay PII exposed) | N/A |
| `admin.invitation_management` | `platform` | `unavailable` (`503 capability_disabled`) | `unavailable` (`503 capability_disabled`) | Dedicated invitation workflow release | N/A |
