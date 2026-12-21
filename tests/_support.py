"""Shared test helpers.

Each test module that touches SQLite calls ``isolate_database()`` in its
``setUpModule``. This gives the module its own empty database and drops the
cached BLL singletons, so modules do not see each other's data when the whole
suite runs in one process (``python -m unittest discover -s tests -t .``).
"""
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC = str(PROJECT_ROOT / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

_temp_dirs = []


def isolate_database() -> str:
    import dal.base_dal as base_dal
    from bll.singleton import Singleton

    temp_dir = tempfile.TemporaryDirectory(prefix="alibot-test-")
    _temp_dirs.append(temp_dir)  # removed when the interpreter exits
    path = os.path.join(temp_dir.name, "test.sqlite3")
    base_dal.db_path = path
    os.environ["DATABASE_PATH"] = path
    Singleton._instances.clear()

    web_app = sys.modules.get("web.app")
    if web_app is not None:
        # Per-process admin login throttle; start every module with a clean slate.
        web_app._admin_failures.clear()
    return path
