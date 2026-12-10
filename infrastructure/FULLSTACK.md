# LumiBand full stack cục bộ

`infrastructure/compose.fullstack.yml` chạy Next.js production, FastAPI, Worker SQL và PostgreSQL. Dịch vụ migrate chờ PostgreSQL và chạy một lần trước API/Worker. Web chờ API healthy. Web chỉ publish trên loopback. PostgreSQL, API và Worker chỉ nối mạng nội bộ. API và Worker cùng user UID 10001 và dùng chung volume media. Compose dev PostgreSQL/Redis ban đầu vẫn ở `infrastructure/docker-compose.yml`.

Cấu hình này dành cho QA loopback với `APP_ENV=test` và examiner tất định. Dữ liệu thử dùng nhãn `synthetic_input; not an accuracy measurement`. Staging và production có guard riêng, yêu cầu cookie an toàn và chặn examiner tất định cùng cờ Writing Task 1 cục bộ. Giữ credential cloud bên ngoài môi trường QA.

## Khởi tạo và kiểm tra

Chạy từ checkout Git sạch trong PowerShell. Dùng Docker Desktop context cục bộ, một tên project mới và cổng trống. Các trường có mẫu tại `infrastructure/fullstack/.env.example`. Giữ `.env.fullstack.local` trong máy chạy.

```powershell
if (git status --porcelain=v1) { throw 'Checkout must be clean' }
$revision = git rev-parse HEAD
if ($revision -notmatch '^[0-9a-f]{40}$') { throw 'Git revision missing' }
$project = 'lumiband-int25f-local-' + (Get-Date -Format yyyyMMddHHmmss)
$port = 3165
if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) { throw 'Port is in use' }
if (Test-Path .env.fullstack.local) { throw 'Choose a new env file to preserve the existing stack configuration' }
$secret = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()
@("LUMIBAND_PROJECT=$project", "LUMIBAND_PORT=$port", "LUMIBAND_REVISION=$revision",
  "LUMIBAND_DB_PASSWORD=$secret") | Set-Content -Encoding ascii .env.fullstack.local
Remove-Variable secret
$qa = @('--env-file','.env.fullstack.local','-f','infrastructure/compose.fullstack.yml')
docker compose @qa config --services
docker compose @qa build --pull --no-cache api web
if ($LASTEXITCODE) { throw 'Build failed' }
docker compose @qa up -d --no-build --wait
docker compose @qa ps -a
docker compose @qa exec -T api sh -ec 'cd /app/apps/api && alembic heads && alembic current'
docker compose @qa exec -T api python infrastructure/fullstack/check_runtime.py
docker compose @qa exec -T worker python infrastructure/fullstack/check_runtime.py
curl.exe --fail --silent --output NUL http://127.0.0.1:3165/login
```

