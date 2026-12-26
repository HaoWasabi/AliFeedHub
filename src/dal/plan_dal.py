import sqlite3
from typing import Optional

from dto.plan_dto import PlanDTO
from .base_dal import BaseDAL, logger

_COLUMNS = (
    "plan_code, name, description, price, duration_days, is_active, created_time, "
    "max_servers, max_feeds, update_interval_seconds, currency, billing_interval, paypal_plan_id, "
    "billing_interval_count"
)


class PlanDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_plan(
                    plan_code TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    price REAL NOT NULL DEFAULT 0,
                    duration_days INTEGER NOT NULL DEFAULT 30,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    max_servers INTEGER NOT NULL DEFAULT 0,
                    max_feeds INTEGER NOT NULL DEFAULT 0,
                    update_interval_seconds INTEGER NOT NULL DEFAULT 0
                )
            """)
            self.cursor.execute("PRAGMA table_info(tbl_plan)")
            columns = {column[1] for column in self.cursor.fetchall()}
            limits_missing = "max_servers" not in columns
            for name, definition in (("currency", "TEXT NOT NULL DEFAULT 'USD'"),
                                     ("billing_interval", "TEXT NOT NULL DEFAULT ''"),
                                     ("paypal_plan_id", "TEXT NOT NULL DEFAULT ''"),
                                     ("billing_interval_count", "INTEGER NOT NULL DEFAULT 1")):
                if name not in columns:
                    self.cursor.execute(f"ALTER TABLE tbl_plan ADD COLUMN {name} {definition}")
            for name in ("max_servers", "max_feeds", "update_interval_seconds"):
                if name not in columns:
                    self.cursor.execute(
                        f"ALTER TABLE tbl_plan ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0"
                    )
            self.cursor.execute("""
                INSERT OR IGNORE INTO tbl_plan
                    (plan_code, name, description, price, duration_days,
                     max_servers, max_feeds, update_interval_seconds)
                VALUES ('free', 'Free', 'Tính năng cơ bản để kết nối bot với server.', 0, 0, 3, 5, 86400),
                       ('pro', 'Pro', 'Nhiều feed hơn trên mỗi server và cập nhật tin nhanh hơn.', 0, 30, 20, 100, 60)
            """)
            if limits_missing:
                # Existing database: give the seeded plans their limits once.
                self.cursor.execute(
                    "UPDATE tbl_plan SET max_servers = 3, max_feeds = 5, "
                    "update_interval_seconds = 86400 WHERE plan_code = 'free'"
                )
                self.cursor.execute(
                    "UPDATE tbl_plan SET max_servers = 20, max_feeds = 100, "
                    "update_interval_seconds = 60 WHERE plan_code = 'pro'"
                )
            self._apply_catalog_v2()
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_plan': {e}")
            raise
        finally:
            self.close_connection()

    def _apply_catalog_v2(self):
        """One-time catalog decision (owner-approved):

        - free:  3 active feeds, checked every 24 hours, no charge.
        - pro:   5 active feeds, every 6 hours, 1 USD every 3 months.
        - plush: 10 active feeds, every 15 minutes, 5 USD every 3 months.

        Recorded in tbl_schema_migration, so it never runs twice and later admin
        edits are kept. PayPal plan ids are left empty: a plan opens for purchase
        only after an admin enters its Sandbox-verified (later live) plan id.
        """
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS tbl_schema_migration(
                name TEXT PRIMARY KEY,
                applied_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.cursor.execute(
            "INSERT OR IGNORE INTO tbl_schema_migration (name) VALUES ('plan_catalog_v2')"
        )
        if self.cursor.rowcount == 0:
            return
        catalog = (
            ("free", "Free", "Gói mặc định của mỗi server.", 0, 3, 86400, "", 1),
            ("pro", "Pro", "Nhiều feed hơn và cập nhật tin mỗi 6 giờ.", 1.0, 5, 21600, "MONTH", 3),
            ("plush", "Plush", "Nhiều feed nhất và cập nhật tin mỗi 15 phút.", 5.0, 10, 900, "MONTH", 3),
        )
        for code, name, description, price, feeds, interval, unit, count in catalog:
            self.cursor.execute(
                "INSERT OR IGNORE INTO tbl_plan (plan_code, name, description, duration_days) "
                "VALUES (?, ?, ?, 0)", (code, name, description),
            )
            self.cursor.execute(
                "UPDATE tbl_plan SET price = ?, max_feeds = ?, update_interval_seconds = ?, "
                "currency = 'USD', billing_interval = ?, billing_interval_count = ?, "
                "duration_days = 0 WHERE plan_code = ?",
                (price, feeds, interval, unit, count, code),
            )

    def get_all_plans(self) -> list[PlanDTO]:
        self.open_connection()
        try:
            self.cursor.execute(f"SELECT {_COLUMNS} FROM tbl_plan ORDER BY created_time, plan_code")
            return [PlanDTO(*row) for row in self.cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error listing plans: {e}")
            return []
        finally:
            self.close_connection()

    def get_plan(self, plan_code: str) -> Optional[PlanDTO]:
        self.open_connection()
        try:
            self.cursor.execute(f"SELECT {_COLUMNS} FROM tbl_plan WHERE plan_code = ?", (plan_code,))
            row = self.cursor.fetchone()
            return PlanDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching plan {plan_code}: {e}")
            return None
        finally:
            self.close_connection()

    def insert_plan(self, plan: PlanDTO) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT INTO tbl_plan (plan_code, name, description, price, duration_days, "
                "max_servers, max_feeds, update_interval_seconds, currency, billing_interval, "
                "paypal_plan_id, billing_interval_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (plan.plan_code, plan.name, plan.description, plan.price, plan.duration_days,
                 plan.max_servers, plan.max_feeds, plan.update_interval_seconds,
                 plan.currency, plan.billing_interval, plan.paypal_plan_id,
                 plan.billing_interval_count),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error inserting plan {plan.plan_code}: {e}")
            return False
        finally:
            self.close_connection()

    def update_plan(self, plan: PlanDTO) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_plan SET name = ?, description = ?, price = ?, max_feeds = ?, "
                "update_interval_seconds = ?, currency = ?, billing_interval = ?, "
                "paypal_plan_id = ?, billing_interval_count = ? WHERE plan_code = ?",
                (plan.name, plan.description, plan.price, plan.max_feeds,
                 plan.update_interval_seconds, plan.currency, plan.billing_interval,
                 plan.paypal_plan_id, plan.billing_interval_count, plan.plan_code),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating plan {plan.plan_code}: {e}")
            return False
        finally:
            self.close_connection()

    def set_active(self, plan_code: str, is_active: bool) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_plan SET is_active = ? WHERE plan_code = ?",
                (1 if is_active else 0, plan_code),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error toggling plan {plan_code}: {e}")
            return False
        finally:
            self.close_connection()

    def count_subscribers(self, plan_code: str) -> int:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT COUNT(*) FROM tbl_server_subscription WHERE plan_code = ? "
                "AND status IN ('active', 'past_due')",
                (plan_code,),
            )
            return self.cursor.fetchone()[0]
        except sqlite3.Error as e:
            logger.error(f"Error counting subscribers of {plan_code}: {e}")
            return 0
        finally:
            self.close_connection()
