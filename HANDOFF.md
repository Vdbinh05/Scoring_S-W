# HANDOFF.md

## 1. Mục tiêu hiện tại
Checkpoint trạng thái BE v2 lên nhánh `overnight/be` từ base `95a4aec39d9eed8d63ef2f728ad844670d235f03` bằng bản vá tích lũy `be-v2.patch` (`D:\Code Web\sw-fix-05-20261207-2030\bundle-v2-05r\`, SHA-256 `dc26682ed6ab35b45c602b6458297cdb82cd1e0033bf26ff0f6d0fec94f1ad7c`), đồng bộ bàn giao liên làn để tuần sau tiếp tục xử lý FE WIP mà không cần mở lại lịch sử chat. Commit mới được ghi ở biên nhận checkpoint ngoài repo, không tự tham chiếu trong file này.

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Verdict BE v2 (vòng 06, nguồn `D:\Code Web\sw-audit-06-20261207\`)**: `BE_LOCAL_COMMIT=RECOMMEND` — **chỉ áp dụng cho Writing Task 2 Daily local fixture**. Kết quả vòng 06: `108 pass, 0 fail, 5 PG skip` (thiếu DSN PostgreSQL 16 disposable); validator/ruff/Alembic SQLite+PG DDL offline/dev_smoke/benchmark dry-run (`not_measured`)/probe 04B (`3/3`)/probe persisted+GET (`4/4`)/drain ASGI (`6/6` HTTP 422) đều `PASS`.
- **Quyết định kỹ thuật BE v2 đóng băng**:
  - Giữ nguyên hợp đồng `sw-api-v1` (`packages/contracts/openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) và `0` thay đổi trong lane FE.
  - `BE-RR-001`: bỏ blacklist từ khóa; repair chỉ đổi span và tái tạo kết quả từ phán đoán gốc (`selected_eval`), mọi biến đổi trên `band`/`rationale`/`comment`/`criterion`/`id`/`model_id` hoặc vượt `max_repairs` chuyển `needs_human_review` (`band=null`, `evidence=[]`).
  - `BE-RR-002`: đồng bộ `/api/v1/capabilities` với worker; `daily` chạy được bằng local fixture với `consent.cloud_text=false` kể cả khi bật `ENABLE_DUAL_EXAMINER=true` (`0` gọi mạng ngoài); `advanced` đòi `>=2` họ cloud thực độc lập; `mock` & `calibrated` giữ đóng.
  - `INT-008/BE` & `OPS-002`: `_drain_request_bounded()` xả body vượt ngưỡng `O(1)` theo trần mặc định `1 MiB`/`1.0s` (áp theo ranh giới ASGI event) trước khi trả `422 payload_too_large`; `AGENTS.md:4` phản ánh đúng SQL outbox DB-polling worker.
- **Trạng thái FE v2 & Tích hợp**:
  - FE v2 trên `overnight/fe` là `CHECKPOINT_WIP` và giữ nguyên verdict kỹ thuật `FE_LOCAL_COMMIT=NEEDS_FIX` (`FE-06-01` P1 và `FE-06-02` P2 đang mở; xem `docs/lanes/fe/HANDOFF.md` trên `overnight/fe`).
  - Tích hợp vòng 06 (`D:\Code Web\sw-audit-06-20261207\evidence\integration\`): Chromium `19/19` (`browser-live-results.json`), learner `24/24` (`learner-retest-results.json`) trên SQLite + fixture. Ma trận 75 lượt mới và báo cáo tổng hợp vòng 06 còn thiếu; kết quả `75/75` thuộc vòng `05R`, không tính là lượt chạy vòng 06 hay hôm nay.
- **Lệnh commit checkpoint BE**: `git commit -m "chore(be): checkpoint reviewed Task 2 v2 and update handoff"`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Cấm dùng blacklist từ khóa trong repair evidence hoặc chấp nhận `comment`/`criterion`/`id` mới từ lượt repair.
- Cấm quảng bá `advanced` khi chỉ có fixture/1 họ cloud, cấm hạ cấp `advanced` xuống 1 giám khảo, cấm đòi `consent.cloud_text=true` cho `daily` local fixture khi `ENABLE_DUAL_EXAMINER=true`.
- Cấm trả sớm `422 payload_too_large` trên `Connection: close` mà không drain có trần (gây `TCP RST`/`ECONNRESET` qua Next proxy), và cấm drain không giới hạn byte/thời gian.
- Cấm áp lại `be-v2.patch` hoặc `fe-v2.patch` lên commit đã chứa bản v2. Không upload thư mục bằng chứng `D:\Code Web\sw-audit-06-20261207\`.

## 4. Bước tiếp theo ngay lập tức
1. **Tuần sau — bắt đầu ở FE**: checkout nhánh `overnight/fe` đã push, đọc `docs/lanes/fe/HANDOFF.md`, giữ nhánh BE v2 (`overnight/be`) làm đối chứng; không áp lại patch v2.
2. Sửa `FE-06-01` (P1) trước, sau đó `FE-06-02` (P2) tại `apps/web/src/components/WritingDesk.tsx`; chạy lại hai probe vòng 06 (`evidence/fe/probe06-extra.cjs`, `evidence/fe/probe06-hydration.cjs`) và bộ HTTP stub.
3. Khi có PostgreSQL 16 disposable, đặt `SW_TEST_POSTGRES_DSN` và chạy `uv run --project apps/api pytest -m postgres` để đóng `BE-008` và `BE-010`, đồng thời bổ sung ma trận 75 lượt mới + báo cáo tổng hợp tích hợp sau khi FE qua gate.

## 5. Bug / Cảnh báo tồn đọng
- **`POSTGRES_CONCURRENCY=BLOCKED` (`BE-008` / `BE-010`)**: 5 test `@pytest.mark.postgres` skip ở vòng 06 do thiếu DSN PostgreSQL 16 disposable; chưa có bằng chứng PG runtime hoặc đa tiến trình cho contention quota và stale-writer fencing.
- **Chưa kiểm chứng thực tế / ngoài phạm vi**: `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=not_measured`, `DEPLOY=NOT_TESTED`. `mock` và `calibrated` tiếp tục đóng trung thực.
- **Lưu ý `INT-008/BE`**: ngưỡng drain `1 MiB` được kiểm theo ranh giới ASGI event (chunk cuối có thể vượt nhẹ ngưỡng trước khi dừng/đóng).
- **FE chưa nghiệm thu**: `overnight/fe` ở trạng thái `CHECKPOINT_WIP` (`FE_LOCAL_COMMIT=NEEDS_FIX`); không merge vào `main` và không deploy.
