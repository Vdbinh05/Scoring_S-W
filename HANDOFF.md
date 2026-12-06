# HANDOFF.md

## 1. Mục tiêu hiện tại
Hoàn tất commit & push Milestone B0 (`sw-api-v1` contract) + B1 (`sources.md`, `skills.md`) lên `origin/overnight/be` sau khi `@tester` đã kiểm chứng độc lập `PASS`, mở khóa ngay cho lane FE và chuẩn bị sang Milestone B2 (FastAPI + PostgreSQL/Alembic + Writing Task 2 vertical).

## 2. Vừa hoàn thành & Quyết định thiết kế
- Seeded `main` bằng 1 empty root commit duy nhất (`base_sha`: `f01dba49995254e49756b302c6425604c65174d4`), tách nhánh `overnight/be`.
- Khóa hợp đồng `sw-api-v1` (`packages/contracts/openapi.json`, OpenAPI 3.1.0, SHA-256: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`), `contract.lock`, 30 file `examples/` (gồm `unicode_crlf_submission.json` chứa emoji ngoài BMP + tiếng Việt NFD + `\r\n`), `capabilities.md`, `validate.py`, và `docs/lanes/be/outbox/contract-v1-ready.md`.
- `@tester` kiểm chứng độc lập đạt `PASS` toàn bộ B0; `@researcher` hoàn tất B1 (`docs/lanes/be/skills.md`, `docs/lanes/be/sources.md`).
- Chốt ràng buộc DB cho B2: `band IS NULL OR (band >= 1.0 AND band <= 9.0 AND mod(band*2, 1) = 0)` khớp tuyệt đối với `BandScoreOrNull` (`!= 0`), dùng `timestamptz`, đánh index mọi FK, tách riêng transaction ngắn khỏi lời gọi I/O ngoài.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Khi dùng `referencing.Resource.from_contents(openapi_doc)` với `jsonschema`, OpenAPI 3.1 root không có khóa `$schema` nên gây `CannotDetermineSpecification`; phải truyền tường minh `default_specification=DRAFT202012`.

## 4. Bước tiếp theo ngay lập tức
1. Chờ điều phối Milestone B2 từ `@coordinator` (hoặc phản hồi review từ `@learner`), dựng `apps/api/` + `services/` + `infrastructure/docker-compose.dev.yml` + `datasets/`.
2. Hiện thực xác thực invitation-only + cookie `HttpOnly`/`SameSite=Lax` + `X-CSRF-Token`, idempotency, outbox/job state machine, blind Writing Task 2 rubric + deterministic 0-based Unicode code-point verifier, và luồng disputes.

## 5. Bug / Cảnh báo tồn đọng
- `com.docker.service` hiện đang dừng trên máy host (`127.0.0.1:5432` & `6379` đóng) và không có cloud API keys trong biến môi trường: giữ báo cáo trung thực `unavailable`/`docs_only` cho live cloud providers và không dùng SQLite để tuyên bố đã test row-lock của PostgreSQL.
