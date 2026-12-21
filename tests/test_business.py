import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

_tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_tmp.name) / "test.sqlite3")
os.environ["FLASK_SECRET_KEY"] = "business-test-secret"
os.environ["DISCORD_CLIENT_ID"] = "cid"
os.environ["DISCORD_CLIENT_SECRET"] = "secret"

from bll.admin_bll import AdminBLL
from bll.plan_bll import PlanBLL
from bll.promotion_bll import PromotionBLL
from bll.subscription_bll import SubscriptionBLL
from bll.user_bll import UserBLL
from dto.user_dto import UserDTO
from web.app import app

PASSWORD = "business-pass-1"


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def token_of(client, path="/admin"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


class BusinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AdminBLL().create_admin("boss", PASSWORD)

    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def admin_login(self):
        token = token_of(self.client, "/admin/login")
        self.client.post("/admin/login", data={
            "csrf_token": token, "username": "boss", "password": PASSWORD})
        return token_of(self.client)

    def new_user(self, discord_id):
        UserBLL().save_user(UserDTO(discord_id, f"user{discord_id}"))
        SubscriptionBLL().ensure_free_plan(discord_id)

    # ---- access control
    def test_admin_post_without_csrf_rejected(self):
        self.admin_login()
        self.new_user("100")
        response = self.client.post("/admin/users/100/toggle", data={})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(UserBLL().get_user("100").is_active())

    def test_anonymous_cannot_post_admin_actions(self):
        self.new_user("101")
        for path in ("/admin/users/101/toggle", "/admin/plans/new",
                     "/admin/promotions/new", "/admin/admins/new", "/admin/password"):
            response = self.client.post(path, data={"x": "1"})
            self.assertEqual(response.status_code, 302, path)
            self.assertIn("/admin/login", response.headers["Location"])
        self.assertTrue(UserBLL().get_user("101").is_active())

    def test_regular_user_session_is_not_admin(self):
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "1", "username": "x"}
        self.assertEqual(self.client.get("/admin/users").status_code, 302)

    def test_unknown_entities_404(self):
        self.admin_login()
        for path in ("/admin/users/nope", "/admin/plans/nope", "/admin/promotions/NOPE"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    # ---- user lock
    def test_locked_user_cannot_log_in_via_discord(self):
        self.new_user("200")
        UserBLL().set_active("200", False)
        with self.client.session_transaction() as sess:
            sess["oauth_state"] = "st"
        token_response = Mock(); token_response.json.return_value = {
            "access_token": "a", "refresh_token": "r", "expires_in": 100}
        profile_response = Mock(); profile_response.json.return_value = {
            "id": "200", "username": "user200", "avatar": None}
        with patch("web.app.requests.post", return_value=token_response), \
                patch("web.app.requests.get", return_value=profile_response):
            response = self.client.get("/auth/discord/callback?code=c&state=st")
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("/dashboard", response.headers["Location"])
        with self.client.session_transaction() as sess:
            self.assertNotIn("user", sess)

    def test_lock_does_not_reset_on_relogin_profile_update(self):
        self.new_user("201")
        UserBLL().set_active("201", False)
        UserBLL().save_user(UserDTO("201", "renamed"))
        self.assertFalse(UserBLL().get_user("201").is_active())

    # ---- subscription workflow
    def test_pro_request_approve_and_reject(self):
        self.new_user("300")
        self.new_user("301")
        for uid in ("300", "301"):
            SubscriptionBLL().request_pro_plan(uid)
        token = self.admin_login()
        self.client.post("/admin/users/300/subscription",
                         data={"csrf_token": token, "action": "approve"})
        self.client.post("/admin/users/301/subscription",
                         data={"csrf_token": token, "action": "reject"})
        approved = SubscriptionBLL().get_subscription("300")
        rejected = SubscriptionBLL().get_subscription("301")
        self.assertEqual((approved.get_plan_code(), approved.get_status()), ("pro", "active"))
        self.assertEqual((rejected.get_plan_code(), rejected.get_status()), ("free", "active"))

    def test_approve_without_pending_request_is_rejected(self):
        self.new_user("302")
        token = self.admin_login()
        response = self.client.post("/admin/users/302/subscription",
                                    data={"csrf_token": token, "action": "approve"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(SubscriptionBLL().get_subscription("302").get_plan_code(), "free")

    def test_hidden_pro_plan_blocks_upgrade_requests(self):
        self.new_user("303")
        PlanBLL().set_active("pro", False)
        try:
            with self.client.session_transaction() as sess:
                sess["user"] = {"discord_id": "303", "username": "u"}
                sess["auth_session_id"] = "x"
                sess["csrf_token"] = "t"
            with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
                self.client.post("/billing", data={"csrf_token": "t", "plan_code": "pro"})
            self.assertEqual(SubscriptionBLL().get_subscription("303").get_status(), "active")
            self.assertEqual(SubscriptionBLL().get_subscription("303").get_plan_code(), "free")
        finally:
            PlanBLL().set_active("pro", True)

    # ---- validation
    def test_plan_validation(self):
        token = self.admin_login()
        bad_forms = [
            {"plan_code": "x", "name": "Short code"},
            {"plan_code": "ok-code", "name": ""},
            {"plan_code": "ok-code", "name": "Neg", "price": "-1"},
            {"plan_code": "ok-code", "name": "NaN", "price": "abc"},
            {"plan_code": "ok-code", "name": "Inf", "price": "inf"},
            {"plan_code": "new", "name": "Reserved"},
            {"plan_code": "pro", "name": "Duplicate"},
        ]
        for form in bad_forms:
            self.client.post("/admin/plans/new", data={"csrf_token": token, **form})
        self.assertIsNone(PlanBLL().get_plan("x"))
        self.assertIsNone(PlanBLL().get_plan("ok-code"))
        self.assertIsNone(PlanBLL().get_plan("new"))
        self.assertNotEqual(PlanBLL().get_plan("pro").name, "Duplicate")

    def test_promotion_validation(self):
        token = self.admin_login()
        bad_forms = [
            {"code": "A", "name": "short"},
            {"code": "OVER", "name": "x", "discount_percent": "101"},
            {"code": "NEG", "name": "x", "discount_percent": "-5"},
            {"code": "DATES", "name": "x", "start_date": "2026-05-02", "end_date": "2026-05-01"},
            {"code": "BADDATE", "name": "x", "start_date": "02/05/2026"},
        ]
        for form in bad_forms:
            self.client.post("/admin/promotions/new", data={"csrf_token": token, **form})
        for code in ("A", "OVER", "NEG", "DATES", "BADDATE"):
            self.assertIsNone(PromotionBLL().get_promotion(code), code)

    def test_duplicate_admin_and_short_password_rejected(self):
        token = self.admin_login()
        self.client.post("/admin/admins/new", data={
            "csrf_token": token, "username": "boss", "password": "another-pass1", "confirm": "another-pass1"})
        self.assertIsNotNone(AdminBLL().authenticate("boss", PASSWORD))
        self.client.post("/admin/admins/new", data={
            "csrf_token": token, "username": "weak", "password": "short", "confirm": "short"})
        self.assertFalse(AdminBLL().exists("weak"))

    def test_search_does_not_break_on_special_characters(self):
        self.admin_login()
        for path in ("/admin/users", "/admin/plans", "/admin/promotions", "/admin/admins"):
            for q in ("%", "'; DROP TABLE tbl_user;--", "<script>"):
                response = self.client.get(path, query_string={"q": q})
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("<script>alert", response.get_data(as_text=True))
        self.assertIsNotNone(UserBLL().get_all_users())

    def test_error_page_back_link_for_admin(self):
        self.admin_login()
        html = self.client.get("/admin/users/nope").get_data(as_text=True)
        self.assertIn('href="/admin"', html.split("error-page")[1])

    def test_promotion_status_label(self):
        token = self.admin_login()
        self.client.post("/admin/promotions/new", data={
            "csrf_token": token, "code": "OLD", "name": "Old",
            "start_date": "2020-01-01", "end_date": "2020-02-01"})
        html = self.client.get("/admin/promotions").get_data(as_text=True)
        self.assertIn("Hết hạn", html)


if __name__ == "__main__":
    unittest.main()
