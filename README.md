# ReadRSS lite
ReadRSS Lite is the free version of Aiko (ReadRSS) - a Discord bot built with Python, bringing RSS feed notifications to your Discord server. Stay updated with news sources like Youtube and much more.

ReadRSS Lite là phiên bản miễn phí của Aiko (ReadRSS) - một bot Discord được xây dựng bằng Python, giúp đưa thông báo từ RSS feed đến server Discord của bạn. Nhận thông báo từ các nguồn tin tức như Youtube và nhiều hơn nữa.

```
                        -- ABOUT US --
                                                       Summer 2024
         ██████╗  ██████╗██████╗ ███████╗██╗   ██╗     + HaoWasabi
        ██╔════╝ ██╔════╝██╔══██╗██╔════╝██║   ██║     + nguyluky
        ██║  ███╗██║     ██║  ██║█████╗  ██║   ██║     + NaelTuhline
        ██║   ██║██║     ██║  ██║██╔══╝  ╚██╗ ██╔╝     + tivibin789
        ╚██████╔╝╚██████╗██████╔╝███████╗ ╚████╔╝      + phusomnia
        ╚═════╝  ╚═════╝╚═════╝ ╚══════╝  ╚═══╝        + camdao
``` 
## Installation

1. Clone the repository.  
   Sao chép repository về máy.

2. Create a virtual environment and activate it.  
   Tạo môi trường ảo và kích hoạt nó.

3. Install dependencies:  
   Cài đặt các phụ thuộc:  
    `pip install -r requirements.txt`

4. Create a `.env` file and add the following information:  
    Tạo file `.env` và thêm thông tin sau:
```
DISCORD_TOKEN=your_bot_token_here
FIREBASE_CREDENTIALS=your_firebase_service_account_json
DISCORD_CLIENT_ID=your_discord_application_client_id
DISCORD_CLIENT_SECRET=your_discord_application_client_secret
DISCORD_REDIRECT_URI=http://localhost:8080/auth/discord/callback
FLASK_SECRET_KEY=replace_with_a_random_secret
WEB_HOST=127.0.0.1
WEB_PORT=8080
```
Generate the Flask key with `python -c "import secrets; print(secrets.token_hex(32))"`. A placeholder value must not be used in production.

5. In Discord Developer Portal, register the redirect URI above and enable OAuth scopes `identify` and `guilds`. Invite the bot to your server with View Channels, Send Messages, and Embed Links permissions.

6. Run the bot and website:
    Chạy bot:
    `python src/main.py`

The website uses Discord OAuth2 and stores the Discord account ID and profile in SQLite. OAuth tokens are held in process memory; signing out or restarting the app requires signing in again. Configure `COOKIE_SECURE=true` when serving the site over HTTPS. Keep all credentials in `.env`, never in source control.

The MVP includes a dashboard for authorized Discord servers and RSS/Atom feeds. Billing currently displays plans and records Pro requests as `pending`; it does not collect payments or activate paid features.


## **New Features / Tính năng mới**

- **Phân tích RSS bằng Gemini** (`/analyzerss`):
    - Phân tích nhanh nội dung từ một RSS link hoặc URL website bất kỳ, sử dụng AI Gemini để tóm tắt và nhận diện nội dung nổi bật.
    - Có thể dùng dưới dạng lệnh thường hoặc slash command.

- **Phân tích nhanh feed từ danh sách** (nút "Phân tích" trong lệnh `/show`):
    - Khi dùng lệnh `/show`, danh sách các feed sẽ có thêm nút "Phân tích" cho phép chọn feed và nhận kết quả phân tích nhanh bằng AI.

## **Basic slash commands / Các lệnh cơ bản**

- `/ping`: Check bot latency.  
Kiểm tra tốc độ phản hồi của bot.

- `/getrss url:<url web>`: Check if the website has an RSS feed.  
Kiểm tra xem trang web có link RSS không.

- `/test`: Send a test post from the fit.sgu website.  
Gửi thử bài đăng đầu tiên từ trang web fit.sgu.

- `/setfeed channel:<select text channel> url:<website url>`: Set up a channel to receive posts from the website.  
Thiết lập kênh để nhận thông báo bài đăng từ trang web bằng URL.

- `/deletefeed channel:<channel> rss:<rss link>`: Remove the RSS feed from the channel.  
Hủy thiết lập nhận thông báo từ link RSS đã đăng ký ở kênh chỉ định.

- `/show`: Show the list of registered RSS feeds in the server.  
Hiển thị danh sách các feed đã được đăng ký trong server. Có thể sử dụng nút "Phân tích" để phân tích nhanh nội dung feed.

**Note / Lưu ý**:  
The Lite version of ReadRSS has limited features and cannot be used in DM channels.  
Phiên bản Lite của ReadRSS bị giới hạn tính năng, không thể sử dụng ở các kênh DMChannel.

## **Other Information / Thông Tin Khác**

- **Feed**: Entity containing website information.  
Thực thể chứa thông tin trang web.

- **Entry**: The entity contains the website information of the website.
Thực thể chứa thông tin bài đăng của trang web.

- **Channel**: Server’s communication channels.  
Kênh liên lạc của server.

**Errors / Lỗi có thể gặp**:
- If the bot takes too long to respond, use command-based actions like `_ping` instead of slash commands (`/ping`).  
Nếu bot phản hồi chậm, hãy ưu tiên sử dụng các lệnh như `_ping` thay vì `/ping`.

---

This project is designed with a focus on efficient and responsive Discord integration.  
Dự án này được thiết kế với mục tiêu tích hợp hiệu quả và đáp ứng nhanh trong môi trường Discord.
