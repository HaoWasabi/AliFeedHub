# Ali Feed Hub
Ali Feed Hub là bot Discord nhận tin từ các nguồn RSS/Atom và tự động gửi bài viết mới vào channel đã chọn. Dự án có thêm dashboard Flask (đăng nhập bằng Discord OAuth) để quản lý feed, đăng ký gói và trang quản trị cho admin.
Dữ liệu được lưu trong SQLite.

## Tính năng
- Bot Discord với lệnh prefix `_` và slash command: dò RSS từ website, xem thử feed, đăng ký, liệt kê và xóa feed.
- Dashboard web: xem server, thêm/tắt/xóa feed, xem chi tiết feed và bài đã gửi, phân quyền quản lý feed cho role hoặc thành viên.
- Gói dịch vụ (`free`, `pro` và các gói admin tạo thêm) giới hạn số server, số feed và tần suất cập nhật.
  Người dùng gửi yêu cầu đổi gói ở trang `/billing`, admin duyệt hoặc từ chối. Chưa có thanh toán trực tuyến.
- Trang quản trị `/admin`: thống kê, quản lý người dùng (khóa/mở, đổi gói), gói, khuyến mãi và tài khoản admin.
- Giao diện 3 ngôn ngữ: Tiếng Việt (mặc định), English, 中文.
- Chống SSRF cho mọi request ra ngoài, backup/restore SQLite, chạy production bằng Docker.

## Cách bot gửi tin
Bot chạy vòng kiểm tra mỗi 60 giây. Mỗi feed được đọc lại theo khoảng cập nhật của gói thuộc
về chủ sở hữu server (người đầu tiên thêm feed vào server đó): gói `free` mặc định 86 400 giây
(1 ngày), gói `pro` 60 giây. Trước khi gửi bài đầu tiên, feed được kiểm tra ở mọi chu kỳ.

Khi gặp lỗi mạng hoặc máy chủ tạm thời, bot thử đọc feed tối đa 3 lần với
backoff tăng dần; nếu cùng một feed tiếp tục lỗi trong 24 giờ, bot gửi một cảnh
báo vào channel đang theo dõi feed.
Thời điểm lỗi và trạng thái cảnh báo được lưu trong SQLite để không bị mất khi
bot khởi động lại; khi feed hoạt động lại, trạng thái lỗi được xóa.
Bot lưu từng entry ở trạng thái `pending` trước khi gửi và chuyển sang `sent`
sau khi Discord chấp nhận tin nhắn; entry đang chờ sẽ được thử lại ở lần kiểm
tra kế tiếp. Các entry mới được gửi từ cũ đến mới; lần đầu thêm feed vẫn chỉ gửi
bài mới nhất để tránh phát lại toàn bộ lịch sử.

### Gói và giới hạn
| Gói | Số server | Số feed | Khoảng cập nhật |
| --- | --- | --- | --- |
| `free` | 3 | 5 | 86 400 giây |
| `pro` | 20 | 100 | 60 giây |

Đây là giá trị tạo sẵn khi khởi tạo database; admin sửa được trong `/admin/plans`. Giới hạn
tính theo chủ sở hữu server: feed do người khác thêm vào server đó vẫn tính vào gói của chủ sở hữu.
Server không còn feed nào đang hoạt động sẽ thuộc về người tiếp theo thêm feed.
Khi một yêu cầu đổi gói đang chờ duyệt, người dùng vẫn giữ gói hiện tại.

### Quyền quản lý feed
Bot và dashboard dùng chung một quy tắc (`src/utils/permissions.py`). Người dùng được thêm, tắt
hoặc xóa feed của một server nếu là chủ server, có quyền **Administrator** hoặc **Manage Server**,
có role được server cấu hình là người quản lý feed, hoặc được cấp quyền trực tiếp. Chỉ chủ server
và quản trị viên mới được phân quyền cho người khác (trên trang feed của server trong dashboard).
Channel nhận tin phải thuộc đúng server đang thao tác.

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

Link hiển thị trên dashboard và trong tin nhắn Discord được kiểm tra bởi `src/utils/url_safety.py`.

## Giao diện
![Trang giới thiệu Ali Feed Hub](docs/screenshots/landing-page.png)

## Cấu trúc thư mục
| Đường dẫn | Nội dung |
| --- | --- |
| `src/main.py` | Điểm khởi động bot (và dashboard nếu `RUN_WEB` bật) |
| `src/wsgi.py` | Entry point cho gunicorn (chỉ dashboard) |
| `src/cogs/` | Lệnh Discord và vòng kiểm tra feed (`events.py`) |
| `src/bll/`, `src/dal/`, `src/dto/` | Nghiệp vụ, truy cập SQLite, đối tượng dữ liệu |
| `src/gui/` | Embed và nút bấm Discord |
| `src/utils/` | Đọc RSS, HTTP an toàn, kiểm tra URL, phân quyền |
| `src/web/` | Flask app, template, CSS, bản dịch (`translations/*.json`) |
| `src/create_admin.py` | Tạo hoặc đặt lại mật khẩu tài khoản admin |
| `src/db_backup.py` | Backup, kiểm tra và restore SQLite |
| `src/healthcheck.py` | Health check cho container `web` và `bot` |
| `tests/` | Unit test, test trình duyệt (Playwright) và `ui_audit.py` |
| `docs/` | Sơ đồ dữ liệu (`ERD.dbml`), quy trình backup/restore, ảnh chụp |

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
4. Trong phần OAuth2, thêm redirect URI chính xác: `http://localhost:8080/auth/discord/callback`. Dashboard cần scopes `identify` và `guilds`.
5. Không cần Firebase hay API key AI: ứng dụng chỉ dùng SQLite.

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

