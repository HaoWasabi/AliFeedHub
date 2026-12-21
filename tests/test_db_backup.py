"""Backup/restore drill for the SQLite database (src/db_backup.py)."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import db_backup  # noqa: E402
from db_backup import BackupError, backup, inspect, list_backups, main, restore  # noqa: E402

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def users(db: Path):
    connection = sqlite3.connect(db)
    try:
        return [row[0] for row in connection.execute("SELECT discord_id FROM tbl_user ORDER BY discord_id")]
    finally:
        connection.close()


class BackupRestoreDrillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "data" / "db.sqlite3"
        self.db.parent.mkdir()
        self.backups = self.root / "backups"
        self._create_app_database()

    def _create_app_database(self):
        """Build the database through the real DAL layer, as the app does."""
        import dal.base_dal as base_dal
        from bll.singleton import Singleton
        from dal.feed_dal import FeedDAL
        from dal.subscription_dal import SubscriptionDAL
        from dal.user_dal import UserDAL
        from dto.user_dto import UserDTO

        previous = base_dal.db_path
        base_dal.db_path = str(self.db)
        Singleton._instances.clear()
        try:
            user_dal = UserDAL()
            for uid in ("1", "2", "3"):
                user_dal.save_user(UserDTO(uid, f"user{uid}"))
            SubscriptionDAL().ensure_free_plan("1")
            FeedDAL()
        finally:
            base_dal.db_path = previous
            Singleton._instances.clear()
        # The app runs SQLite in WAL mode; make sure the drill covers that.
        connection = sqlite3.connect(self.db)
        self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        connection.close()

    def test_full_drill_backup_damage_restore(self):
        # 1. Back up the healthy database.
        snapshot = backup(self.db, self.backups)
        self.assertEqual(inspect(snapshot)["tbl_user"], 3)
        self.assertFalse(Path(str(snapshot) + "-wal").exists(), "backup must be self-contained")

        # 2. Simulate an incident: data deleted and junk written.
        connection = sqlite3.connect(self.db)
        connection.execute("DELETE FROM tbl_user WHERE discord_id IN ('1', '2')")
        connection.execute("INSERT INTO tbl_user (discord_id, username) VALUES ('99', 'intruder')")
        connection.commit()
        connection.close()
        self.assertEqual(users(self.db), ["3", "99"])

        # 3. Restore.
        safety = restore(snapshot, self.db, self.backups)

        # 4. Data is back, and the damaged state was kept for investigation.
        self.assertEqual(users(self.db), ["1", "2", "3"])
        self.assertEqual(users(safety), ["3", "99"])
        self.assertTrue(safety.name.startswith(db_backup.PRE_RESTORE_PREFIX))
        self.assertEqual(inspect(self.db), inspect(snapshot))

        # 5. The app can keep writing to the restored database.
        connection = sqlite3.connect(self.db)
        connection.execute("INSERT INTO tbl_user (discord_id, username) VALUES ('4', 'new')")
        connection.commit()
        connection.close()
        self.assertEqual(users(self.db), ["1", "2", "3", "4"])

    def test_backup_while_app_has_open_write_transaction(self):
        """Online backup gives a consistent snapshot; uncommitted rows are excluded."""
        writer = sqlite3.connect(self.db, isolation_level=None)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO tbl_user (discord_id, username) VALUES ('50', 'uncommitted')")
            snapshot = backup(self.db, self.backups)
            writer.execute("COMMIT")
        finally:
            writer.close()
        self.assertEqual(users(snapshot), ["1", "2", "3"])
        self.assertEqual(users(self.db), ["1", "2", "3", "50"])

    def test_restore_refuses_corrupt_backup_and_leaves_database_untouched(self):
        bad = self.root / "broken.sqlite3"
        bad.write_bytes(b"this is not a database" * 100)
        with self.assertRaises(BackupError):
            restore(bad, self.db, self.backups)
        self.assertEqual(users(self.db), ["1", "2", "3"])
        self.assertEqual(list(self.backups.glob("*")) if self.backups.exists() else [], [])

    def test_truncated_backup_is_rejected(self):
        snapshot = backup(self.db, self.backups)
        data = snapshot.read_bytes()
        truncated = self.root / "truncated.sqlite3"
        truncated.write_bytes(data[: len(data) // 2])
        with self.assertRaises(BackupError):
            inspect(truncated)

    def test_rotation_keeps_newest_and_pre_restore_copies(self):
        made = [backup(self.db, self.backups, keep=3) for _ in range(5)]
        self.assertEqual(list_backups(self.backups), made[-3:])
        restore(made[-1], self.db, self.backups)
        backup(self.db, self.backups, keep=3)
        self.assertEqual(len(list(self.backups.glob(f"{db_backup.PRE_RESTORE_PREFIX}*"))), 1)
        self.assertEqual(len(list_backups(self.backups)), 3)

    def test_restore_onto_missing_database(self):
        snapshot = backup(self.db, self.backups)
        fresh = self.root / "new-host" / "db.sqlite3"
        self.assertIsNone(restore(snapshot, fresh, self.backups))
        self.assertEqual(users(fresh), ["1", "2", "3"])

    def test_cli_backup_verify_list_restore(self):
        common = ["--db", str(self.db)]
        self.assertEqual(main(common + ["backup", "--dest", str(self.backups)]), 0)
        snapshot = list_backups(self.backups)[-1]
        self.assertEqual(main(["verify", str(snapshot)]), 0)
        self.assertEqual(main(common + ["list", "--dest", str(self.backups)]), 0)
        # restore needs explicit confirmation
        self.assertEqual(main(common + ["restore", str(snapshot), "--dest", str(self.backups)]), 2)
        self.assertEqual(main(common + ["restore", str(snapshot), "--dest", str(self.backups), "--yes"]), 0)
        self.assertEqual(main(["verify", str(self.root / "missing.sqlite3")]), 1)

    def test_backup_dir_defaults(self):
        old = os.environ.pop("BACKUP_DIR", None)
        try:
            self.assertEqual(db_backup.default_backup_dir(self.db), self.db.parent / "backups")
            os.environ["BACKUP_DIR"] = str(self.backups)
            self.assertEqual(db_backup.default_backup_dir(self.db), self.backups)
        finally:
            os.environ.pop("BACKUP_DIR", None)
            if old is not None:
                os.environ["BACKUP_DIR"] = old


if __name__ == "__main__":
    unittest.main()
