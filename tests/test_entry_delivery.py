import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src"))

from cogs.events import Events, _select_entries_to_deliver
from dal.entry_dal import EntryDAL
from dto.entry_dto import EntryDTO


def make_entry(link: str, entry_key: str) -> EntryDTO:
    return EntryDTO(
        link_entry=link,
        link_feed="https://example.com/",
        link_atom_feed="https://example.com/feed.xml",
        title_entry=entry_key,
        description_entry="",
        image_entry="",
        pubdate_entry="",
        channel_id="channel-1",
        entry_key=entry_key,
    )


class EntryDeliveryTests(unittest.TestCase):
    def test_selects_new_items_before_last_sent_and_retries_pending(self):
        entries = [
            make_entry("newest", "newest"),
            make_entry("pending", "pending"),
            make_entry("older", "older"),
            make_entry("sent", "sent"),
        ]

        selected = _select_entries_to_deliver(
            entries,
            [None, "pending", None, "sent"],
            has_history=True,
        )

        self.assertEqual(
            [entry.get_entry_key() for entry in selected],
            ["newest", "pending", "older"],
        )

    def test_first_poll_preserves_latest_only_behavior(self):
        entries = [make_entry("newest", "newest"), make_entry("older", "older")]

        selected = _select_entries_to_deliver(entries, [None, None], has_history=False)

        self.assertEqual([entry.get_entry_key() for entry in selected], ["newest"])

    def test_pending_initial_entry_does_not_trigger_backlog(self):
        entries = [make_entry("newest", "newest"), make_entry("older", "older")]

        selected = _select_entries_to_deliver(
            entries,
            ["pending", None],
            has_history=True,
        )

        self.assertEqual([entry.get_entry_key() for entry in selected], ["newest"])

    def test_delivery_state_and_legacy_entry_migration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "entries.sqlite3")
            connection = sqlite3.connect(db_path)
            connection.execute('''
                CREATE TABLE tbl_entry(
                    link_entry TEXT,
                    link_feed TEXT,
                    link_atom_feed TEXT,
                    title_entry TEXT,
                    description_entry TEXT,
                    image_entry TEXT,
                    pubdate_entry DATETIME,
                    channel_id TEXT,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (link_entry, channel_id)
                )
            ''')
            connection.execute('''
                INSERT INTO tbl_entry(
                    link_entry, link_feed, link_atom_feed, title_entry,
                    description_entry, image_entry, pubdate_entry, channel_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                "https://example.com/old", "https://example.com/",
                "https://example.com/feed.xml", "Old", "", "", "",
                "channel-1",
            ))
            connection.commit()
            connection.close()

            with patch("dal.base_dal.db_path", db_path):
                dal = EntryDAL()
                self.assertEqual(
                    dal.get_entry_delivery_status(
                        "feed::old-guid",
                        "https://example.com/old",
                        "https://example.com/feed.xml",
                        "channel-1",
                    ),
                    "sent",
                )

                first = make_entry("", "feed::guid-1")
                second = make_entry("", "feed::guid-2")
                self.assertTrue(dal.insert_entry(first))
                self.assertTrue(dal.insert_entry(second))
                self.assertEqual(
                    dal.get_entry_delivery_status(
                        first.get_entry_key(), "", first.get_link_atom_feed(), "channel-1"
                    ),
                    "pending",
                )
                self.assertTrue(
                    dal.mark_entry_sent(first.get_entry_key(), "channel-1")
                )
                self.assertEqual(
                    dal.get_entry_delivery_status(
                        first.get_entry_key(), "", first.get_link_atom_feed(), "channel-1"
                    ),
                    "sent",
                )


class EventEntryDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatches_all_new_entries_in_oldest_first_order(self):
        events = Events(Mock())
        feed_dto = Mock()
        feed_dto.get_link_atom_feed.return_value = "https://example.com/feed.xml"
        entries = [
            make_entry("newest", "newest"),
            make_entry("middle", "middle"),
            make_entry("already-sent", "already-sent"),
        ]
        statuses = {
            "newest": None,
            "middle": None,
            "already-sent": "sent",
        }
        entry_bll = Mock()

        def get_status(entry, _channel_id):
            return statuses.get(entry.get_entry_key())

        def insert_entry(entry):
            if statuses.get(entry.get_entry_key()) is None:
                statuses[entry.get_entry_key()] = "pending"
            return True

        def mark_sent(entry, _channel_id):
            statuses[entry.get_entry_key()] = "sent"
            return True

        entry_bll.get_entry_delivery_status.side_effect = get_status
        entry_bll.has_entries_by_feed.return_value = True
        entry_bll.insert_entry.side_effect = insert_entry
        entry_bll.mark_entry_sent.side_effect = mark_sent

        target = Mock(id=10, name="news", send=AsyncMock())
        with (
            patch(
                "cogs.events._read_feed_with_retry",
                return_value=(feed_dto, entries),
            ),
            patch("cogs.events.FeedBLL"),
            patch(
                "cogs.events.EmbedFeed",
                side_effect=lambda **kwargs: kwargs["entry_dto"].get_entry_key(),
            ),
        ):
            await events._process_feed_and_send(
                Mock(
                    get_link_atom_feed=lambda: "https://example.com/feed.xml",
                    get_title_feed=lambda: "Example",
                ),
                entry_bll,
                target,
                "guild-1",
            )

        self.assertEqual(
            [call.kwargs["embed"] for call in target.send.await_args_list],
            ["middle", "newest"],
        )
        self.assertEqual(statuses["middle"], "sent")
        self.assertEqual(statuses["newest"], "sent")


if __name__ == "__main__":
    unittest.main()
