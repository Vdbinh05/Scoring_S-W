# HANDOFF.md — IELTS AI Lab (Campaign 21-LQ BE Release Candidate)

## 1. Mục tiêu hiện tại
Đã hoàn tất nghiệm thu và chốt checkpoint Backend **Campaign 21-LQ** trên nhánh `overnight/be` (fast-forward từ `5612d57169c0f65871a35ed79d80968bd81824f3`, bảo toàn tuyệt đối lane FE và `main`). Toàn bộ 21 phát hiện Campaign 20 đã đóng (`20 VERIFIED_FIXED`, `1 GATED_LIMITATION` cho `T17` metadata-only privacy export), giữ nguyên byte-for-byte `sw-api-v1` (`packages/contracts/openapi.json` SHA-256 `64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`) và chốt khóa `sw-api-v2` (`packages/contracts/v2/openapi.json` SHA-256 `5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8`, `33` paths / `39` ops, `contract-v2.lock` SHA-256 `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2`). Sẵn sàng chuyển sang **Campaign 22: Custom Practice** (ghi nhận roadmap, chưa triển khai).

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Final Gate PASS trên bản checkout sạch `14-final` (130/130 file manifest, 0 file FE)**:
  - `219 passed, 0 failed` offline suite; **`17/17` PostgreSQL 16.14 PASS** (gồm **`3/3` multi-process child-PID**: `skip_locked`, `be008` quota ceiling, `be010` stale lease fencing); **`10/10` `B03/B06` PASS** (`C21_REQUIRE_PG16=1` trên PG 16.14 + SQLite); **`38/38` targeted C20 regression PASS**; `app-smoke` (`MockTransport`), `dev_smoke.py`, `--dry-run --execute-live` conflict (`rc=2`), `validate.py`, `validate_v2.py` và `ruff check` đều **PASS**.
  - Verdict: `FINAL_SNAPSHOT_PG16_SUITE=PASS`, `PG_MULTI_PROCESS=PASS`, `C20_P1_FINAL_VERIFICATION=PASS`, `API_V1_COMPAT=PASS`, `API_V2_CONTRACT=PASS`, `BE_READY_FOR_FE_INTEGRATION=PASS`, `LIVE_SMOKE_HARNESS_READY=PASS_OFFLINE_MOCK_GATED`.
- **Tóm tắt khắc phục 21/21 C20 findings**:
  - **Wave 1 (`T01`..`T06`)**: loại trừ `--dry-run`/`--execute-live` trước settings (`T01`); trọng số Writing `1:2` bằng `Fraction` làm tròn 1 lần (`T02`); `UTCDateTime` RFC3339 UTC trên SQLite & PG 16.14 (`T03`); tôn trọng `academic_visual_grounded` và khử marker prompt (`T04`); pre-flight chặn xóa/sửa âm thầm ở Alembic `0005->0004` & `0003->0002`, bảo toàn overage `100/125` ở `0004->0003`, ban hành `docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md` (`T05`/`T06`).
  - **Wave 2 & 3 (`T07`..`T21`)**: ràng buộc SHA-256/`approved_dataset` cho ngữ cảnh ảnh và giữ fixture ở `unverified_incomplete` (`T07`); giữ `P=null`/`overall=null` khi chưa có rubric âm học thực (`T08`); bỏ bịa/kẹp mốc timestamp ASR (`T09`); reset `f0_tier_verified=False` khi xoay khóa BYOK không re-ack (`T10`); đồng bộ `modality_readiness.py` (`T11`); tách metering decoded/reported/estimated (`T12`); thu hồi xóa file lỗi với `pending_cleanup` + `reconcile_pending_privacy_deletions()` (`T13`); nhãn `adapter_diagnostic` + `--suite app-smoke` `MockTransport` (`T14`); đồng bộ nguyên tử `pipeline_stage` & substages (`T15`); preflight text trước ASR + lưu partial transcript (`T16`); khóa cổng `metadata_only` cho `privacy/export` (`T17`, `GATED_LIMITATION`); đồng bộ multipart `part`, `/openapi.json` 1:1 v1+v2, outbox 33 paths / 39 ops (`/api/v2/vocabulary`) và lineage bằng chứng (`T18`..`T21`).
- **Baseline FE mới nhất (để đối chiếu tích hợp)**: nhánh `overnight/fe` @ `cd0071349eb94251e3b5e782f05a513a1e896a8d` (*Modern Focus Lab Campaign 14*, hiện vẫn dùng `sw-api-v1`).

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Cấm dùng `postgresql+psycopg://` với async Alembic trên Windows `ProactorEventLoop` (dùng `postgresql+asyncpg://`).
- Cấm để banner prompt chứa `"source data"` khi thiếu visual (trùng regex `_EXPLICIT_GROUNDED_HEADER_RE` của v1) hoặc hardcode `period_bucket` theo ngày cố định trong test.
- Cấm thêm trường JSON trái `additionalProperties: false` vào `PrivacyExportV2Response` hoặc giữ `default=True` cho `--dry-run` trong `mutually_exclusive_group()`.

## 4. Bước tiếp theo ngay lập tức (Campaign 22 Roadmap — Custom Practice)
1. Chuyển `docs/lanes/be/outbox/BE-TO-FE-OUTBOX-V2.md` + khóa `sw-api-v2` mới cho phiên FE (`overnight/fe` @ `cd0071349eb94251e3b5e782f05a513a1e896a8d`) để chốt `FE_V2_INTEGRATION`.
2. Khởi động **Campaign 22 — Custom Practice** (chưa triển khai trong commit này):
   - Custom Writing prompts & upload ảnh đề Writing Academic.
   - Custom Speaking questions & luyện Speaking từng câu, từng Part.
   - Lưu và sử dụng lại đề cá nhân (owner-scoped, chống BOLA).
   - Tái sử dụng scoring engine, visual/audio guards và media pipeline hiện tại; xuất contract handoff để Codex triển khai FE.

## 5. Bug / Cảnh báo tồn đọng
- **Cổng giới hạn trung thực**: `FE_V2_INTEGRATION=PENDING_FE_ACK`, `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=NOT_MEASURED`, `CALIBRATION=CLOSED`, `MOCK_LIVE=GATED`, `DEPLOY=NOT_TESTED`.
- **Giới hạn đã khóa cổng (`T17`)**: `POST /api/v2/privacy/export` xuất `metadata_only` (`X-Privacy-Export-Scope: metadata_only`, yêu cầu full media archive trả `422 media_archive_export_unsupported`).
