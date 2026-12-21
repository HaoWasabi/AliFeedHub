import sqlite3
from typing import Optional

from dto.admin_dto import AdminDTO
from .base_dal import BaseDAL, logger


class AdminDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_admin(
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_admin': {e}")
            raise
        finally:
            self.close_connection()

    def save_admin(self, username: str, password_hash: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                INSERT INTO tbl_admin (username, password_hash) VALUES (?, ?)
                ON CONFLICT(username) DO UPDATE SET password_hash = excluded.password_hash
            """, (username, password_hash))
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error saving admin {username}: {e}")
            return False
        finally:
            self.close_connection()

    def insert_admin(self, username: str, password_hash: str) -> bool:
        """Insert a new admin; return False if the username already exists."""
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT INTO tbl_admin (username, password_hash) VALUES (?, ?)",
                (username, password_hash),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error inserting admin {username}: {e}")
            return False
        finally:
            self.close_connection()

    def update_password(self, username: str, password_hash: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_admin SET password_hash = ? WHERE username = ?",
                (password_hash, username),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating password for admin {username}: {e}")
            return False
        finally:
            self.close_connection()

    def get_admin(self, username: str) -> Optional[AdminDTO]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT username, password_hash, created_time FROM tbl_admin WHERE username = ?",
                (username,),
            )
            row = self.cursor.fetchone()
            return AdminDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching admin {username}: {e}")
            return None
        finally:
            self.close_connection()

    def get_all_admins(self) -> list[AdminDTO]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT username, password_hash, created_time FROM tbl_admin ORDER BY created_time, username"
            )
            return [AdminDTO(*row) for row in self.cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error listing admins: {e}")
            return []
        finally:
            self.close_connection()

    def insert_admin(self, username: str, password_hash: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT INTO tbl_admin (username, password_hash) VALUES (?, ?)",
                (username, password_hash),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error inserting admin {username}: {e}")
            return False
        finally:
            self.close_connection()
