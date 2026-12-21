import  os, sqlite3
import logging

logger = logging.getLogger('dal')

base_dir = os.path.dirname(os.path.dirname(os.path.dirname((os.path.abspath(__file__)))))  # Lấy thư mục gốc của dự án
db_path = os.getenv("DATABASE_PATH", os.path.join(base_dir, "db.sqlite3"))
_wal_enabled = set()

class BaseDAL:
    connection: sqlite3.Connection
    cursor: sqlite3.Cursor
    def __init__(self):
        # Sử dụng đường dẫn tuyệt đối đến tệp cơ sở dữ liệu
        self.create_table()
        pass
        
    def create_table(self):
        pass
    
    def open_connection(self):
        # The bot and the web server may run as separate processes sharing one
        # SQLite file: wait for locks instead of failing with "database is locked".
        self.connection = sqlite3.connect(
            db_path, detect_types=sqlite3.PARSE_DECLTYPES, timeout=30
        )
        if db_path not in _wal_enabled:
            try:
                self.connection.execute("PRAGMA journal_mode=WAL")
                _wal_enabled.add(db_path)
            except sqlite3.Error:
                logger.warning("Could not enable WAL mode for %s", db_path)
        self.cursor = self.connection.cursor()
    
    def close_connection(self):
        self.connection.close()
    