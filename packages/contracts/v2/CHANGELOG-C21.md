# `sw-api-v2` Contract Changelog — Campaign 21-LQ

- **Base Commit**: `5612d57169c0f65871a35ed79d80968bd81824f3`
- **Preserved `sw-api-v1` OpenAPI (`packages/contracts/openapi.json`)**: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e` (unchanged byte-for-byte)
- **Previous `sw-api-v2` OpenAPI SHA-256**: `2b653a4914ae7cbfbd1bd957fff9e31336cc29afd5085c0cbdc0f2c5a51e28f1`
- **New `sw-api-v2` OpenAPI SHA-256**: `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8`
- **New `contract-v2.lock` SHA-256**: `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2`
- **New `sw-api-v2.types.ts` SHA-256**: `deb16205e2ed2fddfd09fc4b57d372fdbbfe4c9e4c88e15bfb0b2f1c566153b7`
- **New `sw-api-v2.schemas.json` SHA-256**: `4486ed215c0d038c8899928d410f6115072dbcaf4da54f351d5d59290b0581af`

## Changes
1. **`C20-BE-B04` (`T18`)**: Updated `POST /api/v2/speaking/audio-artifacts` `multipart/form-data` request schema to require both `file` and `part` (`SpeakingPart`: `"part1" | "part2" | "part3"`), alongside optional `question_id`, `question_version`, `source_recording`, and alternate `metadata_json`.
2. **`C20-PRIV-01` (`T13` forward-compat)**: Extended `PrivacyDeleteReceiptV2Response.status` enum from `["erased"]` to `["erased", "pending_cleanup"]` so partial storage cleanup failures report `pending_cleanup` honestly without requiring a second v2 lock regeneration.
3. **`C20-BE-B05` (`T19`)**: Runtime published `/openapi.json` (`app.openapi()`) now publishes the route-parity-verified canonical v1 + v2 OpenAPI 3.1.0 specification with complete multipart request bodies, `cookieAuth`/`csrfHeader` security schemes, required headers (`Idempotency-Key`, `X-CSRF-Token`), and error response schemas.
