import sqlite3
from typing import Optional

from .base_dal import BaseDAL, logger


class OAuthSessionDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_oauth_session(
                    auth_id TEXT PRIMARY KEY,
                    discord_id TEXT NOT NULL,
                    encrypted_tokens BLOB NOT NULL,
                    updated_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (discord_id) REFERENCES tbl_user(discord_id)
                )
            """)
            self.connection.commit()
        except sqlite3.Error as error:
            logger.error("Error creating table 'tbl_oauth_session': %s", error)
            raise
        finally:
            self.close_connection()

    def save_session(
        self, auth_id: str, discord_id: str, encrypted_tokens: bytes
    ) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                INSERT INTO tbl_oauth_session (auth_id, discord_id, encrypted_tokens)
                VALUES (?, ?, ?)
                ON CONFLICT(auth_id) DO UPDATE SET
                    discord_id = excluded.discord_id,
                    encrypted_tokens = excluded.encrypted_tokens,
                    updated_time = CURRENT_TIMESTAMP
            """, (auth_id, discord_id, encrypted_tokens))
            self.connection.commit()
            return True
        except sqlite3.Error as error:
            logger.error("Error saving OAuth session %s: %s", auth_id, error)
            return False
        finally:
            self.close_connection()

    def get_session(self, auth_id: str) -> Optional[bytes]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT encrypted_tokens FROM tbl_oauth_session WHERE auth_id = ?",
                (auth_id,),
            )
            row = self.cursor.fetchone()
            return bytes(row[0]) if row else None
        except sqlite3.Error as error:
            logger.error("Error fetching OAuth session %s: %s", auth_id, error)
            raise
        finally:
            self.close_connection()

    def delete_session(self, auth_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "DELETE FROM tbl_oauth_session WHERE auth_id = ?",
                (auth_id,),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as error:
            logger.error("Error deleting OAuth session %s: %s", auth_id, error)
            return False
        finally:
            self.close_connection()
