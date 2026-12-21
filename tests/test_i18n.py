import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

_tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_tmp.name) / "test.sqlite3")

from bll.admin_bll import AdminBLL
from bll.promotion_bll import PromotionBLL
from bll.subscription_bll import SubscriptionBLL
from bll.user_bll import UserBLL
from dto.promotion_dto import PromotionDTO
from dto.user_dto import UserDTO
from web.app import app
from web.extract_messages import collect_keys, missing_keys

# Letters that only appear in Vietnamese text (not in English or Chinese).
VIETNAMESE = re.compile(
    "[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)
PLACEHOLDER = re.compile(r"\{(\w+)\}")


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def visible_text(html: str) -> str:
    """Strip script/style blocks and tags, keep text plus attribute values users see."""
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    # Language names in the switcher are intentionally shown in their own language.
    html = re.sub(r'<div class="lang-switch".*?</div>', " ", html, flags=re.S)
    # Admin-entered data (e.g. seeded plan descriptions) is shown as entered.
    html = re.sub(r"<textarea\b.*?</textarea>", " ", html, flags=re.S)
    html = re.sub(r'<p class="detail-description">.*?</p>', " ", html, flags=re.S)
    attrs = " ".join(re.findall(r'(?:placeholder|aria-label|title|data-confirm|data-invalid-message)="([^"]*)"', html))
    return re.sub(r"<[^>]+>", " ", html) + " " + attrs


class I18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AdminBLL().create_admin("root", "password-123")
        UserBLL().save_user(UserDTO("7", "tester"))
        SubscriptionBLL().ensure_free_plan("7")
        SubscriptionBLL().request_pro_plan("7")
        PromotionBLL().insert_promotion(PromotionDTO("SALE", "Sale", end_date="2020-01-01"))

    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="i18n-secret")
        self.client = app.test_client()

    def use(self, lang):
        self.client.get(f"/lang/{lang}?next=/")

    def admin(self):
        with self.client.session_transaction() as sess:
            sess["admin"] = "root"

    # ---- catalogs
    def test_catalogs_cover_every_key(self):
        self.assertEqual(missing_keys("en"), [])
        self.assertEqual(missing_keys("zh"), [])

    def test_translations_keep_placeholders(self):
        for lang in ("en", "zh"):
            catalog = json.loads(
                (PROJECT_ROOT / "src/web/translations" / f"{lang}.json").read_text(encoding="utf-8"))
            for key in collect_keys():
                self.assertEqual(
                    set(PLACEHOLDER.findall(key)), set(PLACEHOLDER.findall(catalog[key])),
                    f"{lang}: {key}")

    # ---- switch
    def test_switch_sets_cookie_and_redirects_back(self):
        response = self.client.get("/lang/en?next=/admin/login?x=1")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin/login?x=1"))
        self.assertIn("lang=en", response.headers["Set-Cookie"])

    def test_switch_rejects_unknown_language_and_open_redirect(self):
        self.assertEqual(self.client.get("/lang/fr").status_code, 404)
        for target in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)"):
            response = self.client.get("/lang/en", query_string={"next": target})
            self.assertEqual(urlparse_path(response.headers["Location"]), "/", target)

    def test_language_survives_login_session_clear(self):
        self.use("zh")
        with self.client.session_transaction() as sess:
            sess.clear()
        html = self.client.get("/admin/login").get_data(as_text=True)
        self.assertIn("管理员登录", html)
        self.assertIn('lang="zh-CN"', html)

    def test_default_is_vietnamese(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('<html lang="vi">', html)
        self.assertIn("Bắt đầu với Discord", html)

    # ---- pages render fully translated
    def assert_no_vietnamese(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        leftovers = sorted(set(VIETNAMESE.findall(visible_text(response.get_data(as_text=True)))))
        self.assertEqual(leftovers, [], f"{path} still contains Vietnamese text")

    def test_public_and_admin_pages_fully_translated(self):
        admin_pages = [
            "/admin", "/admin/users", "/admin/users/7", "/admin/plans", "/admin/plans/pro",
            "/admin/plans/new", "/admin/promotions", "/admin/promotions/SALE",
            "/admin/promotions/new", "/admin/admins", "/admin/admins/new", "/admin/password",
        ]
        for lang in ("en", "zh"):
            with self.subTest(lang=lang):
                self.client = app.test_client()
                self.use(lang)
                self.assert_no_vietnamese("/")
                self.assert_no_vietnamese("/admin/login")
                self.admin()
                for path in admin_pages:
                    self.assert_no_vietnamese(path)

    def test_user_pages_fully_translated(self):
        self.use("en")
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "7", "username": "tester"}
            sess["auth_session_id"] = "x"
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}), \
                patch("web.app._admin_guilds", return_value=[]):
            self.assert_no_vietnamese("/billing")
            self.assert_no_vietnamese("/dashboard")

    def test_flash_and_error_messages_translated(self):
        self.use("en")
        token_html = self.client.get("/admin/login").get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', token_html).group(1)
        html = self.client.post("/admin/login", data={
            "csrf_token": token, "username": "root", "password": "wrong"}).get_data(as_text=True)
        self.assertIn("Incorrect username or password.", html)
        self.admin()
        html = self.client.get("/admin/users/missing").get_data(as_text=True)
        self.assertIn("The requested page or data was not found.", html)
        self.assertIn("Back", html)


def urlparse_path(location: str) -> str:
    from urllib.parse import urlparse
    parsed = urlparse(location)
    return parsed.path if not parsed.netloc or parsed.netloc == "localhost" else location


if __name__ == "__main__":
    unittest.main()
