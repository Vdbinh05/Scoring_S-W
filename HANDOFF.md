# HANDOFF.md

## 1. Mục tiêu hiện tại
Chốt phiên toàn bộ nhánh Backend `overnight/be` (Milestones B0–B5 hoàn tất, 10/10 ticket `BE-TKT-001`..`BE-TKT-010` đã đóng `retested` bởi `@tester` và `@learner`), sẵn sàng bàn giao cho tích hợp liên nhánh với `overnight/fe` và kiểm định PostgreSQL/cloud live khi bật hạ tầng.

## 2. Vừa hoàn thành & Quyết định thiết kế
- Khóa bất biến hợp đồng `sw-api-v1` (`packages/contracts/openapi.json` SHA-256: `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) từ `base_sha` `f01dba49995254e49756b302c6425604c65174d4`; khớp 1:1 với FastAPI và vượt qua fuzzing Schemathesis 4.35.0 cả không xác thực lẫn có xác thực + CSRF (`0` lỗi `5xx`).
- Hoàn thiện B2–B5: auth Argon2id + CLI `seed-dev-users`, cookie `HttpOnly`/`SameSite=lax`, CSRF/CORS/BOLA, outbox worker giao dịch ngắn + thu hồi lease hết hạn, clean-room `sw-rubric-v1`, BM25 chặn cứng `locked_test`, verifier 0-based Unicode code-point (chống xé dấu tổ hợp tiếng Việt NFD), adapters `groq`/`gemini`/`openrouter` + circuit breaker, và disputes giữ bất biến điểm gốc.
- Bổ sung CLI `sw-bench` kiểm tra rò rỉ tập dữ liệu (`writer_group`/`prompt_group`/4-gram) và báo cáo trung thực `not_measured` khi `labeled_human_count == 0`; guard Task 1 (thiếu biểu đồ -> `incomplete`, GT register), công thức Writing `1:2` (`sw-rounding-v1`), guard Speaking (thiếu audio -> không chấm `P`/overall, cấm ánh xạ tuyến tính Azure `0–100`), BYOK vault `AES-256-GCM` (chặn SSRF/S0, xoay khóa giữ nguyên bộ đếm, ngắt kết nối hủy job chờ của chủ sở hữu), quản lý quota nguyên tử chống hoàn quota mù sau khi đã phát request ra ngoài, cùng `scripts/dev_smoke.py` và `README.md`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Dùng `float`/`AfterValidator` mặc định của Pydantic v2 khiến `reported_band: true` tự ép thành `1.0`; dùng `EmailStr` chặn miền dự trữ `@example.invalid` -> bắt buộc dùng `BeforeValidator` + `StrictBool`/`StrictStr` và validator cú pháp RFC.
- Tính rate-limit trên cookie `sw_session` thô trước xác thực cho phép xoay cookie giả vượt giới hạn `/auth/login`; cắt trích dẫn cố định `+110` xé ký tự tiếng Việt NFD khỏi dấu tổ hợp.
- Trong `QuotaManager.reserve`, tra cứu `usage_event_key` thiếu kiểm tra `(user_id, ledger_id)` hoặc bỏ sót trạng thái `provider_auth_halted` gây nguy cơ BOLA chéo sổ cái và lỗi `UNIQUE`; trả `422` cho tác vụ bị khóa tính năng (`task1`) làm Schemathesis báo `ST202` (phải trả `403 feature_unavailable`).

## 4. Bước tiếp theo ngay lập tức
1. Bật Docker Desktop (`com.docker.service`) chạy `docker compose -f infrastructure/docker-compose.yml up -d` và chạy `uv run --project apps/api pytest -m postgres` để lấy bằng chứng live PostgreSQL `FOR UPDATE SKIP LOCKED`.
2. Phối hợp chủ dự án cấp khóa provider thật (nếu cần kiểm thử cloud live) và tích hợp E2E với nhánh `overnight/fe` qua hợp đồng `sw-api-v1` (không tự động merge vào `main` khi chưa có lệnh duyệt).

## 5. Bug / Cảnh báo tồn đọng
- `com.docker.service` trên máy host hiện đang dừng (`127.0.0.1:5432` & `6379` đóng) và biến môi trường có `0` API key cloud: `@pytest.mark.postgres` được đánh dấu trung thực `BLOCKED / SKIPPED`, các cloud provider mặc định là `unavailable` (`missing_credentials`), và độ chính xác trên dữ liệu giả lập là `not_measured`.
