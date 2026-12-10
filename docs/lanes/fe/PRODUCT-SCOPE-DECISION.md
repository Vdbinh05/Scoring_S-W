# Phạm vi LumiBand FE-24F

FE-24F tiếp tục đúng cây FE-24. Đã so 356/356 file giữa ZIP SHA-256 6437fdf09692a56c73baff050a45036bf201f1ce7360043fae61425925c3987c, patch và checkout độc lập trên cd0071349eb94251e3b5e782f05a513a1e896a8d. Backend tham chiếu e79055183d07f58b9e912204a8acb10ad90c37b4.

| Cổng | Phạm vi đóng băng |
| --- | --- |
| API_V1_BACKEND_CONTRACT_COMPATIBILITY | Backend V1, public schemas và hợp đồng khóa nguyên pin. Chạy validator độc lập trên đúng backend. |
| API_V1_LEGACY_CONSUMER_COMPATIBILITY | Giữ client độc lập trong apps/web/src/lib/api-client.ts, types và fixtures. Chạy lại unit consumer, HTTP V1 thật và các kiểm thử backend legacy. |
| LUMIBAND_V1_ONLY_UI_PARITY | NOT_APPLICABLE theo quyết định chủ dự án FE-24F. Tệp test UI cũ vẫn lưu trong cây/evidence; những kiểm độc lập client V1 vẫn tính theo kết quả thật. |
| LUMIBAND_V2_RUNTIME_COMPATIBILITY | Live LumiBand dùng API V2 với profile custom-practice-v1, phát đúng header trên các route negotiated. |

Next.js build và resolver trong trình duyệt báo rõ nếu cấu hình V1. V2 transport bỏ chuyển ngữ đường dẫn. Proxy V1 vẫn có cho các caller dùng API V1 độc lập. Build fixture yêu cầu cờ test rõ ràng và một build riêng. Điểm rubric vẫn lấy từ các hành trình được kiểm lại.

Trang Writing Editor hỗ trợ luyện offline ở chế độ khách. Khi phiên hết hạn, editor chuyển sang bản nháp khách riêng. Bản nháp của tài khoản cũ vẫn thuộc namespace cũ. Home và các trang chỉ dành cho học viên cần xác thực. Trong tab còn mở, bản sao tạm từ phiên bị gián đoạn chỉ hiện sau khi xác thực lại đúng chủ sở hữu.

Gửi bài, tải tệp và cập nhật phiên dùng Web Locks. HTTPS là cấu hình triển khai. Loopback localhost/127.0.0.1 được browser coi là secure context. HTTP LAN bình thường không đảm bảo cơ chế này. UI hiển thị hướng dẫn khi không dùng được lock và giữ phần làm trên thiết bị. [MDN Web Locks](https://developer.mozilla.org/en-US/docs/Web/API/Web_Locks_API) · [MDN Secure Contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Secure_Contexts)

Phê duyệt visual của chủ dự án, cloud provider thực, độ chính xác IELTS và phát hành công khai giữ cổng riêng.
