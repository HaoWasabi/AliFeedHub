import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from web.app import app


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


class WebDetailPageTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="detail-test-secret")
        self.client = app.test_client()

    def _guild_and_channel(self):
        guild = SimpleNamespace(id="guild-1", name="News server")
        channel = Mock()
        channel.get_state.return_value = 1
        channel.get_server_id.return_value = "guild-1"
        channel.get_channel_name.return_value = "news"
        return guild, channel

    def test_entry_detail_displays_full_content(self):
        guild, channel = self._guild_and_channel()
        full_content = "Full article text. " * 100
        entry = Mock()
        entry.get_title_entry.return_value = "Article details"
        entry.get_description_entry.return_value = full_content
        entry.get_link_entry.return_value = "https://example.com/article"
        entry.get_image_entry.return_value = ""
        entry.get_pubdate_entry.return_value = "2026-01-01"
        entry.get_created_time.return_value = None
        entry.get_channel_id.return_value = "channel-1"
        entry.get_link_atom_feed.return_value = "https://example.com/feed.xml"
        entry.get_entry_key.return_value = "feed::entry"

        with (
            patch("web.app._login_required", return_value=None),
            patch("web.app._authorized_guild", return_value=guild),
            patch("web.app.ChannelBLL") as channel_bll,
            patch("web.app.EntryBLL") as entry_bll,
            patch("web.app.FeedBLL") as feed_bll,
        ):
            channel_bll.return_value.get_channel_by_channel_id.return_value = channel
            entry_bll.return_value.get_entry_by_entry_key_and_channel_id.return_value = entry
            feed_bll.return_value.get_feed_by_link_atom_feed_and_channel_id.return_value = None

            response = self.client.get(
                "/guilds/guild-1/entries/detail"
                "?channel_id=channel-1&entry_key=feed%3A%3Aentry"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(full_content.encode("utf-8"), response.data)

    def test_feed_detail_renders_description_and_published_entries(self):
        guild, channel = self._guild_and_channel()
        full_description = "Full feed description. " * 30
        feed = Mock()
        feed.get_title_feed.return_value = "Example feed"
        feed.get_description_feed.return_value = full_description
        feed.get_link_feed.return_value = "https://example.com"
        feed.get_link_atom_feed.return_value = "https://example.com/feed.xml"
        feed.get_logo_feed.return_value = ""
        feed.get_created_time.return_value = None
        entry = Mock()
        entry.get_title_entry.return_value = "Published article"
        entry.get_link_entry.return_value = "https://example.com/article"
        entry.get_pubdate_entry.return_value = "2026-01-01"
        entry.get_created_time.return_value = None
        entry.get_description_entry.return_value = "Published article body"
        entry.get_entry_key.return_value = "feed::entry"

        with (
            patch("web.app._login_required", return_value=None),
            patch("web.app._authorized_guild", return_value=guild),
            patch("web.app.ChannelBLL") as channel_bll,
            patch("web.app.FeedBLL") as feed_bll,
            patch("web.app.EntryBLL") as entry_bll,
        ):
            channel_bll.return_value.get_channel_by_channel_id.return_value = channel
            feed_bll.return_value.get_feed_by_link_atom_feed_and_channel_id.return_value = feed
            entry_bll.return_value.get_entries_by_feed_and_channel_id.return_value = [entry]

            response = self.client.get(
                "/guilds/guild-1/feeds/detail"
                "?channel_id=channel-1&link_atom_feed=https%3A%2F%2Fexample.com%2Ffeed.xml"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(full_description.encode("utf-8"), response.data)
        self.assertIn(b"Published article", response.data)
        self.assertIn(">Tắt feed</button>".encode("utf-8"), response.data)
        self.assertIn(b'name="csrf_token"', response.data)
        entry_bll.return_value.get_entries_by_feed_and_channel_id.assert_called_once_with(
            "https://example.com/feed.xml", "channel-1"
        )

    def test_dashboard_limits_recent_articles_to_five(self):
        channel = Mock()
        channel.get_channel_id.return_value = "channel-1"
        channel.get_server_id.return_value = "guild-1"
        channel.get_channel_name.return_value = "news"
        channel.get_state.return_value = 1
        with self.client.session_transaction() as browser_session:
            browser_session["user"] = {
                "discord_id": "discord-user",
                "username": "test-user",
            }

        with (
            patch("web.app._login_required", return_value=None),
            patch(
                "web.app._admin_guilds",
                return_value=[{"id": "guild-1", "name": "News server", "icon": None}],
            ),
            patch("web.app._bot_is_in_guild", return_value=True),
            patch("web.app.ChannelBLL") as channel_bll,
            patch("web.app.FeedBLL") as feed_bll,
            patch("web.app.EntryBLL") as entry_bll,
            patch("web.app.SubscriptionBLL") as subscription_bll,
        ):
            channel_bll.return_value.get_all_channel.return_value = [channel]
            feed_bll.return_value.get_all_feed.return_value = []
            entry_bll.return_value.get_recent_entries_by_channel_ids.return_value = []
            subscription_bll.return_value.get_subscription.return_value = None

            response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        entry_bll.return_value.get_recent_entries_by_channel_ids.assert_called_once_with(
            ["channel-1"], limit=5
        )


if __name__ == "__main__":
    unittest.main()
