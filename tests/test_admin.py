import re
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import os

_tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_tmp.name) / "test.sqlite3")

from bll.admin_bll import AdminBLL
from bll.user_bll import UserBLL
from dto.user_dto import UserDTO
from web.app import app


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def _csrf(client, path):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


class AdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AdminBLL().create_admin("admin", "s3cret-pass")
        UserBLL().save_user(UserDTO("42", "tester"))

    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="admin-test-secret")
        self.client = app.test_client()

    def _login(self):
        token = _csrf(self.client, "/admin/login")
        return self.client.post(
            "/admin/login",
            data={"csrf_token": token, "username": "admin", "password": "s3cret-pass"},
        )

    def test_pages_require_admin(self):
        for path in ("/admin", "/admin/users", "/admin/plans", "/admin/promotions"):
            self.assertEqual(self.client.get(path).status_code, 302)

    def test_wrong_password_rejected(self):
        token = _csrf(self.client, "/admin/login")
        response = self.client.post(
            "/admin/login",
            data={"csrf_token": token, "username": "admin", "password": "nope"},
        )
        self.assertEqual(response.status_code, 401)

    def test_lists_and_details_render(self):
        self.assertEqual(self._login().status_code, 302)
        for path in (
            "/admin", "/admin/users", "/admin/users/42",
            "/admin/plans", "/admin/plans/pro", "/admin/promotions",
        ):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_lock_blocks_user_and_promotion_flow(self):
        self._login()
        token = _csrf(self.client, "/admin/users")
        self.client.post("/admin/users/42/toggle", data={"csrf_token": token})
        self.assertFalse(UserBLL().get_user("42").is_active())
        self.client.post("/admin/users/42/toggle", data={"csrf_token": token})
        self.assertTrue(UserBLL().get_user("42").is_active())

        token = _csrf(self.client, "/admin/promotions")
        self.client.post("/admin/promotions/new", data={
            "csrf_token": token, "code": "sale10", "name": "Sale", "discount_percent": "10",
        })
        self.assertEqual(self.client.get("/admin/promotions/SALE10").status_code, 200)
        self.client.post("/admin/promotions/SALE10/toggle", data={"csrf_token": token})
        self.assertIn("Đã ẩn", self.client.get("/admin/promotions/SALE10").get_data(as_text=True))

    def test_locked_user_session_is_rejected(self):
        UserBLL().set_active("42", False)
        try:
            with self.client.session_transaction() as sess:
                sess["user"] = {"discord_id": "42", "username": "tester"}
                sess["auth_session_id"] = "x"
            from unittest.mock import patch
            with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
                response = self.client.get("/dashboard")
            self.assertEqual(response.status_code, 302)
            with self.client.session_transaction() as sess:
                self.assertNotIn("user", sess)
        finally:
            UserBLL().set_active("42", True)


if __name__ == "__main__":
    unittest.main()
