import sqlite3

from .base_dal import BaseDAL, logger


class StatsDAL(BaseDAL):
    """Read-only aggregate queries for the admin dashboard."""

    def _scalar(self, sql: str, params: tuple = ()) -> int:
        try:
            self.cursor.execute(sql, params)
            row = self.cursor.fetchone()
            return int(row[0] or 0) if row else 0
        except sqlite3.Error as e:
            # A table may not exist yet on a fresh database.
            logger.error(f"Stats query failed: {e}")
            return 0

    def _rows(self, sql: str, params: tuple = ()) -> list:
        try:
            self.cursor.execute(sql, params)
            return self.cursor.fetchall()
        except sqlite3.Error as e:
            logger.error(f"Stats query failed: {e}")
            return []

    def get_totals(self) -> dict:
        self.open_connection()
        try:
            return {
                "users": self._scalar("SELECT COUNT(*) FROM tbl_user"),
                "users_locked": self._scalar("SELECT COUNT(*) FROM tbl_user WHERE is_active = 0"),
                "paid_servers": self._scalar(
                    "SELECT COUNT(*) FROM tbl_server_subscription "
                    "WHERE status IN ('active', 'past_due')"
                ),
                "servers": self._scalar("SELECT COUNT(*) FROM tbl_server WHERE is_active = 1"),
                "feeds": self._scalar("SELECT COUNT(*) FROM tbl_feed WHERE is_active = 1"),
                "entries": self._scalar("SELECT COUNT(*) FROM tbl_entry"),
                "plans_visible": self._scalar("SELECT COUNT(*) FROM tbl_plan WHERE is_active = 1"),
                "plans": self._scalar("SELECT COUNT(*) FROM tbl_plan"),
                "promotions_visible": self._scalar(
                    "SELECT COUNT(*) FROM tbl_promotion WHERE is_active = 1"
                ),
                "promotions": self._scalar("SELECT COUNT(*) FROM tbl_promotion"),
            }
        finally:
            self.close_connection()

    def count_per_day(self, table: str, column: str, since: str) -> dict:
        """Return {YYYY-MM-DD: count} for rows whose `column` date >= since."""
        allowed = {
            ("tbl_login_history", "login_time"),
            ("tbl_user", "created_time"),
            ("tbl_entry", "created_time"),
        }
        if (table, column) not in allowed:
            raise ValueError("Unsupported stats source")
        self.open_connection()
        try:
            rows = self._rows(
                f"SELECT substr({column}, 1, 10) AS day, COUNT(*) FROM {table} "
                f"WHERE substr({column}, 1, 10) >= ? GROUP BY day",
                (since,),
            )
            return {day: count for day, count in rows if day}
        finally:
            self.close_connection()

    def subscriptions_by_plan(self) -> list:
        self.open_connection()
        try:
            return self._rows(
                "SELECT s.plan_code, COALESCE(p.name, s.plan_code), s.status, COUNT(*) "
                "FROM tbl_server_subscription s LEFT JOIN tbl_plan p ON p.plan_code = s.plan_code "
                "GROUP BY s.plan_code, s.status ORDER BY COUNT(*) DESC"
            )
        finally:
            self.close_connection()

    def promotion_dates(self) -> list:
        self.open_connection()
        try:
            return self._rows("SELECT start_date, end_date FROM tbl_promotion WHERE is_active = 1")
        finally:
            self.close_connection()
