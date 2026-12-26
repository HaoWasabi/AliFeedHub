# Backup và restore SQLite

Toàn bộ dữ liệu (user, feed, bài đã gửi, trạng thái lỗi feed, phân quyền quản lý feed, admin, gói,
đăng ký và yêu cầu đổi gói, khuyến mãi, phiên OAuth đã mã hóa) nằm trong một file SQLite
(`DATABASE_PATH`, mặc định `db.sqlite3`), gồm 14 bảng mô tả trong [ERD.dbml](ERD.dbml).
Công cụ: `src/db_backup.py`.

## Mục tiêu

| | Giá trị | Ghi chú |
| --- | --- | --- |
| RPO (mất tối đa) | 24 giờ với lịch chạy hằng ngày | Chạy dày hơn nếu cần; mỗi lần chỉ mất khoảng 0,03 giây với DB hiện tại |
| RTO (thời gian khôi phục) | Dưới 5 phút | Dừng service, restore, khởi động lại |
| Số bản giữ lại | 14 bản gần nhất (`BACKUP_KEEP`) | Bản `pre-restore-*` không bị xóa tự động |

Sau khi restore, phải giữ nguyên `FLASK_SECRET_KEY` cũ trong `.env`. Token OAuth trong DB được mã hóa
bằng khóa này; nếu khóa khác, người dùng chỉ cần đăng nhập Discord lại, dữ liệu khác không ảnh hưởng.

## Cơ chế

- `backup` dùng backup API của SQLite: an toàn khi bot và web đang chạy (kể cả chế độ WAL), bản sao là
  một thời điểm nhất quán, giao dịch chưa commit không bị chép vào.
- Mỗi bản được ghi dưới tên tạm `.partial`, chạy `PRAGMA integrity_check`, rồi mới đổi tên. Bản backup
  là file độc lập (không cần file `-wal` đi kèm).
- `restore` từ chối file hỏng hoặc không phải SQLite, lưu DB hiện tại thành `pre-restore-<thời gian>.sqlite3`,
  chép bản backup vào, rồi so số dòng từng bảng với bản backup.

## Lệnh

Chạy local (từ thư mục gốc):

```powershell
python src\db_backup.py backup                    # tạo backup vào .\backups
python src\db_backup.py list
python src\db_backup.py verify backups\alibot-<thời gian>.sqlite3
python src\db_backup.py restore backups\alibot-<thời gian>.sqlite3 --yes
```

Docker (service `backup` thuộc profile `tools`, ghi vào thư mục `./backups` trên máy chủ, nằm ngoài
volume dữ liệu nên `docker compose down -v` không xóa backup):

```bash
mkdir -p backups && sudo chown 10001:10001 backups   # Linux: container chạy bằng uid 10001
docker compose run --rm backup
docker compose run --rm backup list
```

## Lịch chạy tự động

Linux (cron, 03:15 mỗi ngày):

```cron
15 3 * * * cd /opt/alibot && docker compose run --rm backup >> backups/backup.log 2>&1
```

Windows (Task Scheduler, chạy local):

```powershell
schtasks /Create /SC DAILY /ST 03:15 /TN "AliFeedHub backup" `
  /TR "cmd /c cd /d D:\path\to\AliBot && .venv\Scripts\python.exe src\db_backup.py backup >> backups\backup.log 2>&1"
```

Nên chép thư mục `backups` sang nơi khác máy chủ (ổ khác, cloud storage) để không mất cả DB lẫn backup
khi hỏng máy.

## Quy trình restore

1. Dừng ứng dụng để không còn tiến trình ghi vào DB:
   `docker compose stop web bot` (hoặc dừng `python src\main.py`).
2. Chọn bản cần khôi phục và kiểm tra: `docker compose run --rm backup list`, rồi
   `docker compose run --rm backup verify /backups/<file>`.
3. Restore: `docker compose run --rm backup restore /backups/<file> --yes`.
   Lệnh in ra vị trí bản `pre-restore-*` (trạng thái trước khi restore).
4. Khởi động lại: `docker compose start web bot`, rồi kiểm tra `docker compose ps` (cả hai `healthy`)
   và đăng nhập dashboard.
5. Muốn quay lại trạng thái trước restore: restore bản `pre-restore-*` theo đúng các bước trên.

Bot gửi bài theo trạng thái `pending`/`sent` trong DB, nên sau khi restore về bản cũ, những bài xuất
hiện sau thời điểm backup sẽ được gửi lại (tối đa `FEED_MAX_SEND_PER_CYCLE` bài mỗi feed mỗi chu kỳ).

## Diễn tập

Tự động: `python tests\test_db_backup.py` (cũng chạy trong CI). Kịch bản: tạo DB bằng lớp DAL thật ở
chế độ WAL, backup, xóa và chèn dữ liệu sai, restore, kiểm tra dữ liệu về đúng, bản `pre-restore` giữ
trạng thái hỏng, ứng dụng ghi tiếp được. Kèm các trường hợp: backup khi đang có giao dịch ghi mở, file
backup hỏng hoặc bị cắt cụt bị từ chối, xoay vòng bản cũ, restore sang máy mới chưa có DB.

Nên diễn tập thủ công trên dữ liệu thật mỗi quý, restore vào thư mục tạm (không đụng DB đang chạy):

```bash
python src/db_backup.py backup --dest /tmp/drill
python src/db_backup.py --db /tmp/drill/restored.sqlite3 restore /tmp/drill/alibot-<thời gian>.sqlite3 --dest /tmp/drill --yes
DATABASE_PATH=/tmp/drill/restored.sqlite3 python -c "import sys; sys.path.insert(0,'src'); from web.app import app; print(app.test_client().get('/healthz').get_json())"
```

### Nhật ký diễn tập

| Ngày | Dữ liệu | Kết quả |
| --- | --- | --- |
| 2026-12-21 | `db.sqlite3` thật (139 KB; 12 bảng: 20 entry, 3 feed, 6 server, 7 lượt đăng nhập...) | Backup 0,03 s, `verify` OK; restore sang thư mục mới khớp số dòng cả 12 bảng; app chạy trên DB khôi phục trả `/healthz` 200 và trang chủ 200; file backup bị cắt cụt bị từ chối (`database disk image is malformed`); hash SHA-256 của DB thật không đổi trước và sau diễn tập |
