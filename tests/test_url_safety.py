"""Regression tests: feed URLs must never become javascript:/data: links."""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from dto.entry_dto import EntryDTO  # noqa: E402
from dto.feed_dto import FeedDTO  # noqa: E402
from utils.url_safety import safe_http_url  # noqa: E402
from web.app import app  # noqa: E402

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


JS = "javascript:alert(1)"
DANGEROUS = [
    JS,
    "JavaScript:alert(1)",
    "  javascript:alert(1)",
    "java\tscript:alert(1)",
    "java\nscript:alert(1)",
    "javascript&colon;alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "//evil.example/x",
    "/relative/path",
    "https://user:pass@example.com/",
    "http://",
    "http://exa mple.com/",
    "http://example.com:99999/",
    "",
    None,
    123,
]

MALICIOUS_FEED = (
    b"<?xml version='1.0'?><rss version='2.0' xmlns:media='http://search.yahoo.com/mrss/'>"
    b"<channel><title>Evil</title><link>javascript:alert(1)</link>"
    b"<image><url>javascript:alert(2)</url></image>"
    b"<item><guid>g1</guid><title>Post</title><link>javascript:alert(3)</link>"
    b"<media:thumbnail url='javascript:alert(4)'/></item>"
    b"</channel></rss>"
)


class SafeHttpUrlTests(unittest.TestCase):
    def test_rejects_non_http_and_malformed_values(self):
        for value in DANGEROUS:
            self.assertEqual(safe_http_url(value), "", repr(value))

    def test_keeps_http_and_https(self):
        for value in ("http://example.com", "https://example.com/feed.xml?a=1#x", "HTTPS://Example.com/"):
            self.assertEqual(safe_http_url(value), value)
        self.assertEqual(safe_http_url("  https://example.com/  "), "https://example.com/")


class FeedParsingTests(unittest.TestCase):
    def _read(self):
        from utils.handle_rss import read_rss_entries

        with patch("utils.handle_rss.safe_get", return_value=Mock(content=MALICIOUS_FEED)):
            return read_rss_entries("https://feed.example/rss.xml", limit=None)

    def test_feedparser_still_returns_javascript_links(self):
        """Precondition for this regression: feedparser does not filter schemes."""
        import feedparser

        parsed = feedparser.parse(MALICIOUS_FEED)
        self.assertEqual(parsed.feed.link, JS)

    def test_parsed_links_and_images_are_sanitized(self):
        feed_dto, entries = self._read()
        self.assertEqual(feed_dto.get_link_feed(), "https://feed.example/rss.xml")
        self.assertEqual(feed_dto.get_logo_feed(), "")
        self.assertEqual(entries[0].get_link_entry(), "")
        self.assertEqual(entries[0].get_image_entry(), "")
        self.assertEqual(entries[0].get_entry_key(), f"{feed_dto.get_link_atom_feed()}::g1")


class BotSetFeedTests(unittest.IsolatedAsyncioTestCase):
    def _cog(self):
        from cogs.command_set_feed import CommandSetFeed

        return CommandSetFeed(Mock())

    def _channel(self):
        import nextcord

        guild = Mock(spec=nextcord.Guild)
        guild.id, guild.name, guild.owner_id = 77, "Guild", 1
        channel = Mock(spec=nextcord.TextChannel)
        channel.id, channel.name, channel.guild, channel.mention = 55, "news", guild, "<#55>"
        self.guild = guild
        self.owner = Mock(spec=nextcord.Member)
        self.owner.id, self.owner.guild = 1, guild
        return channel

    async def test_rejects_javascript_feed_url_before_fetching(self):
        source = Mock(send=AsyncMock())
        with patch("cogs.command_set_feed.read_rss_link") as read, \
                patch("cogs.command_set_feed.QuotaBLL") as quota_bll:
            channel = self._channel()
            await self._cog()._handle_feed(source, self.guild, channel, self.owner, JS)
        read.assert_not_called()
        quota_bll.return_value.add_feed.assert_not_called()
        self.assertIn("http", source.send.await_args.args[0])

    async def test_stored_website_link_is_never_javascript(self):
        feed_dto = FeedDTO(JS, "id", "Evil", "", "", "", "")
        source = Mock(send=AsyncMock())
        with patch("cogs.command_set_feed.read_rss_link", return_value=(feed_dto, None)), \
                patch("cogs.command_set_feed.QuotaBLL") as quota_bll, \
                patch("cogs.command_set_feed.ServerBLL"), \
                patch("cogs.command_set_feed.ChannelBLL"):
            quota_bll.return_value.add_feed.return_value = ("ok", None)
            channel = self._channel()
            await self._cog()._handle_feed(source, self.guild, channel, self.owner, "https://feed.example/rss.xml")
        stored = quota_bll.return_value.add_feed.call_args.args[0]
        self.assertEqual(stored.get_link_feed(), "https://feed.example/rss.xml")


class RenderTests(unittest.TestCase):
    """Rows saved before this fix may still contain javascript: URLs."""

    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="url-safety")
        self.client = app.test_client()

    def test_guild_feeds_page_does_not_link_stored_javascript_url(self):
        feed = FeedDTO(JS, "https://feed.example/rss.xml", "Evil feed", "", JS, "", "ch-1")
        channel = Mock()
        channel.get_state.return_value = 1
        channel.get_server_id.return_value = "g1"
        channel.get_channel_id.return_value = "ch-1"
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "1", "username": "u"}
            sess["auth_session_id"] = "x"
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}), \
                patch("web.app._authorized_guild", return_value={"id": "g1", "name": "G", "icon": None}), \
                patch("web.app._bot_channels", return_value=[{"id": "ch-1", "name": "news", "type": 0}]), \
                patch("web.app.ChannelBLL") as channel_bll, \
                patch("web.app.FeedBLL") as feed_bll:
            channel_bll.return_value.get_all_channel.return_value = [channel]
            feed_bll.return_value.get_all_feed.return_value = [feed]
            response = self.client.get("/guilds/g1/feeds")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Evil feed", html)
        self.assertNotIn('href="javascript:', html.lower())

    def test_safe_url_filter(self):
        with app.test_request_context("/"):
            render = app.jinja_env.from_string("{{ u|safe_url }}")
            self.assertEqual(render.render(u=JS), "")
            self.assertEqual(render.render(u="https://example.com/a"), "https://example.com/a")

    def test_discord_embed_drops_javascript_links(self):
        from gui.embed_feed import EmbedFeed

        feed = FeedDTO(JS, "id", "Evil", "desc", JS, "", "ch-1")
        entry = EntryDTO(JS, JS, "id", "Post", "body", JS, "", "ch-1", entry_key="k")
        embed = EmbedFeed(id_server="1", feed_dto=feed, entry_dto=entry)
        payload = str(embed.to_dict())
        self.assertNotIn("javascript:", payload)
        self.assertIn("body", embed.description)


if __name__ == "__main__":
    unittest.main()
