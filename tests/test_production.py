"""Feed load limits, web feed resolution and production settings."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from cogs import events  # noqa: E402
from dto.entry_dto import EntryDTO  # noqa: E402
from web.app import _resolve_feed, app  # noqa: E402

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


def entry(key):
    return EntryDTO(key, "https://e/", "https://e/feed.xml", key, "", "", "", "c1", entry_key=key)


class FeedLoadLimitTests(unittest.TestCase):
    def test_backlog_is_delivered_oldest_first_in_batches(self):
        newest_first = [entry(f"e{i}") for i in range(25)]
        with patch.object(events, "FEED_MAX_SEND_PER_CYCLE", 10):
            batch = events._limit_backlog(newest_first, "https://e/feed.xml")
        self.assertEqual([e.get_entry_key() for e in batch], [f"e{i}" for i in range(15, 25)])

    def test_small_backlog_is_untouched(self):
        entries = [entry("a"), entry("b")]
        self.assertEqual(events._limit_backlog(entries, "f"), entries)

    def test_read_rss_entries_caps_unbounded_reads(self):
        from utils import handle_rss

        items = "".join(f"<item><guid>id-{i}</guid><title>{i}</title></item>" for i in range(80))
        resp = Mock(content=f"<rss version='2.0'><channel><title>T</title>{items}</channel></rss>".encode())
        with patch("utils.handle_rss.safe_get", return_value=resp), \
                patch.object(handle_rss, "FEED_MAX_ENTRIES", 30):
            _, unbounded = handle_rss.read_rss_entries("https://e/feed.xml", limit=None)
            _, limited = handle_rss.read_rss_entries("https://e/feed.xml", limit=5)
        self.assertEqual(len(unbounded), 30)
        self.assertEqual(len(limited), 5)

    def test_heartbeat_written_after_cycle(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "beat")
            with patch.object(events, "HEARTBEAT_FILE", path):
                events._write_heartbeat()
            self.assertTrue(os.path.exists(path))


class WebFeedResolutionTests(unittest.TestCase):
    def test_website_url_falls_back_to_feed_discovery(self):
        from utils.handle_rss import FeedFetchError

        feed_dto = Mock()
        feed_dto.get_title_feed.return_value = "Blog"
        feed_dto.get_link_feed.return_value = "https://blog.example/"

        def read(rss_link):
            if rss_link == "https://blog.example/":
                raise FeedFetchError("not a feed")
            return feed_dto, None

        with app.test_request_context("/"), \
                patch("utils.handle_rss.read_rss_link", side_effect=read), \
                patch("utils.handle_rss.discover_rss_link", return_value="/feed.xml"):
            result, url = _resolve_feed("https://blog.example/")
        self.assertIs(result, feed_dto)
        self.assertEqual(url, "https://blog.example/feed.xml")

    def test_blocked_url_gives_user_facing_error(self):
        from utils.handle_rss import UnsafeFeedURLError

        with app.test_request_context("/"), \
                patch("utils.handle_rss.read_rss_link", side_effect=UnsafeFeedURLError("blocked")):
            with self.assertRaises(ValueError) as ctx:
                _resolve_feed("https://evil.example/")
        self.assertIn("nội bộ", str(ctx.exception))


class ProductionSettingsTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_health_endpoint(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_health_endpoint_reports_database_failure(self):
        import dal.base_dal as base_dal

        with patch.object(base_dal, "db_path", str(PROJECT_ROOT / "no-such-dir" / "x" / "db.sqlite3")):
            response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)

    def test_security_headers(self):
        headers = self.client.get("/").headers
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertIn("Referrer-Policy", headers)

    def test_secure_cookie_inferred_from_https_redirect_uri(self):
        from web.app import _env_flag

        with patch.dict(os.environ, {"COOKIE_SECURE": ""}):
            self.assertTrue(_env_flag("COOKIE_SECURE", default=True))
        with patch.dict(os.environ, {"COOKIE_SECURE": "false"}):
            self.assertFalse(_env_flag("COOKIE_SECURE", default=True))

    def test_wsgi_entry_point_exposes_app(self):
        import wsgi

        self.assertIs(wsgi.app, app)

    def test_bot_healthcheck_uses_heartbeat_age(self):
        import tempfile
        import time

        import healthcheck

        with tempfile.TemporaryDirectory() as tmp:
            beat = os.path.join(tmp, "beat")
            with patch.dict(os.environ, {"HEARTBEAT_FILE": beat, "HEARTBEAT_MAX_AGE": "60"}):
                self.assertFalse(healthcheck.check_bot())
                Path(beat).write_text("1")
                self.assertTrue(healthcheck.check_bot())
                old = time.time() - 120
                os.utime(beat, (old, old))
                self.assertFalse(healthcheck.check_bot())


if __name__ == "__main__":
    unittest.main()
