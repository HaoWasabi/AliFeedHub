import  os, sqlite3
import logging
import threading

logger = logging.getLogger('dal')

base_dir = os.path.dirname(os.path.dirname(os.path.dirname((os.path.abspath(__file__)))))  # Lấy thư mục gốc của dự án
db_path = os.getenv("DATABASE_PATH", os.path.join(base_dir, "db.sqlite3"))
_wal_enabled = set()


class BaseDAL:
    """Base of every DAL. DAL objects are shared (BLL singletons) while gunicorn
    serves requests from several threads, so the open connection and cursor are
    kept per thread: one request can never use or close another one's connection.
    """

    def __init__(self):
        # Sử dụng đường dẫn tuyệt đối đến tệp cơ sở dữ liệu
        self.create_table()
        pass

    def _thread_state(self) -> threading.local:
        state = self.__dict__.get("_dal_local")
        if state is None:
            state = self.__dict__.setdefault("_dal_local", threading.local())
        return state

    @property
    def connection(self) -> sqlite3.Connection:
        return self._thread_state().connection

    @connection.setter
    def connection(self, value: sqlite3.Connection):
        self._thread_state().connection = value

    @property
    def cursor(self) -> sqlite3.Cursor:
        return self._thread_state().cursor

    @cursor.setter
    def cursor(self, value: sqlite3.Cursor):
        self._thread_state().cursor = value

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
