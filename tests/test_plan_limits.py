import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def add_feed(server_id: str, n: int):
    from bll.channel_bll import ChannelBLL
    from bll.feed_bll import FeedBLL
    from bll.server_bll import ServerBLL
    from dto.channel_dto import ChannelDTO
    from dto.feed_dto import FeedDTO
    from dto.server_dto import ServerDTO

    ServerBLL().insert_server(ServerDTO(server_id, f"S{server_id}"))
    channel_id = f"{server_id}-ch"
    ChannelBLL().insert_channel(ChannelDTO(channel_id, server_id, "news"))
    return FeedBLL().insert_feed(FeedDTO(
        "https://site.example/", f"https://site.example/rss{n}", f"F{n}", "", "", "", channel_id,
    ))


class PlanLimitTests(unittest.TestCase):
    def setUp(self):
        isolate_database()
        from bll.subscription_bll import SubscriptionBLL
        from bll.user_bll import UserBLL
        from dto.user_dto import UserDTO
        UserBLL().save_user(UserDTO("u1", "user1"))
        SubscriptionBLL().ensure_free_plan("u1")

    def test_free_plan_seeded_with_limits(self):
        from bll.plan_bll import PlanBLL
        free = PlanBLL().get_plan("free")
        self.assertEqual((free.max_servers, free.max_feeds, free.update_interval_seconds),
                         (3, 5, 86400))

    def test_free_plan_blocks_sixth_feed(self):
        from bll.quota_bll import QuotaBLL
        from bll.server_bll import ServerBLL
        from dto.server_dto import ServerDTO
        quota = QuotaBLL()
        for n in range(5):
            server = f"g{n % 2}"
            ServerBLL().insert_server(ServerDTO(server, server))
            self.assertIsNone(quota.check_can_add_feed("u1", server), n)
            self.assertTrue(add_feed(server, n))
        denial = quota.check_can_add_feed("u1", "g0")
        self.assertEqual((denial.kind, denial.limit), ("feeds", 5))
        self.assertEqual(quota.usage("u1").feeds, 5)
        self.assertEqual(quota.usage("u1").servers, 2)

    def test_free_plan_blocks_fourth_server(self):
        from bll.quota_bll import QuotaBLL
        from bll.server_bll import ServerBLL
        from dto.server_dto import ServerDTO
        quota = QuotaBLL()
        for n in range(3):
            ServerBLL().insert_server(ServerDTO(f"s{n}", "x"))
            self.assertIsNone(quota.check_can_add_feed("u1", f"s{n}"))
            add_feed(f"s{n}", n)
        ServerBLL().insert_server(ServerDTO("s3", "x"))
        denial = quota.check_can_add_feed("u1", "s3")
        self.assertEqual((denial.kind, denial.limit), ("servers", 3))
        # Another feed in an already owned server is still allowed.
        self.assertIsNone(quota.check_can_add_feed("u1", "s0"))

    def test_active_pro_plan_uses_pro_limits(self):
        from bll.quota_bll import QuotaBLL
        from bll.subscription_bll import SubscriptionBLL
        SubscriptionBLL().request_pro_plan("u1")
        self.assertEqual(QuotaBLL().effective_plan("u1").plan_code, "free")
        SubscriptionBLL().set_status("u1", "pro", "active")
        self.assertEqual(QuotaBLL().effective_plan("u1").plan_code, "pro")


class UpdateIntervalTests(unittest.TestCase):
    def setUp(self):
        isolate_database()

    def _feed(self):
        from bll.feed_bll import FeedBLL
        add_feed("g1", 1)
        return FeedBLL().get_feed_by_link_atom_feed_and_channel_id(
            "https://site.example/rss1", "g1-ch")

    def test_interval_starts_after_first_delivery(self):
        from bll.feed_bll import FeedBLL
        from cogs.events import _feed_is_due
        feed = self._feed()
        self.assertIsNone(feed.get_first_sent_time())
        self.assertTrue(_feed_is_due(feed, 86400))  # not sent yet: check every cycle

        FeedBLL().mark_feed_sent("https://site.example/rss1", "g1-ch")
        feed = self._feed_reload()
        self.assertIsNotNone(feed.get_first_sent_time())
        self.assertFalse(_feed_is_due(feed, 86400))
        self.assertTrue(_feed_is_due(feed, 0))

        with patch("cogs.events.time.time", return_value=time.time() + 86401):
            self.assertTrue(_feed_is_due(feed, 86400))

    def _feed_reload(self):
        from bll.feed_bll import FeedBLL
        return FeedBLL().get_feed_by_link_atom_feed_and_channel_id(
            "https://site.example/rss1", "g1-ch")


