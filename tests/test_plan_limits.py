import sys
import threading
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


def quota_add(server_id: str, n: int):
    """Add feed n through the quota-enforcing path. Returns (result, denial)."""
    from bll.channel_bll import ChannelBLL
    from bll.quota_bll import QuotaBLL
    from bll.server_bll import ServerBLL
    from dto.channel_dto import ChannelDTO
    from dto.feed_dto import FeedDTO
    from dto.server_dto import ServerDTO
    ServerBLL().insert_server(ServerDTO(server_id, f"S{server_id}"))
    channel_id = f"{server_id}-ch"
    ChannelBLL().insert_channel(ChannelDTO(channel_id, server_id, "news"))
    return QuotaBLL().add_feed(FeedDTO(
        "https://site.example/", f"https://site.example/rss{n}", f"F{n}", "", "", "", channel_id,
    ), server_id)


class PlanLimitTests(unittest.TestCase):
    def setUp(self):
        isolate_database()

    def test_free_plan_seeded_with_limits(self):
        from bll.plan_bll import PlanBLL
        free = PlanBLL().get_plan("free")
        self.assertEqual((free.max_feeds, free.update_interval_seconds, free.currency), (3, 86400, "USD"))
        self.assertFalse(free.is_purchasable())

    def test_seeded_pro_plan_is_not_purchasable_without_price_and_paypal_id(self):
        from bll.plan_bll import PlanBLL
        self.assertFalse(PlanBLL().get_plan("pro").is_purchasable())

    def test_free_plan_blocks_fourth_feed_in_one_server_only(self):
        for n in range(3):
            self.assertEqual(quota_add("g1", n)[0], "ok")
        result, denial = quota_add("g1", 3)
        self.assertEqual(result, "limit")
        self.assertEqual((denial.kind, denial.limit, denial.plan_name), ("feeds", 3, "Free"))
        # Quota is per server: another server has its own allowance.
        self.assertEqual(quota_add("g2", 0)[0], "ok")

    def test_denial_keeps_existing_feeds_active_and_message_has_next_step(self):
        from bll.feed_bll import FeedBLL
        from bll.quota_bll import format_denial_en
        for n in range(3):
            quota_add("g1", n)
        _, denial = quota_add("g1", 3)
        self.assertEqual(FeedBLL().count_active_feeds_in_server("g1"), 3)
        message = format_denial_en(denial)
        self.assertIn("Existing feeds keep running", message)
        self.assertIn("Upgrade", message)

    def test_duplicate_feed_is_reported_as_exists(self):
        quota_add("g1", 0)
        self.assertEqual(quota_add("g1", 0)[0], "exists")

    def test_concurrent_adds_cannot_exceed_limit(self):
        quota_add("g1", 100)  # create server/channel rows first
        results = []

        def worker(n):
            results.append(quota_add("g1", n)[0])

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(1, 13)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        from bll.feed_bll import FeedBLL
        self.assertEqual(FeedBLL().count_active_feeds_in_server("g1"), 3)
        self.assertEqual(results.count("ok"), 2)
        self.assertEqual(results.count("limit"), 10)

    def test_lowering_plan_does_not_stop_existing_feeds(self):
        from bll.feed_bll import FeedBLL
        from bll.plan_bll import PlanBLL
        for n in range(3):
            quota_add("g1", n)
        free = PlanBLL().get_plan("free")
        free.max_feeds = 2
        PlanBLL().update_plan(free)
        self.assertEqual(quota_add("g1", 9)[0], "limit")
        self.assertEqual(FeedBLL().count_active_feeds_in_server("g1"), 3)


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
