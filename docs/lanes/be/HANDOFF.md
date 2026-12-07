# Backend Lane HANDOFF (`overnight/be` — v2 Checkpoint)

## 1. Mục tiêu hiện tại
Lưu checkpoint nhánh `overnight/be` từ base `95a4aec39d9eed8d63ef2f728ad844670d235f03` với bản vá tích lũy BE v2 (`D:\Code Web\sw-fix-05-20261207-2030\bundle-v2-05r\be-v2.patch`, SHA-256 `dc26682ed6ab35b45c602b6458297cdb82cd1e0033bf26ff0f6d0fec94f1ad7c`), ghi nhận đầy đủ trạng thái kiểm toán vòng 06 (`D:\Code Web\sw-audit-06-20261207\`) làm mốc đối chứng cho tuần sau. SHA commit mới ghi tại biên nhận ngoài repo.

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Verdict vòng 06**: `BE_LOCAL_COMMIT=RECOMMEND`, **chỉ áp dụng cho Writing Task 2 Daily local fixture**.
- **Bằng chứng BE vòng 06** (`D:\Code Web\sw-audit-06-20261207\evidence\be\reviewer-result.md`):
  - `pytest`: `108 pass, 0 fail, 5 PG skip` (trên 113 selected) do thiếu DSN PostgreSQL 16 disposable.
  - `uv sync --offline`, `validate.py`, `ruff`, Alembic SQLite up/down/re-up + PostgreSQL DDL offline, `dev_smoke.py`, `sw-bench --dry-run` (`not_measured`), probe 04B (`3/3`), probe persisted/GET (`4/4`, `0` network calls), drain ASGI (`6/6` HTTP 422, `0` downstream) đều `PASS`.
- **Thiết kế đã đóng băng trong `be-v2.patch`**:
  - `BE-RR-001` (`services/scoring/engine.py`, `prompts.py`, `adapters.py`): bỏ blacklist từ khóa; repair chỉ thay span và giữ nguyên `(id, criterion, comment, band, rationale, model_id)` từ `selected_eval`, mọi lệch chuẩn chuyển `needs_human_review` (`band=null`, `evidence=[]`).
  - `BE-RR-002` (`provider_policy.py`, `capabilities.py`, `worker.py`, `runner.py`): `/api/v1/capabilities` khớp 1:1 đường chạy worker; `daily` local fixture chạy với `consent.cloud_text=false` kể cả khi `ENABLE_DUAL_EXAMINER=true` (`0` outbound); `advanced` bắt buộc `>=2` họ model cloud độc lập; `mock`/`calibrated` giữ đóng.
  - `INT-008/BE` & `OPS-002` (`middleware.py`, `AGENTS.md:4`): thêm `_drain_request_bounded()` `O(1)` trần mặc định `1 MiB`/`1.0s` (áp theo ranh giới ASGI event) trước `422 payload_too_large`; cập nhật `AGENTS.md` đúng SQL outbox DB-polling worker.
- **Tích hợp & FE liên quan**: vòng 06 ghi nhận Chromium `19/19`, learner `24/24` trên SQLite + fixture (`D:\Code Web\sw-audit-06-20261207\evidence\integration\`). Ma trận 75 lượt mới và báo cáo tổng hợp vòng 06 còn thiếu (`75/75` là của `05R`). FE v2 được push riêng dạng `CHECKPOINT_WIP` (`FE_LOCAL_COMMIT=NEEDS_FIX`).
- **Lệnh commit checkpoint**: `git commit -m "chore(be): checkpoint reviewed Task 2 v2 and update handoff"`.

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Không dùng regex/keyword blacklist để bắt đảo nghĩa trong repair; không tách riêng ngân sách JSON repair và quote repair.
- Không quảng bá `advanced` từ fixture hoặc 1 họ cloud; không đòi `consent.cloud_text=true` cho `daily` local fixture khi bật dual-examiner.
- Không trả `422 payload_too_large` mà bỏ qua drain có trần trên `Connection: close` (gây Winsock `TCP RST`/`ECONNRESET` qua Next rewrite).
- Không áp lại `be-v2.patch` lên commit đã chứa nó; không sửa lại báo cáo kiểm toán lịch sử và không upload thư mục bằng chứng audit 06.

## 4. Bước tiếp theo ngay lập tức
1. Giữ nhánh BE v2 (`overnight/be`) làm mốc đối chứng ổn định khi tuần sau quay lại sửa FE (`FE-06-01` P1 rồi `FE-06-02` P2 trên nhánh `overnight/fe`).
2. Khi có PostgreSQL 16 disposable, cấu hình `SW_TEST_POSTGRES_DSN` và chạy `uv run --project apps/api pytest -m postgres` để kiểm chứng runtime cho `BE-008` (contention quota) và `BE-010` (stale-writer fencing).
3. Sau khi FE đóng `FE-06-01`/`FE-06-02`, chạy lại tích hợp liên làn bao gồm ma trận 75 lượt mới và lập báo cáo tổng hợp.

## 5. Bug / Cảnh báo tồn đọng
- **`BE-008` & `BE-010` (`POSTGRES_CONCURRENCY=BLOCKED`)**: 5 test `@pytest.mark.postgres` skip vì thiếu DSN PostgreSQL 16 disposable; chưa có bằng chứng PG runtime hay đa tiến trình.
- **Ngoài phạm vi kiểm chứng**: `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=not_measured`, `DEPLOY=NOT_TESTED`.
- **Caveat `INT-008/BE`**: kiểm tổng byte drain thực hiện ở ranh giới ASGI event nên event cuối có thể vượt nhẹ mốc mặc định `1 MiB` trước khi dừng/đóng kết nối.
