# Synthetic UI fixtures

**synthetic_input; not an accuracy measurement**

These are UI-design specimens. Each payload uses the actual snapshot's HTTP JSON shape and was validated against its locked OpenAPI response or request schema. Non-wire labels live in this index. All accounts and media are synthetic; fixture credential values are inert. CSRF values in captured profile responses were replaced.

Both legacy and extended fixtures use the current commit. The legacy profile is indicated by a missing header. Use the profile in the index when choosing a payload. The private visual examples use actual local OCR and fixture text scores. The processing, failed and quota fixtures were read from controlled states via the real serializer. The exact C22 quota reason and state were also historically observed in the F05 literal replay. The 15 [synthetic PNGs](synthetic-visuals/reference.json) match the supplied gold hashes.

[Machine index](INDEX.json) · [Runtime evidence](../evidence/) · [Contract examples](../contracts/)

| Fixture | Profile header value | Classification and evidence |
| --- | --- | --- |
| [api-profile-required.json](api-profile-required.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [assessment-enqueued.json](assessment-enqueued.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [assessment-history.json](assessment-history.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [audio-artifact.json](audio-artifact.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [cancelled-assessment.json](cancelled-assessment.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [capabilities.json](capabilities.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [chart-visual-asset.json](chart-visual-asset.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [complete-result.json](complete-result.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [custom-question.json](custom-question.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [empty-data.json](empty-data.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [failed-assessment.json](failed-assessment.json) | custom-practice-v1 | Schema verified · Controlled state through real serializer. Worker reason_code from runner.py. |
| [grounded-private-visual-result.json](grounded-private-visual-result.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [invalid-input.json](invalid-input.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [legacy-assessment-history.json](legacy-assessment-history.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [legacy-audio-artifact.json](legacy-audio-artifact.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [legacy-complete-result.json](legacy-complete-result.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [legacy-hidden-single-question.json](legacy-hidden-single-question.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [legacy-question-catalog.json](legacy-question-catalog.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [missing-pronunciation.json](missing-pronunciation.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [missing-visual-grounding.json](missing-visual-grounding.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [partial-result.json](partial-result.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [privacy-export.json](privacy-export.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [processing-assessment.json](processing-assessment.json) | custom-practice-v1 | Schema verified · Synthetic controlled DB state, real HTTP serializer. Not a worker timing observation. |
| [question-catalog.json](question-catalog.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [queued-assessment.json](queued-assessment.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [quota-exhausted.json](quota-exhausted.json) | custom-practice-v1 | Schema verified · Controlled state through real serializer. reason_code and failed state independently observed in C22R fixture probe. |
| [requests/speaking-full-c21.json](requests/speaking-full-c21.json) | omitted | Schema verified · Legacy V2 request adapted from the locked complete Speaking example. |
| [requests/speaking-part1-c21.json](requests/speaking-part1-c21.json) | omitted | Schema verified · Legacy V2 request adapted from the locked complete Speaking example. |
| [requests/speaking-part2-c21.json](requests/speaking-part2-c21.json) | omitted | Schema verified · Legacy V2 request adapted from the locked complete Speaking example. |
| [requests/speaking-part3-c21.json](requests/speaking-part3-c21.json) | omitted | Schema verified · Legacy V2 request adapted from the locked complete Speaking example. |
| [requests/speaking-single-question.json](requests/speaking-single-question.json) | custom-practice-v1 | Runtime verified and schema verified · Local ASGI submission input. Referenced IDs belong to the same synthetic run. |
| [requests/writing-task1-missing-visual.json](requests/writing-task1-missing-visual.json) | custom-practice-v1 | Runtime verified and schema verified · Local ASGI submission input. Referenced IDs belong to the same synthetic run. |
| [requests/writing-task1-private-visual.json](requests/writing-task1-private-visual.json) | custom-practice-v1 | Runtime verified and schema verified · Local ASGI submission input. Referenced IDs belong to the same synthetic run. |
| [requests/writing-task2.json](requests/writing-task2.json) | custom-practice-v1 | Runtime verified and schema verified · Local ASGI submission input. Referenced IDs belong to the same synthetic run. |
| [retry-queued.json](retry-queued.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [speaking-submission.json](speaking-submission.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [submission-history.json](submission-history.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [submission-snapshot.json](submission-snapshot.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [unsupported-api-profile.json](unsupported-api-profile.json) | unknown | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [unverified-private-visual-result.json](unverified-private-visual-result.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [user-profile.json](user-profile.json) | omitted | Schema verified · Runtime structure with emitted CSRF token replaced by an inert placeholder. |
| [visual-asset.json](visual-asset.json) | omitted | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [vocabulary-empty.json](vocabulary-empty.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
| [writing-submission.json](writing-submission.json) | custom-practice-v1 | Runtime verified · ASGI / SQLite / local fixture settings with Tesseract configured |