Giữ cả một head trong source và DB, hiện là `0008_c22_visual_evidence`. Dùng `docker compose @qa images` và truy vấn nhãn revision/source trên image mới. Xem build ID bằng `docker compose @qa exec -T web cat /web/.next/BUILD_ID`. Next build lấy trực tiếp API V2 custom profile, rewrite đến `http://api:8000`. Image BE dùng FFmpeg và Tesseract từ [snapshot Debian](https://snapshot.debian.org/archive/debian/20261210T000000Z/), cùng [model tiếng Anh đã ghim](https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/923915d4ced2a7235221788285785a29c4a42d4a/eng.traineddata). Docker kiểm checksum của model khi build. API và Worker báo lỗi cấu hình ngay khi OCR hoặc media volume không sẵn sàng.

## Browser, quota và PostgreSQL

Dùng thư mục bằng chứng ngoài source. Lệnh seed tạo mật khẩu và invite mới, ghi trực tiếp vào tệp riêng. Lặp lại seed sẽ đổi mật khẩu của các tài khoản seed trong DB đó.

```powershell
$evidence = (New-Item -ItemType Directory -Path '../int25f-evidence').FullName
docker compose @qa exec -T api seed-dev-users > (Join-Path $evidence '.env.accounts')
docker compose @qa exec -T web cat /web/.next/BUILD_ID > (Join-Path $evidence 'build-id.txt')
npm.cmd --prefix apps/web ci --no-audit --no-fund
node apps/web/node_modules/@playwright/test/cli.js install chromium
foreach ($mode in @('18','Quota','Composite','Contrast','OcrNegative','Before')) {
  pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode $mode
  if ($LASTEXITCODE) { throw "Browser check failed ($mode)" }
}
```

`18` giữ các ID và assertion gốc của FE-24FR. `Quota` tiêm một phản hồi job bị hết hạn mức. `OcrNegative` dùng ảnh trắng, ảnh thiếu dữ kiện, prompt lệch, không ảnh và asset của learner khác. Đối chứng lỗi công cụ dùng `EnqueueBrokenOcr` khi chỉ Worker QA đang dừng, rồi drain một lần trên cùng image với đường OCR cố tình không tồn tại.

```powershell
docker compose @qa stop worker
pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode EnqueueBrokenOcr
docker compose @qa run -T --rm --no-deps -e SW_CHART_TESSERACT_PATH=/missing-tesseract worker python -m app.worker --once
docker compose @qa start worker
pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode CheckBrokenOcr

docker compose @qa stop worker
pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode Enqueue
docker compose @qa start worker
pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode Recovered
```

Để chạy BE trên PostgreSQL 16 thật, dùng target `test` cùng Dockerfile. Tạo một database có chữ `test` hoặc `disposable` riêng trong PostgreSQL QA. Chạy container test với `--network container:<id-postgres-của-QA>` để fixture dùng DSN loopback `127.0.0.1` mà không publish cổng DB. `verify_quota.py` chạy từ target test với DB quota riêng đã migrate và tự seed. Gắn cùng namespace, truyền DSN qua biến môi trường từ tệp cục bộ. ASGITransport và examiner tổng hợp kiểm dispatch, sổ cái, idempotency và retry mà không gọi cloud.

```powershell
$env:LUMIBAND_QA_ENV = (Resolve-Path .env.fullstack.local).Path
$env:LUMIBAND_QA_ROOT = (Get-Location).Path
$verify = Join-Path $env:LUMIBAND_QA_ROOT 'scripts/int25f/verify_sql.py'
Push-Location $evidence
try { python $verify before } finally { Pop-Location }
docker compose @qa up -d --force-recreate --no-build --pull never --wait
pwsh -NoProfile -File scripts/int25f/run-browser.ps1 -EnvFile .env.fullstack.local -EvidenceDir $evidence -Mode After
Push-Location $evidence
try { python $verify after } finally { Pop-Location }
Get-FileHash (Join-Path $evidence 'sql-before.json'),(Join-Path $evidence 'sql-after.json')
```

`After` mở bài cũ trong browser mới. GET audio theo ID hiện trả metadata có xác thực đúng chủ. Hợp đồng chưa có route phục vụ byte để phát từ lịch sử.

## Dừng, bật lại và bảo toàn dữ liệu

`docker compose @qa stop` giữ container và volume. `docker compose @qa up -d --no-build --wait` bật lại. `docker compose @qa down` giữ volume có tên. Dữ liệu backup có thể chứa nội dung riêng, lưu tách khỏi Git và giới hạn quyền đọc.

Để backup nhất quán, dừng Web và Worker, để PostgreSQL và API chạy, sau đó kết xuất DB và media từ cùng project. API chỉ nhận request qua mạng nội bộ.

```powershell
docker compose @qa stop web worker
docker compose @qa exec -T postgres pg_dump -U lumiband -d lumiband -Fc -f /tmp/lumiband.dump
docker compose @qa exec -T api tar -C /media -czf /tmp/lumiband-media.tgz .
docker compose @qa cp postgres:/tmp/lumiband.dump ../lumiband.dump
docker compose @qa cp api:/tmp/lumiband-media.tgz ../lumiband-media.tgz
docker compose @qa up -d --no-build --wait
```

Khôi phục để kiểm tra trên **project mới** có volume trắng, cùng revision tương thích. Khởi động riêng PostgreSQL trước migrate, chép dump vào container mới rồi chạy `pg_restore --exit-on-error -U lumiband -d lumiband /tmp/lumiband.dump`. Sau khi chạy migrate, khởi động API và chép gói media vào đó, rồi giải nén bằng `tar -xzf /tmp/lumiband-media.tgz -C /media` trong API mới với user runtime. Bật Worker và Web. Đối chiếu Alembic, ID bài và checksum trước khi dùng dữ liệu khôi phục.

Khi rollback, giữ image theo revision và backup đi cặp DB/media. Trước khi dùng image cũ, kiểm tra tương thích schema. Nếu schema đã đổi, khôi phục bản backup tương thích vào project mới để kiểm tra. Chính sách downgrade ở [MIGRATION-ROLLBACK-POLICY.md](../docs/lanes/be/MIGRATION-ROLLBACK-POLICY.md).