### Biến môi trường
| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `DISCORD_TOKEN` | (bắt buộc cho bot) | Bot token |
| `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` | | OAuth2 cho dashboard |
| `DISCORD_BOT_CLIENT_ID` | `DISCORD_CLIENT_ID` | Application ID dùng trong liên kết mời bot |
| `DISCORD_REDIRECT_URI` | `http://localhost:8080/auth/discord/callback` | Redirect URI OAuth2 |
| `FLASK_SECRET_KEY` | ngẫu nhiên mỗi lần chạy | Ký cookie, mã hóa token OAuth; bắt buộc để đăng nhập |
| `WEB_HOST`, `WEB_PORT` | `0.0.0.0`, `8080` | Địa chỉ dashboard khi chạy `src/main.py` |
| `RUN_WEB` | `true` | `false` để `src/main.py` chỉ chạy bot |
| `COOKIE_SECURE` | tự bật khi redirect URI là `https://` | Ép cờ `Secure` cho cookie |
| `TRUST_PROXY` | `false` | Tin header `X-Forwarded-*` khi đứng sau reverse proxy |
| `DATABASE_PATH` | `db.sqlite3` ở thư mục gốc | Đường dẫn file SQLite; không đặt giá trị rỗng |
| `FEED_MAX_ENTRIES` | `50` | Số entry đọc mỗi lần kiểm tra feed |
| `FEED_MAX_SEND_PER_CYCLE` | `10` | Số tin tối đa mỗi feed mỗi chu kỳ |
| `PROMOTIONS_UI_ENABLED` | `0` | `1` để hiện mục khuyến mãi trong trang admin |
| `LOG_LEVEL` | `INFO` | Mức log của gunicorn/`src/wsgi.py` |
| `HEARTBEAT_FILE`, `HEARTBEAT_MAX_AGE` | `/tmp/alibot-heartbeat`, `300` | Health check của bot trong Docker |
| `BACKUP_DIR`, `BACKUP_KEEP` | `backups` cạnh DB, `14` | Thư mục và số bản backup giữ lại |

## Chạy local
Từ thư mục gốc dự án, sau khi cài dependencies và cấu hình `.env`:
```powershell
python src\main.py
```
Bot và dashboard Flask sẽ chạy cùng lúc. Mở dashboard tại <http://localhost:8080>. SQLite mặc định được tạo tại `db.sqlite3` trong thư mục dự án. Dừng tiến trình bằng `Ctrl+C`.
Muốn chỉ chạy bot (không bật dashboard), đặt `RUN_WEB=false`.

### Tài khoản admin
Trang quản trị ở <http://localhost:8080/admin/login>. Tạo tài khoản admin đầu tiên (hoặc đặt lại mật khẩu):
```powershell
python src\create_admin.py admin            # bỏ mật khẩu để sinh ngẫu nhiên và in ra một lần
docker compose run --rm web python src/create_admin.py admin   # khi chạy bằng Docker
```
Sau khi đăng nhập, có thể đổi mật khẩu và tạo thêm admin ngay trong trang quản trị.

## Kiểm thử
Từ thư mục gốc, trong môi trường đã cài `requirements.txt`:
```powershell
python -m unittest discover -s tests -t .
python src\web\extract_messages.py   # báo bản dịch EN/中文 còn thiếu (thoát mã 1 nếu thiếu)
```
Bộ test không cần Discord token hay mạng: Discord API và DNS được giả lập, mỗi module test dùng
một file SQLite tạm riêng nên không bao giờ ghi vào `db.sqlite3`. Có thể chạy riêng một file,
ví dụ `python tests\test_safe_http.py`.

Test trình duyệt (`tests/test_e2e_browser.py`: đăng nhập, quản lý feed, phân quyền, trang admin)
cần `requirements-dev.txt` và Chromium của Playwright; test này bị bỏ qua nếu không đặt `E2E=1`:
```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
$env:E2E = "1"; python -m unittest tests.test_e2e_browser -v
```
Chụp ảnh toàn bộ trang để rà giao diện (ghi vào `.ui_audit/`, cần Chrome):
```powershell
python tests\ui_audit.py --lang=vi,en,zh
```
GitHub Actions (`.github/workflows/tests.yml`) kiểm tra bản dịch và chạy toàn bộ unit test trên
Python 3.11, 3.12 và 3.13, chạy test trình duyệt, sau đó build Docker image và kiểm tra `/healthz`.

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
`setfeed` và `deletefeed` cần quyền quản lý feed (xem [Quyền quản lý feed](#quyền-quản-lý-feed));
`setfeed` từ chối khi vượt giới hạn gói.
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
