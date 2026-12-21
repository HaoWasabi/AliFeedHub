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


def _login(client, username, password):
    token = _csrf(client, "/admin/login")
    return client.post(
        "/admin/login",
        data={"csrf_token": token, "username": username, "password": password},
    )


class AdminAccountTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="admin-test-secret")
        AdminBLL().create_admin("boss", "boss-pass-1")  # reset each test
        self.client = app.test_client()
        self.assertEqual(_login(self.client, "boss", "boss-pass-1").status_code, 302)

    def _post(self, **data):
        data["csrf_token"] = _csrf(self.client, "/admin/account")
        return self.client.post("/admin/account", data=data, follow_redirects=True)

    def _change(self, current, new, confirm=None):
        return self._post(action="change_password", current_password=current,
                          new_password=new, confirm_password=new if confirm is None else confirm)

    # ----------------------------------------------------------- access control
    def test_get_requires_login(self):
        response = app.test_client().get("/admin/account")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login", response.headers["Location"])

    def test_post_requires_login(self):
        anon = app.test_client()
        response = anon.post("/admin/account", data={
            "action": "create_admin", "username": "intruder", "password": "intruder-pass"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AdminBLL().exists("intruder"))

    def test_post_without_csrf_rejected(self):
        response = self.client.post("/admin/account", data={
            "action": "create_admin", "username": "nocsrf", "password": "nocsrf-pass"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AdminBLL().exists("nocsrf"))

    def test_post_with_wrong_csrf_rejected(self):
        self.client.get("/admin/account")
        response = self.client.post("/admin/account", data={
            "csrf_token": "forged", "action": "change_password",
            "current_password": "boss-pass-1", "new_password": "forged-pass",
            "confirm_password": "forged-pass"})
        self.assertEqual(response.status_code, 400)
        self.assertIsNotNone(AdminBLL().authenticate("boss", "boss-pass-1"))

    def test_unknown_action_rejected(self):
        data = {"csrf_token": _csrf(self.client, "/admin/account"), "action": "drop_all"}
        self.assertEqual(self.client.post("/admin/account", data=data).status_code, 400)

    def test_page_renders_and_linked_from_home(self):
        page = self.client.get("/admin/account")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('value="change_password"', html)
        self.assertIn('value="create_admin"', html)
        self.assertIn("boss", html)
        # Password change now lives in the admin name menu (separate page).
        self.assertIn('href="/admin/password"', self.client.get("/admin").get_data(as_text=True))

    # ---------------------------------------------------------- change password
    def test_change_password_success_and_web_login(self):
        html = self._change("boss-pass-1", "newpass-12").get_data(as_text=True)
        self.assertIn("Đã đổi mật khẩu.", html)
        self.assertIsNone(AdminBLL().authenticate("boss", "boss-pass-1"))
        fresh = app.test_client()
        self.assertEqual(_login(fresh, "boss", "boss-pass-1").status_code, 401)
        self.assertEqual(_login(app.test_client(), "boss", "newpass-12").status_code, 302)
        # Current session stays logged in after the change.
        self.assertEqual(self.client.get("/admin/account").status_code, 200)

    def test_change_password_wrong_current(self):
        html = self._change("wrong-pass", "newpass-12").get_data(as_text=True)
        self.assertIn("Mật khẩu hiện tại không đúng.", html)
        self.assertIsNotNone(AdminBLL().authenticate("boss", "boss-pass-1"))

    def test_change_password_confirm_mismatch(self):
        html = self._change("boss-pass-1", "newpass-12", "newpass-13").get_data(as_text=True)
        self.assertIn("Mật khẩu xác nhận không khớp.", html)
        self.assertIsNotNone(AdminBLL().authenticate("boss", "boss-pass-1"))

    def test_change_password_too_short(self):
        html = self._change("boss-pass-1", "1234567").get_data(as_text=True)
        self.assertIn("ít nhất 8 ký tự", html)
        self.assertIsNotNone(AdminBLL().authenticate("boss", "boss-pass-1"))
        # Exactly 8 characters is accepted.
        self._change("boss-pass-1", "12345678")
        self.assertIsNotNone(AdminBLL().authenticate("boss", "12345678"))

    def test_change_password_only_affects_self(self):
        AdminBLL().create_admin("other", "other-pass-1")
        self._change("boss-pass-1", "newpass-12")
        self.assertIsNotNone(AdminBLL().authenticate("other", "other-pass-1"))

    def test_password_stored_hashed(self):
        self._change("boss-pass-1", "plain-check-1")
        from dal.admin_dal import AdminDAL
        stored = AdminDAL().get_admin("boss").password_hash
        self.assertNotIn("plain-check-1", stored)

    # -------------------------------------------------------------- create admin
    def test_create_admin_success_and_can_login(self):
        html = self._post(action="create_admin", username="second",
                          password="second-pass").get_data(as_text=True)
        self.assertIn("Đã tạo tài khoản admin mới.", html)
        new_client = app.test_client()
        self.assertEqual(_login(new_client, "second", "second-pass").status_code, 302)
        self.assertEqual(new_client.get("/admin/users").status_code, 200)

    def test_create_admin_does_not_overwrite(self):
        self._post(action="create_admin", username="third", password="third-pass")
        html = self._post(action="create_admin", username="third",
                          password="hijack-pass").get_data(as_text=True)
        self.assertIn("đã tồn tại", html)
        self.assertIsNone(AdminBLL().authenticate("third", "hijack-pass"))
        self.assertIsNotNone(AdminBLL().authenticate("third", "third-pass"))
        # Existing logged-in admin cannot be overwritten either.
        self._post(action="create_admin", username="boss", password="hijack-pass")
        self.assertIsNotNone(AdminBLL().authenticate("boss", "boss-pass-1"))

    def test_create_admin_invalid_username(self):
        for bad in ("", "has space", "x" * 65, "quote'1", "<script>", "tên"):
            html = self._post(action="create_admin", username=bad,
                              password="valid-pass").get_data(as_text=True)
            self.assertIn("Tên đăng nhập chỉ gồm", html, bad)
            self.assertFalse(AdminBLL().exists(bad), bad)

    def test_create_admin_valid_username_chars(self):
        name = "a.b_c-9"
        self._post(action="create_admin", username=name, password="valid-pass")
        self.assertTrue(AdminBLL().exists(name))
        self._post(action="create_admin", username="y" * 64, password="valid-pass")
        self.assertTrue(AdminBLL().exists("y" * 64))

    def test_create_admin_username_trimmed(self):
        self._post(action="create_admin", username="  spaced  ", password="valid-pass")
        self.assertTrue(AdminBLL().exists("spaced"))

    def test_create_admin_short_password(self):
        html = self._post(action="create_admin", username="shorty",
                          password="1234567").get_data(as_text=True)
        self.assertIn("ít nhất 8 ký tự", html)
        self.assertFalse(AdminBLL().exists("shorty"))


if __name__ == "__main__":
    unittest.main()
