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


if __name__ == "__main__":
    unittest.main()
