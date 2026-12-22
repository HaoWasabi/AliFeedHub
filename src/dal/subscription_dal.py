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
                    previous_plan_code TEXT,
                    FOREIGN KEY (discord_id) REFERENCES tbl_user(discord_id)
                )
            """)
            self.cursor.execute("PRAGMA table_info(tbl_subscription)")
            if "previous_plan_code" not in {column[1] for column in self.cursor.fetchall()}:
                # Plan the user keeps while a request for another plan is pending.
                self.cursor.execute(
                    "ALTER TABLE tbl_subscription ADD COLUMN previous_plan_code TEXT"
                )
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

    def request_plan(self, discord_id: str, plan_code: str) -> bool:
        """Store a pending request for `plan_code`; the current active plan is kept
        in previous_plan_code so it still applies until an admin decides."""
        self.open_connection()
        try:
            self.cursor.execute("""
                UPDATE tbl_subscription
                SET previous_plan_code = CASE WHEN status = 'active'
                                              THEN plan_code ELSE previous_plan_code END,
                    plan_code = ?, status = 'pending'
                WHERE discord_id = ? AND NOT (plan_code = ? AND status = 'active')
            """, (plan_code, discord_id, plan_code))
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error saving plan request for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def request_pro_plan(self, discord_id: str) -> bool:
        return self.request_plan(discord_id, "pro")

    def resolve_request(self, discord_id: str, approve: bool) -> bool:
        """Approve (activate the requested plan) or reject (restore the previous plan)."""
        self.open_connection()
        try:
            if approve:
                sql = ("UPDATE tbl_subscription SET status = 'active', previous_plan_code = NULL "
                       "WHERE discord_id = ? AND status = 'pending'")
            else:
                sql = ("UPDATE tbl_subscription "
                       "SET plan_code = COALESCE(previous_plan_code, 'free'), "
                       "status = 'active', previous_plan_code = NULL "
                       "WHERE discord_id = ? AND status = 'pending'")
            self.cursor.execute(sql, (discord_id,))
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error resolving plan request for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()

    def get_subscription(self, discord_id: str) -> Optional[SubscriptionDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT discord_id, plan_code, status, created_time, previous_plan_code
                FROM tbl_subscription WHERE discord_id = ?
            """, (discord_id,))
            row = self.cursor.fetchone()
            return SubscriptionDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching subscription for {discord_id}: {e}")
            return None
        finally:
            self.close_connection()

    def get_all_subscriptions(self) -> dict:
        """Return {discord_id: SubscriptionDTO} for every user that has a subscription row."""
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT discord_id, plan_code, status, created_time, previous_plan_code
                FROM tbl_subscription
            """)
            return {row[0]: SubscriptionDTO(*row) for row in self.cursor.fetchall()}
        except sqlite3.Error as e:
            logger.error(f"Error fetching subscriptions: {e}")
            return {}
        finally:
            self.close_connection()

    def set_status(self, discord_id: str, plan_code: str, status: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_subscription SET plan_code = ?, status = ?, previous_plan_code = NULL "
                "WHERE discord_id = ?",
                (plan_code, status, discord_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating subscription for {discord_id}: {e}")
            return False
        finally:
            self.close_connection()
