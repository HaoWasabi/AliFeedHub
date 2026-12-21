import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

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


class AdminExtraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AdminBLL().create_admin("root", "old-password")
        UserBLL().save_user(UserDTO("1", "alice"))
        UserBLL().save_user(UserDTO("2", "bob"))

    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="admin-extra-secret")
        self.client = app.test_client()
        html = self.client.get("/admin/login").get_data(as_text=True)
        self.token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        self.client.post("/admin/login", data={
            "csrf_token": self.token, "username": "root", "password": AdminBLL_pw()})
        html = self.client.get("/admin").get_data(as_text=True)
        self.token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def test_search_filters(self):
        html = self.client.get("/admin/users?q=ALI").get_data(as_text=True)
        self.assertIn("alice", html)
        self.assertNotIn("bob", html)
        self.assertIn("pro", self.client.get("/admin/plans?q=pro").get_data(as_text=True))
        self.assertNotIn(">Free<", self.client.get("/admin/plans?q=pro").get_data(as_text=True))

    def test_create_admin_and_list(self):
        self.client.post("/admin/admins/new", data={
            "csrf_token": self.token, "username": "second",
            "password": "longenough1", "confirm": "longenough1"})
        self.assertIn("second", self.client.get("/admin/admins?q=sec").get_data(as_text=True))
        self.assertIsNotNone(AdminBLL().authenticate("second", "longenough1"))

    def test_change_password(self):
        bad = self.client.post("/admin/password", data={
            "csrf_token": self.token, "current_password": "wrong",
            "new_password": "newpassword1", "confirm": "newpassword1"})
        self.assertEqual(bad.status_code, 200)
        self.assertIsNone(AdminBLL().authenticate("root", "newpassword1"))
        self.client.post("/admin/password", data={
            "csrf_token": self.token, "current_password": AdminBLL_pw(),
            "new_password": "newpassword1", "confirm": "newpassword1"})
        self.assertIsNotNone(AdminBLL().authenticate("root", "newpassword1"))
        AdminBLL().create_admin("root", "old-password")


def AdminBLL_pw():
    return "old-password"


if __name__ == "__main__":
    unittest.main()
