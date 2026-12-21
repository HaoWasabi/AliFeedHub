import sqlite3
from typing import Optional

from dto.plan_dto import PlanDTO
from .base_dal import BaseDAL, logger

_COLUMNS = "plan_code, name, description, price, duration_days, is_active, created_time"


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
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            self.cursor.execute("""
                INSERT OR IGNORE INTO tbl_plan (plan_code, name, description, price, duration_days)
                VALUES ('free', 'Free', 'Tính năng cơ bản để kết nối bot với server.', 0, 0),
                       ('pro', 'Pro', 'Nhiều server và nguồn hơn, quản lý feed nâng cao.', 0, 30)
            """)
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_plan': {e}")
            raise
        finally:
            self.close_connection()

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
                "INSERT INTO tbl_plan (plan_code, name, description, price, duration_days) "
                "VALUES (?, ?, ?, ?, ?)",
                (plan.plan_code, plan.name, plan.description, plan.price, plan.duration_days),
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
                "UPDATE tbl_plan SET name = ?, description = ?, price = ?, duration_days = ? "
                "WHERE plan_code = ?",
                (plan.name, plan.description, plan.price, plan.duration_days, plan.plan_code),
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
                "SELECT COUNT(*) FROM tbl_subscription WHERE plan_code = ? AND status = 'active'",
                (plan_code,),
            )
            return self.cursor.fetchone()[0]
        except sqlite3.Error as e:
            logger.error(f"Error counting subscribers of {plan_code}: {e}")
            return 0
        finally:
            self.close_connection()
