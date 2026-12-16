# Ali Feed Hub

Ali Feed Hub là bot Discord nhận tin từ các nguồn RSS/Atom và tự động gửi bài viết mới vào channel đã chọn. Dự án cũng có dashboard Flask để quản lý feed bằng Discord OAuth, và có thể dùng Gemini để tóm tắt nội dung RSS.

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

## Giao diện

![Trang giới thiệu Ali Feed Hub](docs/screenshots/landing-page.png)

## Yêu cầu

- Python 3.11 trở lên (khuyến nghị).
- Một ứng dụng Discord có bot và cấu hình OAuth2.
- Gemini API key nếu muốn dùng lệnh phân tích RSS.
- Docker Compose nếu chạy bằng Docker.

## Cấu hình Discord và API

1. Tạo ứng dụng tại [Discord Developer Portal](https://discord.com/developers/applications), thêm bot và lấy bot token.
2. Bật **Message Content Intent** trong phần Bot để dùng các lệnh prefix bắt đầu bằng `_`.
3. Mời bot vào server với scopes `bot` và `applications.commands`. Cấp quyền xem channel, gửi tin nhắn và nhúng liên kết.
4. Trong phần OAuth2, thêm redirect URI chính xác: `http://localhost:8080/auth/discord/callback`. Dashboard cần scopes `identify` và `guilds`; người dùng phải có quyền quản trị server để quản lý feed.
5. Tạo Gemini API key nếu cần phân tích RSS. Không cần tạo Firebase project: ứng dụng hiện lưu dữ liệu bằng SQLite; dù một số thư viện Firebase có trong dependencies, mã hiện tại không sử dụng Firebase.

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
GEMINI_API_KEY=your-gemini-api-key
WEB_HOST=127.0.0.1
WEB_PORT=8080
COOKIE_SECURE=false
```

Tạo `FLASK_SECRET_KEY` ngẫu nhiên bằng:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Tạo `FLASK_SECRET_KEY` một lần rồi giữ nguyên giá trị này qua các lần khởi động. Khóa này dùng để giữ cookie đăng nhập hợp lệ và mã hóa token OAuth được lưu trong SQLite; nếu thay đổi hoặc để trống, người dùng sẽ phải đăng nhập lại. Phiên đăng nhập được giữ tối đa 30 ngày và kết thúc sớm hơn nếu người dùng đăng xuất hoặc Discord thu hồi/expire refresh token.

`DISCORD_TOKEN` là bắt buộc để chạy bot. OAuth client ID, secret và redirect URI cần thiết để đăng nhập dashboard; `DISCORD_BOT_CLIENT_ID` dùng cho liên kết mời bot và có thể đặt cùng application ID với `DISCORD_CLIENT_ID`. Nếu để trống, ứng dụng dùng `DISCORD_CLIENT_ID`. Gemini key chỉ cần cho lệnh `analyzerss`. Có thể để trống Gemini key nếu không dùng tính năng này. Giữ file `.env` riêng tư và không commit token hoặc API key.

## Chạy local

Từ thư mục gốc dự án, sau khi cài dependencies và cấu hình `.env`:

```powershell
python src\main.py
```

Bot và dashboard Flask sẽ chạy cùng lúc. Mở dashboard tại <http://localhost:8080>. SQLite mặc định được tạo tại `db.sqlite3` trong thư mục dự án. Dừng tiến trình bằng `Ctrl+C`.

## Chạy bằng Docker

Đã cài Docker Desktop hoặc Docker Engine với Docker Compose, tạo và cấu hình `.env` như ở trên, sau đó chạy từ thư mục gốc:

```powershell
docker compose up --build -d
docker compose logs -f
```

Dashboard có tại <http://localhost:8080>. Compose lưu SQLite trong volume `alibot_data`, nên dữ liệu vẫn còn sau khi container được tạo lại. Dừng container nhưng giữ dữ liệu:

```powershell
docker compose down
```

Muốn xóa cả dữ liệu SQLite trong volume:

```powershell
docker compose down -v
```

Compose hiện chạy Flask development server, phù hợp cho local hoặc thử nghiệm. Trước khi public production, thay bằng WSGI server phù hợp và đặt HTTPS qua reverse proxy; đồng thời đặt `COOKIE_SECURE=true` và cập nhật redirect URI trong `.env` cùng Discord Developer Portal cho khớp địa chỉ HTTPS thực tế.

## Lệnh Discord

Các lệnh hỗ trợ dạng prefix (bắt đầu bằng `_`) và slash command (`/`), trừ `/help` chỉ có dạng slash.

| Lệnh | Tác dụng | Ví dụ |
| --- | --- | --- |
| `ping` | Kiểm tra độ trễ bot. | `_ping` hoặc `/ping` |
| `getrss <url>` | Tìm liên kết RSS/Atom từ website. | `_getrss https://example.com` hoặc `/getrss url: https://example.com` |
| `test [url]` | Xem thử feed của website; nếu bỏ URL, dùng nguồn mẫu tích hợp. | `_test https://example.com` hoặc `/test url: https://example.com` |
| `setfeed <rss-url> [channel]` | Đăng ký feed vào channel; mặc định dùng channel hiện tại. | `_setfeed https://example.com/feed.xml #news` hoặc `/setfeed link_rss: https://example.com/feed.xml channel: #news` |
| `show` | Liệt kê feed trong server; nút **Phân tích** cho phép chọn feed để tóm tắt. | `_show` hoặc `/show` |
| `deletefeed <channel> [rss-url]` | Xóa feed đã chọn khỏi channel; bỏ RSS URL để xóa toàn bộ feed ở channel đó. | `_deletefeed #news https://example.com/feed.xml` hoặc `/deletefeed channel: #news` |
| `analyzerss <rss-url>` | Phân tích tối đa 5 bài mới nhất bằng Gemini. | `_analyzerss https://example.com/feed.xml` hoặc `/analyzerss url: https://example.com` |
| `help` | Hiển thị danh sách lệnh. | `/help` |

`setfeed` và `deletefeed` cũng có slash command với tham số URL website thay cho RSS URL. Để xem tên tham số và tùy chọn khả dụng ngay trong Discord, dùng slash command tương ứng.
