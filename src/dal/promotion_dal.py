import sqlite3
from typing import Optional

from dto.promotion_dto import PromotionDTO
from .base_dal import BaseDAL, logger

_COLUMNS = (
    "code, name, description, discount_percent, start_date, end_date, is_active, created_time"
)


class PromotionDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tbl_promotion(
                    code TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    discount_percent INTEGER NOT NULL DEFAULT 0,
                    start_date TEXT DEFAULT '',
                    end_date TEXT DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_promotion': {e}")
            raise
        finally:
            self.close_connection()

    def get_all_promotions(self) -> list[PromotionDTO]:
        self.open_connection()
        try:
            self.cursor.execute(f"SELECT {_COLUMNS} FROM tbl_promotion ORDER BY created_time DESC, code")
            return [PromotionDTO(*row) for row in self.cursor.fetchall()]
        except sqlite3.Error as e:
            logger.error(f"Error listing promotions: {e}")
            return []
        finally:
            self.close_connection()

    def get_promotion(self, code: str) -> Optional[PromotionDTO]:
        self.open_connection()
        try:
            self.cursor.execute(f"SELECT {_COLUMNS} FROM tbl_promotion WHERE code = ?", (code,))
            row = self.cursor.fetchone()
            return PromotionDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching promotion {code}: {e}")
            return None
        finally:
            self.close_connection()

    def insert_promotion(self, promo: PromotionDTO) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT INTO tbl_promotion "
                "(code, name, description, discount_percent, start_date, end_date) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (promo.code, promo.name, promo.description, promo.discount_percent,
                 promo.start_date, promo.end_date),
            )
            self.connection.commit()
            return True
        except sqlite3.Error as e:
            logger.error(f"Error inserting promotion {promo.code}: {e}")
            return False
        finally:
            self.close_connection()

    def update_promotion(self, promo: PromotionDTO) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_promotion SET name = ?, description = ?, discount_percent = ?, "
                "start_date = ?, end_date = ? WHERE code = ?",
                (promo.name, promo.description, promo.discount_percent,
                 promo.start_date, promo.end_date, promo.code),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error updating promotion {promo.code}: {e}")
            return False
        finally:
            self.close_connection()

    def set_active(self, code: str, is_active: bool) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_promotion SET is_active = ? WHERE code = ?",
                (1 if is_active else 0, code),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error toggling promotion {code}: {e}")
            return False
        finally:
            self.close_connection()
