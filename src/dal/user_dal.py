import sqlite3
from typing import Optional

from dto.user_dto import UserDTO
from .base_dal import BaseDAL, logger


class UserDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_user(
                    discord_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    global_name TEXT,
                    avatar_url TEXT,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_login_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    discord_id TEXT NOT NULL,
                    login_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (discord_id) REFERENCES tbl_user(discord_id)
                )
            """)
            columns = {row[1] for row in self.cursor.execute("PRAGMA table_info(tbl_user)")}
            if "is_active" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_user ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_user': {e}")
            raise
        finally:
            self.close_connection()

    def save_user(self, user: UserDTO) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                INSERT INTO tbl_user (discord_id, username, global_name, avatar_url, created_time)
                VALUES (?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                ON CONFLICT(discord_id) DO UPDATE SET
                    username = excluded.username,
                    global_name = excluded.global_name,
                    avatar_url = excluded.avatar_url
            """, (
                user.get_discord_id(),
                user.get_username(),
                user.get_global_name(),
                user.get_avatar_url(),
                user.get_created_time(),
            ))
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error saving user {user.get_discord_id()}: {e}")
            return False
        finally:
            self.close_connection()

    def record_login(self, discord_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT INTO tbl_login_history (discord_id) VALUES (?)",
                (discord_id,),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error recording login for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def get_user(self, discord_id: str) -> Optional[UserDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT discord_id, username, global_name, avatar_url, created_time, is_active
                FROM tbl_user WHERE discord_id = ?
            """, (discord_id,))
            row = self.cursor.fetchone()
            if row:
                return UserDTO(*row)
            return None
        except sqlite3.Error as e:
            logger.error(f"Error fetching user {discord_id}: {e}")
            return None
        finally:
            self.close_connection()

    def get_all_users(self) -> list[UserDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT discord_id, username, global_name, avatar_url, created_time, is_active
                FROM tbl_user ORDER BY created_time DESC, discord_id
            """)
            return [UserDTO(*row) for row in self.cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error listing users: {e}")
            return []
        finally:
            self.close_connection()

    def set_active(self, discord_id: str, is_active: bool) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_user SET is_active = ? WHERE discord_id = ?",
                (1 if is_active else 0, discord_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating user {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def get_login_history(self, discord_id: str, limit: int = 10) -> list:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT login_time FROM tbl_login_history WHERE discord_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (discord_id, limit),
            )
            return [row[0] for row in self.cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error fetching login history for {discord_id}: {e}")
            return []
        finally:
            self.close_connection()
