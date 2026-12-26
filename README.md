# Ali Feed Hub

Ali Feed Hub là bot Discord nhận tin từ các nguồn RSS/Atom và tự động gửi bài viết mới vào channel đã chọn. Dự án cũng có dashboard Flask để quản lý feed bằng Discord OAuth.

Bot kiểm tra feed định kỳ mỗi 60 giây. Dữ liệu được lưu trong SQLite.
Khi gặp lỗi mạng hoặc máy chủ tạm thời, bot thử đọc feed tối đa 3 lần với
backoff tăng dần; nếu cùng một feed tiếp tục lỗi trong 24 giờ, bot gửi một cảnh
báo vào channel đang theo dõi feed.
Thời điểm lỗi và trạng thái cảnh báo được lưu trong SQLite để không bị mất khi
bot khởi động lại; khi feed hoạt động lại, trạng thái lỗi được xóa.
Bot lưu từng entry ở trạng thái `pending` trước khi gửi và chuyển sang `sent`
sau khi Discord chấp nhận tin nhắn; entry đang chờ sẽ được thử lại ở lần kiểm
tra kế tiếp. Các entry mới được gửi từ cũ đến mới; lần đầu thêm feed vẫn chỉ gửi
bài mới nhất để tránh phát lại toàn bộ lịch sử.

### Giới hạn tải

- Mỗi lần kiểm tra chỉ đọc tối đa `FEED_MAX_ENTRIES` (mặc định 50) entry mới nhất của một feed.
- Mỗi feed gửi tối đa `FEED_MAX_SEND_PER_CYCLE` (mặc định 10) tin trong một chu kỳ 60 giây.
  Nếu feed gián đoạn lâu và dồn nhiều bài, phần còn lại được gửi ở các chu kỳ sau, vẫn theo
  thứ tự cũ đến mới, và log ghi cảnh báo kích thước backlog.
- Mỗi lần tải một URL bị giới hạn 5 MB, 30 giây tổng thời gian và tối đa 5 lần chuyển hướng.

### Bảo vệ request ra ngoài (SSRF)

Mọi URL do người dùng nhập (feed, website dò RSS, kể cả feed đã lưu khi bot kiểm tra định kỳ)
đều đi qua `src/utils/safe_http.py`:

- Chỉ cho phép `http`/`https`, không cho URL chứa thông tin đăng nhập hay tên máy nội bộ
  (`localhost`, `*.local`, `*.internal`...).
- Tên miền được phân giải DNS; nếu bất kỳ địa chỉ nào là private, loopback, link-local
  (ví dụ `169.254.169.254`), CGNAT, multicast hoặc dạng IPv6 nhúng IPv4 nội bộ thì request bị chặn.
- Chuyển hướng không được theo tự động: từng bước chuyển hướng được kiểm tra lại như trên.
- Sau khi mở kết nối TCP, địa chỉ thực tế của máy chủ được kiểm tra thêm một lần nữa,
  để chặn tấn công DNS rebinding. Lớp này cũng áp dụng cho `cloudscraper`
  (chỉ dùng khi trang trả về thử thách Cloudflare).

## Giao diện

![Trang giới thiệu Ali Feed Hub](docs/screenshots/landing-page.png)

## Yêu cầu

- Python 3.11, 3.12 hoặc 3.13. Docker image dùng Python 3.11. CI chạy test trên cả ba phiên bản.
  Python 3.13 đã bỏ module `audioop` mà nextcord 2.6.0 cần; `requirements.txt` tự cài
  `audioop-lts` thay thế khi chạy trên 3.13. Python 3.14 trở lên chưa được kiểm thử.
- Một ứng dụng Discord có bot và cấu hình OAuth2.
- Docker Compose nếu chạy bằng Docker.

## Cấu hình Discord và API

