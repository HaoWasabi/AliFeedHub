import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

import requests


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src"))

from cogs.events import (
    FEED_FAILURE_ALERT_AFTER_SECONDS,
    Events,
    _read_feed_with_retry,
)
from dal.feed_dal import FeedDAL
from dto.feed_dto import FeedDTO
from utils.handle_rss import (
    FeedFetchError,
    TransientFeedFetchError,
    _parse_feed,
    read_rss_entries,
)


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


class FeedErrorHandlingTests(unittest.IsolatedAsyncioTestCase):
    async def test_feed_fetch_retries_transient_errors(self):
        successful_result = (Mock(), Mock())

        with (
            patch(
                "cogs.events.read_rss_entries",
                side_effect=[
                    TransientFeedFetchError("temporary"),
                    TransientFeedFetchError("temporary"),
                    successful_result,
                ],
            ) as read_feed,
            patch("cogs.events.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            result = await _read_feed_with_retry("https://example.com/feed.xml")

        self.assertIs(result, successful_result)
        self.assertEqual(read_feed.call_count, 3)
        self.assertEqual(sleep.await_args_list, [call(1), call(2)])

    async def test_prolonged_failure_sends_one_alert(self):
        events = Events(Mock())
        feed = Mock()
        feed.get_link_atom_feed.return_value = "https://example.com/feed.xml"
        feed.get_title_feed.return_value = "Example"
        target = Mock(id=123, send=AsyncMock())
        entry_bll = Mock()
        feed_bll = Mock()
        feed_bll.record_feed_failure.return_value = (
            100.0,
            "upstream returned 503",
            False,
        )

        with (
            patch("cogs.events.FeedBLL", return_value=feed_bll),
            patch(
                "cogs.events._read_feed_with_retry",
                side_effect=FeedFetchError("upstream returned 503"),
            ),
            patch(
                "cogs.events.time.time",
                return_value=100.0 + FEED_FAILURE_ALERT_AFTER_SECONDS,
            ),
        ):
            await events._process_feed_and_send(feed, entry_bll, target, "guild-1")

        target.send.assert_awaited_once()
        feed_bll.mark_feed_failure_alerted.assert_called_once_with(
            "https://example.com/feed.xml", "123"
        )

    def test_http_errors_are_reported_as_feed_fetch_errors(self):
        response = Mock()
        http_error = requests.HTTPError("503")
        http_error.response = Mock(status_code=503)
        response.raise_for_status.side_effect = http_error

        with patch("utils.handle_rss.safe_get", return_value=response):
            with self.assertRaises(TransientFeedFetchError):
                _parse_feed("https://example.com/feed.xml")

    def test_permanent_http_errors_are_not_transient(self):
        response = Mock()
        http_error = requests.HTTPError("404")
        http_error.response = Mock(status_code=404)
        response.raise_for_status.side_effect = http_error

        with patch("utils.handle_rss.safe_get", return_value=response):
            with self.assertRaises(FeedFetchError) as error:
                _parse_feed("https://example.com/feed.xml")

        self.assertNotIsInstance(error.exception, TransientFeedFetchError)

    def test_valid_feed_content_is_parsed(self):
        response = Mock()
        response.content = (
            b"<rss version='2.0'><channel><title>Example</title>"
            b"<link>https://example.com</link></channel></rss>"
        )

        with patch("utils.handle_rss.safe_get", return_value=response):
            feed = _parse_feed("https://example.com/feed.xml")

        self.assertEqual(feed.feed.title, "Example")

    def test_reads_all_entries_and_uses_guid_without_a_link(self):
        response = Mock()
        response.content = (
            b"<rss version='2.0'><channel><title>Example</title>"
            b"<item><guid isPermaLink='false'>entry-1</guid><title>One</title></item>"
            b"<item><guid isPermaLink='false'>entry-2</guid><title>Two</title></item>"
            b"</channel></rss>"
        )

        with patch("utils.handle_rss.safe_get", return_value=response):
            _, entries = read_rss_entries(
                "https://example.com/feed.xml",
                limit=None,
            )

        self.assertEqual(len(entries), 2)
        self.assertEqual(
            [entry.get_entry_key() for entry in entries],
            [
                "https://example.com/feed.xml::entry-1",
                "https://example.com/feed.xml::entry-2",
            ],
        )
        self.assertEqual([entry.get_link_entry() for entry in entries], ["", ""])

    async def test_permanent_feed_errors_are_not_retried(self):
        with patch(
            "cogs.events.read_rss_entries",
            side_effect=FeedFetchError("invalid feed"),
        ) as read_feed:
            with self.assertRaises(FeedFetchError):
                await _read_feed_with_retry("https://example.com/feed.xml")

        read_feed.assert_called_once()

    def test_feed_failure_and_alert_state_persist_in_sqlite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "feed-health.sqlite3")
            with patch("dal.base_dal.db_path", db_path):
                dal = FeedDAL()
                first_failure = dal.record_feed_failure(
                    "https://example.com/feed.xml", "channel-1", "503"
                )
                repeated_failure = dal.record_feed_failure(
                    "https://example.com/feed.xml", "channel-1", "504"
                )

                self.assertEqual(first_failure[0], repeated_failure[0])
                self.assertEqual(repeated_failure[1:], ("504", False))

                dal.mark_feed_failure_alerted(
                    "https://example.com/feed.xml", "channel-1"
                )
                alerted_failure = dal.record_feed_failure(
                    "https://example.com/feed.xml", "channel-1", "503"
                )
                self.assertTrue(alerted_failure[2])

                dal.clear_feed_failure("https://example.com/feed.xml", "channel-1")
                cleared_state = dal.record_feed_failure(
                    "https://example.com/feed.xml", "channel-1", "503"
                )
                self.assertFalse(cleared_state[2])

    def test_readding_soft_deleted_feed_marks_latest_for_redelivery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "feed-reactivation.sqlite3")
            with patch("dal.base_dal.db_path", db_path):
                dal = FeedDAL()
                feed = FeedDTO(
                    "https://example.com/",
                    "https://example.com/feed.xml",
                    "Example",
                    "",
                    "",
                    "",
                    "channel-1",
                )
                self.assertTrue(dal.insert_feed(feed))
                self.assertFalse(
                    dal.get_all_feed()[0].get_send_latest_on_reactivation()
                )
                self.assertTrue(
                    dal.delete_feed_by_link_atom_feed_and_channel_id(
                        feed.get_link_atom_feed(), "channel-1"
                    )
                )
                self.assertTrue(dal.insert_feed(feed))

                reactivated = dal.get_all_feed()[0]
                self.assertTrue(reactivated.get_send_latest_on_reactivation())
                self.assertTrue(
                    dal.clear_reactivation_flag(
                        feed.get_link_atom_feed(), "channel-1"
                    )
                )
                self.assertFalse(
                    dal.get_all_feed()[0].get_send_latest_on_reactivation()
                )


if __name__ == "__main__":
    unittest.main()
