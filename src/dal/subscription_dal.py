import sqlite3
from typing import Optional

from dto.subscription_dto import SubscriptionDTO
from .base_dal import BaseDAL, logger


class SubscriptionDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_subscription(
                    discord_id TEXT PRIMARY KEY,
                    plan_code TEXT NOT NULL DEFAULT 'free',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (discord_id) REFERENCES tbl_user(discord_id)
                )
            """)
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_subscription': {e}")
            raise
        finally:
            self.close_connection()

    def ensure_free_plan(self, discord_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                INSERT OR IGNORE INTO tbl_subscription (discord_id, plan_code, status)
                VALUES (?, 'free', 'active')
            """, (discord_id,))
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error initializing subscription for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def request_pro_plan(self, discord_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                UPDATE tbl_subscription
                SET plan_code = 'pro', status = 'pending'
                WHERE discord_id = ? AND NOT (plan_code = 'pro' AND status = 'active')
            """, (discord_id,))
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error saving plan request for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def get_subscription(self, discord_id: str) -> Optional[SubscriptionDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT discord_id, plan_code, status, created_time
                FROM tbl_subscription WHERE discord_id = ?
            """, (discord_id,))
            row = self.cursor.fetchone()
            return SubscriptionDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching subscription for {discord_id}: {e}")
            return None
        finally:
            self.close_connection()

    def set_status(self, discord_id: str, plan_code: str, status: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_subscription SET plan_code = ?, status = ? WHERE discord_id = ?",
                (plan_code, status, discord_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating subscription for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()
