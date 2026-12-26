import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

_tmp = tempfile.TemporaryDirectory()
DB = str(Path(_tmp.name) / "test.sqlite3")
os.environ["DATABASE_PATH"] = DB

from bll.promotion_bll import PromotionBLL
from bll.stats_bll import StatsBLL, _daily_series
from bll.user_bll import UserBLL
from dto.promotion_dto import PromotionDTO
from dto.user_dto import UserDTO
from web.app import app

TODAY = date(2026, 5, 15)


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    global DB
    DB = isolate_database()


class AdminStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for uid in ("1", "2", "3"):
            UserBLL().save_user(UserDTO(uid, f"u{uid}"))
        UserBLL().set_active("3", False)
        StatsBLL()  # creates every table, including tbl_server_subscription
        conn = sqlite3.connect(DB)
        conn.executemany(
            "INSERT INTO tbl_server_subscription (server_id, plan_code, status) VALUES (?, ?, ?)",
            [("s1", "pro", "active"), ("s2", "pro", "pending")],
        )
        conn.commit()
        conn.close()
        conn = sqlite3.connect(DB)
        conn.executemany(
            "INSERT INTO tbl_login_history (discord_id, login_time) VALUES (?, ?)",
            [("1", "2026-05-15 08:00:00"), ("1", "2026-05-15 09:00:00"),
             ("2", "2026-05-10 10:00:00"), ("2", "2026-04-01 10:00:00")],
        )
        conn.commit()
        conn.close()
        PromotionBLL().insert_promotion(PromotionDTO("RUN", "r", start_date="2026-05-01", end_date="2026-06-01"))
        PromotionBLL().insert_promotion(PromotionDTO("OLD", "o", end_date="2026-01-01"))
        PromotionBLL().insert_promotion(PromotionDTO("SOON", "s", start_date="2026-07-01"))
        PromotionBLL().insert_promotion(PromotionDTO("HID", "h", end_date="2026-01-01"))
        PromotionBLL().set_active("HID", False)

    def test_daily_series_fills_missing_days(self):
        series = _daily_series({"2026-05-15": 4, "2026-05-13": 2}, 3, TODAY)
        self.assertEqual([p["date"] for p in series], ["2026-05-13", "2026-05-14", "2026-05-15"])
        self.assertEqual([p["value"] for p in series], [2, 0, 4])
        self.assertEqual([p["percent"] for p in series], [50, 0, 100])

    def test_dashboard_numbers(self):
        stats = StatsBLL().get_dashboard(days=14, today=TODAY)
        totals = stats["totals"]
        self.assertEqual((totals["users"], totals["users_locked"], totals["paid_servers"]), (3, 1, 1))
        self.assertEqual(stats["logins_total"], 3)  # login on 2026-04-01 is outside the window
        self.assertEqual(stats["logins"][-1]["value"], 2)
        self.assertEqual(len(stats["logins"]), 14)
        plans = {s["label"]: s["value"] for s in stats["plans"]["slices"]}
        self.assertEqual(plans, {"Pro": 1, "Pro (chờ duyệt)": 1})
        self.assertEqual(stats["plans"]["total"], 2)
        periods = {row["label"]: row["value"] for row in stats["promotions"]}
        self.assertEqual(periods, {"Đang diễn ra": 1, "Sắp diễn ra": 1, "Hết hạn": 1})

    def test_admin_home_renders_charts(self):
        app.config.update(TESTING=True, SECRET_KEY="stats-secret")
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["admin"] = "root"
        html = client.get("/admin").get_data(as_text=True)
        self.assertIn("THỐNG KÊ", html)
        self.assertIn('class="bar-chart"', html)
        self.assertIn("conic-gradient(", html)
        # Promotion chart is hidden while PROMOTIONS_UI_ENABLED is off.
        self.assertNotIn('class="hbar-list"', html)
        with patch.dict(os.environ, {"PROMOTIONS_UI_ENABLED": "1"}):
            html = client.get("/admin").get_data(as_text=True)
        self.assertIn('class="hbar-list"', html)

    def test_stats_require_admin(self):
        client = app.test_client()
        self.assertEqual(client.get("/admin").status_code, 302)


if __name__ == "__main__":
    unittest.main()
