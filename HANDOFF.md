# HANDOFF.md

## 1. Mục tiêu hiện tại
Hoàn tất commit & push Milestone B2 (Writing Task 2 vertical + providers + outbox worker + deterministic verifier + disputes + 7 ticket `BE-TKT-001`..`BE-TKT-007` trạng thái `retested`) lên `origin/overnight/be` sau khi `@tester` (#18) và `@learner` (#17) kiểm chứng độc lập đạt `PASS`, sẵn sàng cho Milestone kế tiếp (B5 quality gates / fuzzing / final report).

## 2. Vừa hoàn thành & Quyết định thiết kế
- Giữ nguyên hợp đồng `packages/contracts/openapi.json` (`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) khớp 1:1 với FastAPI; cập nhật trung thực `capabilities.md`.
- Dựng `infrastructure/docker-compose.yml` (`127.0.0.1`), `.env.example`, schema SQLAlchemy 2.1 + Alembic `0001_sw_api_v1_initial` (`BIGINT GENERATED ALWAYS AS IDENTITY`, `TIMESTAMPTZ`, `NUMERIC(2,1)` `>= 1.0`, partial indexes, index cho mọi FK).
- Hiện thực auth Argon2id + CLI `seed-dev-users`, cookie `HttpOnly`/`SameSite=lax` thu hồi tức thì, CSRF + Origin allowlist, BOLA `404`, streaming `max_body_size`, magic-byte MIME/path guard, và redaction log filter.
- Hiện thực outbox worker giao dịch ngắn (0 DB lock khi gọi I/O ngoài), tách `mock` (`deferred: mock_calibration_unavailable`) khỏi `daily`/`advanced`, thu hồi lease hết hạn, BM25 chặn cứng `locked_test`, chấm mù đôi không cộng trung bình cơ học, verifier 0-based Unicode code-point (chống xé dấu tổ hợp tiếng Việt NFD), adapters `groq`/`gemini`/`openrouter` + circuit breaker, và đóng toàn bộ 7 ticket `BE-TKT-001`..`BE-TKT-007` (`23 passed, 1 skipped`).

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- `referencing.Resource.from_contents(openapi_doc)` thiếu `$schema` -> phải truyền `default_specification=DRAFT202012`.
- `EmailStr` từ chối miền dự trữ RFC 2606 `@example.invalid`; `float` mặc định của Pydantic v2 ép `true -> 1.0` trước `AfterValidator` -> phải dùng `BeforeValidator` + `StrictBool`/`StrictStr`.
- SQLAlchemy 2 autobegin sau `SELECT` trong dependency auth khiến `async with db.begin():` ném `InvalidRequestError` -> dùng `commit()`/`rollback()` tường minh.
- Key rate-limit theo cookie chưa xác thực cho phép xoay cookie giả vượt giới hạn trên `/auth/login`; cắt chuỗi cố định `+110` xé ký tự tiếng Việt NFD khỏi dấu tổ hợp.

## 4. Bước tiếp theo ngay lập tức
1. Chờ chỉ đạo của `@coordinator` cho chặng kiểm định cuối (Milestone B5 Schemathesis fuzzing / tài liệu `README.md`, `docs/lanes/be/HANDOFF.md`, `docs/lanes/be/report.md`).

## 5. Bug / Cảnh báo tồn đọng
- `com.docker.service` vẫn đang dừng (`127.0.0.1:5432` & `6379` đóng) và không có cloud API keys trong biến môi trường: `@pytest.mark.postgres` tự động `SKIPPED` trung thực (`BLOCKED`), tuyệt đối không dùng SQLite để tuyên bố đã kiểm chứng row-lock của PostgreSQL.
