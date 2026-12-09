# Backend Lane HANDOFF (`overnight/be` — Campaign 21-LQ Accepted -> Campaign 22 Ready)

## 1. Mục tiêu hiện tại
Hoàn tất nghiệm thu và checkpoint **Campaign 21-LQ** trên `overnight/be` (fast-forward từ `5612d57169c0f65871a35ed79d80968bd81824f3`): đóng 21/21 phát hiện Campaign 20 (`20 VERIFIED_FIXED`, `1 GATED_LIMITATION` cho `T17` metadata-only privacy export), giữ nguyên `sw-api-v1` (`64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e`), phát hành khóa `sw-api-v2` (`5d08067e8b7ee2ba8682705a0526f662d7b5b888a8a58f1b2b54d0ed3a3c71e8`, lock `39af1db5651ea04eef2ebf7181f1946fcac71fd6949f5c54ff7c1efc921c77a2`), `0` thay đổi ở lane FE và `main`. Chuẩn bị chuyển sang **Campaign 22 — Custom Practice**.

## 2. Vừa hoàn thành & Quyết định thiết kế
- **Final Gate PASS trên snapshot `14-final` (130/130 manifest, 0 FE paths)**: `219` offline PASS, `17/17` PostgreSQL 16.14 PASS (`3/3` multi-process child-PID: `skip_locked`, `be008`, `be010`), `10/10` `B03/B06` (`C21_REQUIRE_PG16=1`), `38/38` C20 P1+contract regression, `app-smoke` (`MockTransport`), `dev_smoke.py`, `--dry-run --execute-live` conflict (`rc=2`), `validate.py`, `validate_v2.py` và `ruff check` đều PASS.
- **Khắc phục cốt lõi đã kiểm chứng**: loại trừ cờ dry-run/execute (`T01`); làm tròn 1 lần `Fraction` Writing (`T02`); `UTCDateTime` RFC3339 SQLite/PG16 (`T03`); `academic_visual_grounded` & ràng buộc SHA-256/`approved_dataset` (`T04`/`T07`); pre-flight rollback Alembic `0005->0004` & `0003->0002` + bảo toàn overage `100/125` + `MIGRATION-ROLLBACK-POLICY.md` (`T05`/`T06`); khóa `P=null` khi thiếu rubric âm học & bỏ bịa/kẹp mốc ASR (`T08`/`T09`); reset F0 khi xoay khóa BYOK & đồng bộ `modality_readiness.py` (`T10`/`T11`); tách metering & preflight text trước ASR (`T12`/`T16`); `pending_cleanup` + consumer thu hồi idempotent (`T13`); nhãn `adapter_diagnostic` + `app-smoke` (`T14`); đồng bộ `pipeline_stage` & substages (`T15`); khóa `metadata_only` export (`T17`); multipart `part`, runtime `/openapi.json` 1:1 v1+v2, outbox 33 paths / 39 ops (`/api/v2/vocabulary`) và lineage `T21` (`T18`..`T21`).
- **FE baseline hiện tại**: `overnight/fe` @ `cd0071349eb94251e3b5e782f05a513a1e896a8d` (*Modern Focus Lab Campaign 14*, đang dùng `sw-api-v1`).

## 3. Lối cụt đã thử nhưng FAIL (Cấm lặp lại)
- Cấm dùng `postgresql+psycopg://` với async Alembic trên Windows `ProactorEventLoop` (dùng `postgresql+asyncpg://`).
- Cấm giữ `default=True` trên `--dry-run` trong `mutually_exclusive_group()` của `argparse` hoặc hardcode `period_bucket` theo ngày cố định trong test.
- Cấm sửa `packages/contracts/openapi.json` (`sw-api-v1`) hoặc thêm trường JSON trái `additionalProperties: false` vào `PrivacyExportV2Response`.

## 4. Bước tiếp theo ngay lập tức (Campaign 22 Roadmap — Custom Practice)
1. Bàn giao `docs/lanes/be/outbox/BE-TO-FE-OUTBOX-V2.md` + `packages/contracts/v2/` cho phiên FE (`overnight/fe` @ `cd0071349eb94251e3b5e782f05a513a1e896a8d`).
2. Thiết kế & triển khai **Campaign 22 — Custom Practice** (roadmap cho phiên sau, chưa code ở commit này): Custom Writing prompts, upload ảnh đề Writing Academic, Custom Speaking questions, luyện Speaking từng câu / từng Part, lưu & tái sử dụng đề cá nhân, tái sử dụng scoring engine & media pipeline hiện tại, xuất contract handoff để Codex triển khai FE.

## 5. Bug / Cảnh báo tồn đọng
- `FE_V2_INTEGRATION=PENDING_FE_ACK`, `LIVE_PROVIDER=NOT_TESTED`, `IELTS_ACCURACY=NOT_MEASURED`, `CALIBRATION=CLOSED`, `MOCK_LIVE=GATED`, `DEPLOY=NOT_TESTED`.
- `T17` (`C20-PRIV-02`) ở trạng thái `GATED_LIMITATION` (`metadata_only` privacy export; full media archive trả `422 media_archive_export_unsupported`).