class BillingPageTests(unittest.TestCase):
    def setUp(self):
        isolate_database()
        from bll.subscription_bll import SubscriptionBLL
        from bll.user_bll import UserBLL
        from dto.user_dto import UserDTO
        from web.app import app
        UserBLL().save_user(UserDTO("u1", "user1"))
        SubscriptionBLL().ensure_free_plan("u1")
        app.config.update(TESTING=True, SECRET_KEY="plan-limits")
        self.client = app.test_client()
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "u1", "username": "user1"}
            sess["auth_session_id"] = "x"

    def test_billing_shows_plan_limits_from_database(self):
        from bll.plan_bll import PlanBLL
        plan = PlanBLL().get_plan("pro")
        plan.max_feeds = 42
        PlanBLL().update_plan(plan)
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
            html = self.client.get("/billing").get_data(as_text=True)
        self.assertIn("Tối đa 3 server", html)
        self.assertIn("Tối đa 5 feed", html)
        self.assertIn("1 ngày", html)
        self.assertIn("Tối đa 42 feed", html)
        self.assertRegex(html, re.compile(r"0\s*/\s*5"))


class PlanRequestTests(unittest.TestCase):
    """A Pro user requests an admin-created plan ("Siêu khuyến mãi")."""

    def setUp(self):
        isolate_database()
        from bll.plan_bll import PlanBLL
        from bll.subscription_bll import SubscriptionBLL
        from bll.user_bll import UserBLL
        from dto.plan_dto import PlanDTO
        from dto.user_dto import UserDTO
        from web.app import app
        UserBLL().save_user(UserDTO("u1", "user1"))
        SubscriptionBLL().ensure_free_plan("u1")
        SubscriptionBLL().set_status("u1", "pro", "active")
        PlanBLL().insert_plan(PlanDTO(
            "sieu-km", "Siêu khuyến mãi", "", 0, 30,
            max_servers=50, max_feeds=500, update_interval_seconds=60,
        ))
        app.config.update(TESTING=True, SECRET_KEY="plan-request")
        self.client = app.test_client()
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "u1", "username": "user1"}
            sess["auth_session_id"] = "x"
            sess["csrf_token"] = "t"

    def post(self, plan_code):
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
            return self.client.post("/billing", data={"csrf_token": "t", "plan_code": plan_code})

    def get_billing(self):
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
            return self.client.get("/billing").get_data(as_text=True)

    def test_billing_offers_request_button_for_custom_plan(self):
        html = self.get_billing()
        self.assertIn('name="plan_code" value="sieu-km"', html)
        self.assertRegex(html, r'<button class="button button-full" type="submit">\s*Đăng ký\s*</button>')
        self.assertNotIn("Gửi yêu cầu", html)
        # Logged-in user: logo goes to the user dashboard.
        self.assertRegex(html, r'<a class="brand" href="/dashboard"')
        self.assertNotIn('name="plan_code" value="pro"', html)  # already on Pro

    def test_pro_user_keeps_pro_while_request_pending_then_approved(self):
        from bll.quota_bll import QuotaBLL
        from bll.subscription_bll import SubscriptionBLL
        self.post("sieu-km")
        sub = SubscriptionBLL().get_subscription("u1")
        self.assertEqual((sub.get_plan_code(), sub.get_status(), sub.get_previous_plan_code()),
                         ("sieu-km", "pending", "pro"))
        self.assertEqual(QuotaBLL().effective_plan("u1").plan_code, "pro")
        self.assertIn("Yêu cầu đang chờ xử lý", self.get_billing())

        self.assertTrue(SubscriptionBLL().resolve_request("u1", approve=True))
        self.assertEqual(QuotaBLL().effective_plan("u1").plan_code, "sieu-km")

    def test_rejected_request_restores_pro(self):
        from bll.subscription_bll import SubscriptionBLL
        self.post("sieu-km")
        self.assertTrue(SubscriptionBLL().resolve_request("u1", approve=False))
        sub = SubscriptionBLL().get_subscription("u1")
        self.assertEqual((sub.get_plan_code(), sub.get_status()), ("pro", "active"))

    def test_user_can_cancel_pending_request(self):
        from bll.subscription_bll import SubscriptionBLL
        self.post("sieu-km")
        self.assertIn('name="action" value="cancel"', self.get_billing())
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}):
            self.client.post("/billing", data={"csrf_token": "t", "action": "cancel"})
        sub = SubscriptionBLL().get_subscription("u1")
        self.assertEqual((sub.get_plan_code(), sub.get_status()), ("pro", "active"))

    def test_rerequesting_plan_in_use_while_pending_is_refused(self):
        from bll.subscription_bll import SubscriptionBLL
        self.post("sieu-km")
        self.post("pro")  # still on Pro while waiting
        sub = SubscriptionBLL().get_subscription("u1")
        self.assertEqual((sub.get_plan_code(), sub.get_status()), ("sieu-km", "pending"))

    def test_pending_plan_stays_visible_after_admin_hides_it(self):
        from bll.plan_bll import PlanBLL
        self.post("sieu-km")
        PlanBLL().set_active("sieu-km", False)
        html = self.get_billing()
        self.assertIn("Siêu khuyến mãi", html)
        self.assertIn('name="action" value="cancel"', html)

    def test_admin_sees_pending_requests_in_user_list(self):
        self.post("sieu-km")
        with self.client.session_transaction() as sess:
            sess["admin"] = "root"
        html = self.client.get("/admin/users?status=pending").get_data(as_text=True)
        self.assertIn("@user1", html)
        self.assertIn("Chờ duyệt: Siêu khuyến mãi", html)
        detail = self.client.get("/admin/users/u1").get_data(as_text=True)
        self.assertIn("Duyệt yêu cầu Siêu khuyến mãi", detail)
        self.assertRegex(detail, r"Gói hiện tại</dt><dd>Pro</dd>")
        home = self.client.get("/admin").get_data(as_text=True)
        self.assertIn('href="/admin/users?status=pending"', home)

    def test_hidden_or_unknown_plan_is_refused(self):
        from bll.plan_bll import PlanBLL
        from bll.subscription_bll import SubscriptionBLL
        PlanBLL().set_active("sieu-km", False)
        self.post("sieu-km")
        self.assertEqual(SubscriptionBLL().get_subscription("u1").get_status(), "active")
        self.assertEqual(self.post("does-not-exist").status_code, 400)
        self.assertEqual(self.post("free").status_code, 400)


class AdminLayoutTests(unittest.TestCase):
    def setUp(self):
        isolate_database()
        from web.app import app
        app.config.update(TESTING=True, SECRET_KEY="admin-layout")
        self.client = app.test_client()

    def test_logo_on_admin_pages_goes_to_admin_dashboard(self):
        html = self.client.get("/admin/login").get_data(as_text=True)
        self.assertRegex(html, r'<a class="brand" href="/admin"')
        with self.client.session_transaction() as sess:
            sess["admin"] = "root"
        html = self.client.get("/admin/plans").get_data(as_text=True)
        self.assertRegex(html, r'<a class="brand" href="/admin"')

    def test_promotions_hidden_from_admin_ui(self):
        with self.client.session_transaction() as sess:
            sess["admin"] = "root"
        for path in ("/admin", "/admin/users"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertNotIn("/admin/promotions", html, path)
            self.assertNotIn("Khuyến mãi", html, path)


if __name__ == "__main__":
    unittest.main()