1. Tạo ứng dụng tại [Discord Developer Portal](https://discord.com/developers/applications), thêm bot và lấy bot token.
2. Bật **Message Content Intent** trong phần Bot để dùng các lệnh prefix bắt đầu bằng `_`.
3. Mời bot vào server với scopes `bot` và `applications.commands`. Cấp quyền xem channel, gửi tin nhắn và nhúng liên kết.
4. Trong phần OAuth2, thêm redirect URI chính xác: `http://localhost:8080/auth/discord/callback`. Dashboard cần scopes `identify` và `guilds`; người dùng phải có quyền quản trị server để quản lý feed.
5. Không cần tạo Firebase project hay API key AI: ứng dụng lưu dữ liệu bằng SQLite.

Tạo môi trường và cài dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Mở `.env`, điền cấu hình tương ứng:

```dotenv
DISCORD_TOKEN=your-discord-bot-token
DISCORD_CLIENT_ID=your-discord-application-id
DISCORD_BOT_CLIENT_ID=your-discord-application-id
DISCORD_CLIENT_SECRET=your-discord-oauth-client-secret
DISCORD_REDIRECT_URI=http://localhost:8080/auth/discord/callback
FLASK_SECRET_KEY=replace-with-a-long-random-secret
WEB_HOST=127.0.0.1
WEB_PORT=8080
COOKIE_SECURE=false
```

Tạo `FLASK_SECRET_KEY` ngẫu nhiên bằng:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Tạo `FLASK_SECRET_KEY` một lần rồi giữ nguyên giá trị này qua các lần khởi động. Khóa này dùng để giữ cookie đăng nhập hợp lệ và mã hóa token OAuth được lưu trong SQLite; nếu thay đổi hoặc để trống, người dùng sẽ phải đăng nhập lại. Phiên đăng nhập được giữ tối đa 30 ngày và kết thúc sớm hơn nếu người dùng đăng xuất hoặc Discord thu hồi/expire refresh token.

`DISCORD_TOKEN` là bắt buộc để chạy bot. OAuth client ID, secret và redirect URI cần thiết để đăng nhập dashboard; `DISCORD_BOT_CLIENT_ID` dùng cho liên kết mời bot và có thể đặt cùng application ID với `DISCORD_CLIENT_ID`. Nếu để trống, ứng dụng dùng `DISCORD_CLIENT_ID`. Giữ file `.env` riêng tư và không commit token hoặc API key.

## Gói dịch vụ và thanh toán PayPal

Mỗi server Discord có gói riêng, trả qua PayPal Subscriptions (USD). Người quản lý feed của server
có thể đăng ký, đổi hoặc hủy gói tại `/billing`. Cần các biến `PAYPAL_MODE` (mặc định `sandbox`),
`PAYPAL_CLIENT_ID`, `PAYPAL_CLIENT_SECRET` và `PAYPAL_WEBHOOK_ID`. Cách tạo app/product/plan
trên PayPal Sandbox, cấu hình webhook `/paypal/webhook`, trạng thái subscription, migration và
rollback: xem [docs/billing.md](docs/billing.md).

## Chạy local

Từ thư mục gốc dự án, sau khi cài dependencies và cấu hình `.env`:

```powershell
python src\main.py
```

Bot và dashboard Flask sẽ chạy cùng lúc. Mở dashboard tại <http://localhost:8080>. SQLite mặc định được tạo tại `db.sqlite3` trong thư mục dự án. Dừng tiến trình bằng `Ctrl+C`.

Muốn chỉ chạy bot (không bật dashboard), đặt `RUN_WEB=false`.

## Kiểm thử

Từ thư mục gốc, trong môi trường đã cài `requirements.txt`:

```powershell
python -m unittest discover -s tests -t .
python src\web\extract_messages.py   # báo bản dịch EN/中文 còn thiếu (thoát mã 1 nếu thiếu)
```

Bộ test không cần Discord token hay mạng: Discord API và DNS được giả lập, mỗi module test dùng
một file SQLite tạm riêng nên không bao giờ ghi vào `db.sqlite3`. Có thể chạy riêng một file,
ví dụ `python tests\test_safe_http.py`. GitHub Actions (`.github/workflows/tests.yml`) chạy toàn
bộ suite trên Python 3.11, 3.12 và 3.13, sau đó build Docker image và kiểm tra `/healthz`.

Kiểm thử giao diện bằng trình duyệt thật (cần Playwright và Chrome, không nằm trong CI):

```powershell
python tests\ui_audit.py --lang=vi,en,zh
```

## Chạy bằng Docker

Đã cài Docker Desktop hoặc Docker Engine với Docker Compose, tạo và cấu hình `.env` như ở trên, sau đó chạy từ thư mục gốc:

```powershell
docker compose up --build -d
docker compose ps
docker compose logs -f
```

Compose chạy hai service từ cùng một image, dùng chung volume SQLite `alibot_data`:

| Service | Lệnh | Health check |
| --- | --- | --- |
| `web` | gunicorn (`src/wsgi.py`), 1 worker × 8 thread | `GET /healthz` (kiểm tra cả kết nối SQLite) |
| `bot` | `python src/main.py` với `RUN_WEB=false` | file heartbeat được cập nhật sau mỗi chu kỳ kiểm tra feed |

Cả hai container chạy bằng user không đặc quyền (`uid 10001`), root filesystem chỉ đọc
(chỉ ghi được `/data` và `/tmp`) và bật `no-new-privileges`. SQLite chạy ở chế độ WAL và chờ
khóa tối đa 30 giây, nên hai tiến trình dùng chung một file không bị lỗi "database is locked".
Web chạy đúng 1 worker vì bộ đếm chống dò mật khẩu admin nằm trong bộ nhớ tiến trình.

Dashboard có tại <http://localhost:8080>; port chỉ mở trên `127.0.0.1` của máy chủ. Compose lưu SQLite trong volume `alibot_data`, nên dữ liệu vẫn còn sau khi container được tạo lại. Dừng container nhưng giữ dữ liệu:

```powershell
docker compose down
```

Muốn xóa cả dữ liệu SQLite trong volume (nên backup trước):

```powershell
docker compose down -v
```

### Backup và restore

`src/db_backup.py` tạo bản backup nhất quán ngay cả khi bot và web đang chạy, kiểm tra
`integrity_check` trước khi giữ, xoay vòng 14 bản gần nhất và lưu trạng thái cũ trước khi restore.

```powershell
python src\db_backup.py backup                     # local, vào .\backups
docker compose run --rm backup                     # Docker, vào ./backups trên máy chủ
docker compose run --rm backup restore /backups/<file> --yes   # sau khi `docker compose stop web bot`
```

Lịch chạy tự động, quy trình restore từng bước, RPO/RTO và nhật ký diễn tập:
[docs/backup-restore.md](docs/backup-restore.md).

### Public ra Internet

1. Đặt một reverse proxy có HTTPS (nginx, Caddy, Traefik...) trước `127.0.0.1:8080`.
2. Trong `.env`: đặt `DISCORD_REDIRECT_URI=https://<tên-miền>/auth/discord/callback` và
   `TRUST_PROXY=true` để Flask nhận đúng scheme, host và IP người dùng từ header `X-Forwarded-*`.
   Khi redirect URI là `https://`, cookie tự bật cờ `Secure` và có header HSTS; có thể ép bằng
   `COOKIE_SECURE=true/false`.
3. Cập nhật cùng redirect URI đó trong Discord Developer Portal.

`python src/main.py` vẫn dùng Flask development server; chỉ dùng cách này để chạy local.

## Lệnh Discord

Các lệnh hỗ trợ dạng prefix (bắt đầu bằng `_`) và slash command (`/`), trừ `/help` chỉ có dạng slash.

| Lệnh | Tác dụng | Ví dụ |
| --- | --- | --- |
| `ping` | Kiểm tra độ trễ bot. | `_ping` hoặc `/ping` |
| `getrss <url>` | Tìm liên kết RSS/Atom từ website. | `_getrss https://example.com` hoặc `/getrss url: https://example.com` |
| `test [url]` | Xem thử feed của website; nếu bỏ URL, dùng nguồn mẫu tích hợp. | `_test https://example.com` hoặc `/test url: https://example.com` |
| `setfeed <rss-url> [channel]` | Đăng ký feed vào channel; mặc định dùng channel hiện tại. | `_setfeed https://example.com/feed.xml #news` hoặc `/setfeed link_rss: https://example.com/feed.xml channel: #news` |
| `show` | Liệt kê feed trong server. | `_show` hoặc `/show` |
| `deletefeed <channel> [rss-url]` | Xóa feed đã chọn khỏi channel; bỏ RSS URL để xóa toàn bộ feed ở channel đó. | `_deletefeed #news https://example.com/feed.xml` hoặc `/deletefeed channel: #news` |
| `help` | Hiển thị danh sách lệnh. | `/help` |

`setfeed` và `deletefeed` cũng có slash command với tham số URL website thay cho RSS URL. Để xem tên tham số và tùy chọn khả dụng ngay trong Discord, dùng slash command tương ứng.
