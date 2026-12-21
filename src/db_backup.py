"""Backup and restore for the SQLite database.

    python src/db_backup.py backup  [--dest DIR] [--keep N]
    python src/db_backup.py list    [--dest DIR]
    python src/db_backup.py verify  FILE
    python src/db_backup.py restore FILE --yes [--dest DIR]

Options shared by all commands: --db PATH (default: $DATABASE_PATH, else
<project>/db.sqlite3). Backups go to --dest, else $BACKUP_DIR, else a
"backups" folder next to the database.

How it stays consistent
- backup uses SQLite's online backup API, so it is safe while the bot and the
  web server are running (WAL mode included): the copy is a single
  point-in-time snapshot, never a half-written file.
- Every backup is checked with PRAGMA integrity_check before it is kept, and is
  written under a temporary name first, so an interrupted run leaves no
  half-finished backup behind.
- restore refuses a backup that fails integrity_check, first saves the current
  database as pre-restore-<time>.sqlite3, then copies the backup in with the
  backup API and checks the result. Stop the bot and web services before
  restoring so they do not keep writing old state.
"""
import argparse
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKUP_PREFIX = "alibot-"
PRE_RESTORE_PREFIX = "pre-restore-"
SUFFIX = ".sqlite3"
DEFAULT_KEEP = 14


class BackupError(RuntimeError):
    pass


# ---------------------------------------------------------------- helpers
def default_db_path() -> Path:
    return Path(os.getenv("DATABASE_PATH") or PROJECT_ROOT / "db.sqlite3")


def default_backup_dir(db_path: Path) -> Path:
    return Path(os.getenv("BACKUP_DIR") or db_path.parent / "backups")


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _connect_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise BackupError(f"Database file not found: {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)


def inspect(path: Path) -> Dict[str, int]:
    """Run integrity_check and return {table: row_count}. Raises BackupError."""
    try:
        connection = _connect_read_only(path)
        try:
            result = connection.execute("PRAGMA integrity_check").fetchall()
            if result != [("ok",)]:
                raise BackupError(f"integrity_check failed for {path}: {result[:3]}")
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            return {
                table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                for table in tables
            }
        finally:
            connection.close()
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"{path} is not a readable SQLite database: {exc}") from exc


def _copy_database(source: Path, target: Path) -> None:
    """Point-in-time copy of source into target using the SQLite backup API."""
    src = _connect_read_only(source)
    try:
        dst = sqlite3.connect(str(target), timeout=30)
        try:
            src.backup(dst)
            # A standalone backup file should not depend on a -wal sidecar.
            dst.execute("PRAGMA journal_mode=DELETE")
        finally:
            dst.close()
    finally:
        src.close()


def list_backups(backup_dir: Path) -> List[Path]:
    if not backup_dir.is_dir():
        return []
    return sorted(
        p for p in backup_dir.glob(f"{BACKUP_PREFIX}*{SUFFIX}") if p.is_file()
    )


def rotate(backup_dir: Path, keep: int) -> List[Path]:
    """Delete the oldest regular backups beyond `keep`. pre-restore copies are kept."""
    removed = []
    if keep <= 0:
        return removed
    for old in list_backups(backup_dir)[:-keep]:
        old.unlink()
        removed.append(old)
    return removed


# ---------------------------------------------------------------- operations
def backup(db_path: Path, backup_dir: Path, keep: int = DEFAULT_KEEP,
           prefix: str = BACKUP_PREFIX) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    final = backup_dir / f"{prefix}{_timestamp()}{SUFFIX}"
    partial = final.with_name(final.name + ".partial")
    try:
        _copy_database(db_path, partial)
        inspect(partial)
        os.replace(partial, final)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    if prefix == BACKUP_PREFIX:
        rotate(backup_dir, keep)
    return final


def restore(backup_file: Path, db_path: Path, backup_dir: Path) -> Optional[Path]:
    """Replace db_path with backup_file. Returns the pre-restore safety copy (if any)."""
    expected = inspect(backup_file)  # refuse corrupt / non-SQLite files up front

    safety_copy = None
    if db_path.exists():
        safety_copy = backup(db_path, backup_dir, prefix=PRE_RESTORE_PREFIX)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    src = _connect_read_only(backup_file)
    try:
        dst = sqlite3.connect(str(db_path), timeout=30)
        try:
            # Overwrites every page of the live database, WAL included, in one step.
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    actual = inspect(db_path)
    if actual != expected:
        raise BackupError(
            f"Restored database does not match the backup (expected {expected}, got {actual}). "
            f"Previous state is saved in {safety_copy}."
        )
    return safety_copy


# ---------------------------------------------------------------- CLI
def _format_counts(counts: Dict[str, int]) -> str:
    return ", ".join(f"{table}={rows}" for table, rows in counts.items()) or "(no tables)"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Backup/restore the Ali Feed Hub SQLite database.")
    parser.add_argument("--db", type=Path, default=None, help="database path")
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="create a verified backup")
    p_backup.add_argument("--dest", type=Path)
    p_backup.add_argument("--keep", type=int, default=int(os.getenv("BACKUP_KEEP", DEFAULT_KEEP)),
                          help=f"number of backups to keep (default {DEFAULT_KEEP}, 0 = keep all)")

    p_list = sub.add_parser("list", help="list backups, oldest first")
    p_list.add_argument("--dest", type=Path)

    p_verify = sub.add_parser("verify", help="check a backup file")
    p_verify.add_argument("file", type=Path)

    p_restore = sub.add_parser("restore", help="replace the database with a backup")
    p_restore.add_argument("file", type=Path)
    p_restore.add_argument("--dest", type=Path, help="where to save the pre-restore copy")
    p_restore.add_argument("--yes", action="store_true",
                           help="confirm: bot and web are stopped and the database may be replaced")

    args = parser.parse_args(argv)
    db_path = args.db or default_db_path()
    backup_dir = getattr(args, "dest", None) or default_backup_dir(db_path)

    try:
        if args.command == "backup":
            started = time.monotonic()
            path = backup(db_path, backup_dir, keep=args.keep)
            print(f"Backup created: {path} ({path.stat().st_size} bytes, "
                  f"{time.monotonic() - started:.2f}s)")
            print(f"Tables: {_format_counts(inspect(path))}")
        elif args.command == "list":
            backups = list_backups(backup_dir)
            for path in backups:
                print(f"{path}  {path.stat().st_size} bytes")
            print(f"{len(backups)} backup(s) in {backup_dir}")
        elif args.command == "verify":
            counts = inspect(args.file)
            print(f"OK: {args.file}")
            print(f"Tables: {_format_counts(counts)}")
        elif args.command == "restore":
            if not args.yes:
                print("Refusing to restore without --yes. Stop the bot and web services first.",
                      file=sys.stderr)
                return 2
            safety = restore(args.file, db_path, backup_dir)
            print(f"Restored {args.file} -> {db_path}")
            if safety:
                print(f"Previous database saved as {safety}")
            print(f"Tables: {_format_counts(inspect(db_path))}")
    except BackupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
