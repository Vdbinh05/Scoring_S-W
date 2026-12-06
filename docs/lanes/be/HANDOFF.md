# Backend Lane HANDOFF (`overnight/be`)

## 1. Mục tiêu hiện tại
Chốt phiên nhánh `overnight/be` sau khi hoàn thành toàn bộ Milestones B0–B5 và đóng `retested` cả 10 ticket `BE-TKT-001`..`BE-TKT-010` dưới kiểm chứng độc lập của `@tester` (#26) và `@learner` (#25).

## 2. Vừa hoàn thành & Quyết định thiết kế
- Bảo toàn `main` ở duy nhất empty root commit `f01dba49995254e49756b302c6425604c65174d4` và hợp đồng `packages/contracts/openapi.json` ở SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`; không chạm vào bất kỳ đường dẫn FE nào (`apps/web/`, `packages/ui/`, `docs/lanes/fe/`).
- Hiện thực trọn vẹn FastAPI modular monolith (`apps/api/`), Alembic migrations `0001` + `0002`, xác thực Argon2id + cookie `HttpOnly`/`SameSite=lax` + `X-CSRF-Token`, BOLA `404`, outbox worker giao dịch ngắn, clean-room `sw-rubric-v1`, verifier 0-based Unicode code-point bảo toàn cụm NFD tiếng Việt / emoji ngoài BMP / `\r\n`, và luồng disputes bất biến điểm gốc.
- Hiện thực `sw-bench` (`services/benchmark/`), guard Writing Task 1 & Speaking (`services/scoring/`), BYOK vault `AES-256-GCM` chống SSRF (`services/byok/`), bộ giữ chỗ & đối soát quota nguyên tử (`services/quota/`), các cổng deny-by-default (`app/routers/gated.py`), cùng `scripts/dev_smoke.py` và `README.md`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Không dùng `async with db.begin():` trong router sau khi dependency xác thực đã mở autobegin trên `AsyncSession`.
- Không dùng `re.finditer` không chồng lắp để tìm cụm từ lặp lại, và không cắt trích dẫn tại vị trí có `unicodedata.combining(ch) > 0`.
- Không cho phép `QuotaManager.reserve` tái sử dụng `usage_event_key` khi khác `(user_id, ledger_id)` hoặc khi đã `provider_auth_halted`, và không hoàn quota mù sau khi `dispatch_started_at` đã ghi nhận lệnh gọi ra ngoài.

## 4. Bước tiếp theo ngay lập tức
1. Khi dịch vụ Docker được bật lại, chạy `docker compose -f infrastructure/docker-compose.yml up -d` và thực thi `uv run --project apps/api pytest -m postgres` để xác nhận `FOR UPDATE SKIP LOCKED` trực tiếp trên PostgreSQL 16.
2. Chờ chỉ đạo của người dùng trước mọi thao tác tích hợp nhánh liên làn (`overnight/fe` <-> `overnight/be`).

## 5. Bug / Cảnh báo tồn đọng
- Kiểm thử PostgreSQL `SKIP LOCKED` trực tiếp hiện ở trạng thái `BLOCKED` do `com.docker.service` dừng trên host; tuyệt đối không dùng SQLite để tuyên bố thay thế. Các cloud provider đều ở trạng thái `unavailable` (`missing_credentials`) khi chưa cấu hình khóa môi trường.
