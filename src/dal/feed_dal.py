import sqlite3
import time
from typing import List, Optional, Tuple
from dto.feed_dto import FeedDTO
from .base_dal import BaseDAL, logger

def _row_to_feed(row) -> FeedDTO:
    return FeedDTO(
        row[0], row[1], row[2], row[3], row[4], row[5], row[6], int(row[7]), row[8],
        bool(row[9]), row[10], row[11],
    )


class FeedDAL(BaseDAL):
    def __init__(self):
        super().__init__()
        
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS tbl_feed(
                link_feed TEXT,
                link_atom_feed TEXT,
                title_feed TEXT,
                description_feed TEXT,
                logo_feed TEXT,
                pubdate_feed DATETIME,
                channel_id TEXT ,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                send_latest_on_reactivation INTEGER NOT NULL DEFAULT 0,
                first_sent_time REAL,
                last_fetch_time REAL,
                PRIMARY KEY (link_feed, link_atom_feed, channel_id),
                FOREIGN KEY (channel_id) REFERENCES tbl_channel(channel_id)
            )
            ''')
            self.cursor.execute("PRAGMA table_info(tbl_feed)")
            columns = {column[1] for column in self.cursor.fetchall()}
            if "is_active" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_feed ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
            else:
                self.cursor.execute(
                    "UPDATE tbl_feed SET is_active = 1 WHERE is_active IS NULL"
                )
            if "created_time" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_feed ADD COLUMN created_time TIMESTAMP"
                )
            if "send_latest_on_reactivation" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_feed ADD COLUMN "
                    "send_latest_on_reactivation INTEGER NOT NULL DEFAULT 0"
                )
            for name in ("first_sent_time", "last_fetch_time"):
                if name not in columns:
                    self.cursor.execute(f"ALTER TABLE tbl_feed ADD COLUMN {name} REAL")
            self.cursor.execute(
                "UPDATE tbl_feed SET created_time = CURRENT_TIMESTAMP WHERE created_time IS NULL"
            )
            self.cursor.execute('''
                CREATE TABLE IF NOT EXISTS tbl_feed_health(
                    link_atom_feed TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    failure_since REAL NOT NULL,
                    last_error TEXT NOT NULL,
                    alert_sent INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (link_atom_feed, channel_id)
                )
            ''')
            self.connection.commit()
            logger.info(f"Table 'tbl_feed' created successfully.")
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_feed': {e}")
            raise
        finally:
            self.close_connection()
            
    def insert_feed(self, feed_dto: FeedDTO) -> bool:
        return self._insert_feed(feed_dto, None) == "ok"

    def insert_feed_with_limit(self, feed_dto: FeedDTO, server_id: str, max_feeds: int) -> str:
        """Insert (or reactivate) a feed unless the server already has `max_feeds`
        active feeds (0 = unlimited). The count and the write happen in one
        write-locked transaction, so concurrent adds cannot exceed the limit.

        Returns "ok", "exists", "limit" or "error".
        """
        return self._insert_feed(feed_dto, (server_id, max_feeds))

    def _insert_feed(self, feed_dto: FeedDTO, quota) -> str:
        self.open_connection()
        try:
            with self.connection:
                if quota and quota[1] > 0:
                    self.cursor.execute("BEGIN IMMEDIATE")
                self.cursor.execute('''
                    SELECT is_active FROM tbl_feed
                    WHERE link_feed = ? AND link_atom_feed = ? AND channel_id = ?
                    ''', (feed_dto.get_link_feed(), feed_dto.get_link_atom_feed(), feed_dto.get_channel_id()))
                existing = self.cursor.fetchone()
                if existing and int(existing[0]) == 1:
                    logger.error(f"Feed with link_atom_feed={feed_dto.get_link_atom_feed()} and link_feed={feed_dto.get_link_feed()} already exists in 'tbl_feed'")
                    return "exists"
                if quota and quota[1] > 0:
                    self.cursor.execute(
                        "SELECT COUNT(*) FROM tbl_feed f "
                        "JOIN tbl_channel c ON c.channel_id = f.channel_id AND c.is_active = 1 "
                        "WHERE f.is_active = 1 AND c.server_id = ?", (quota[0],))
                    if self.cursor.fetchone()[0] >= quota[1]:
                        return "limit"
                if existing:
                    self.cursor.execute('''
                        UPDATE tbl_feed
                        SET title_feed = ?, description_feed = ?, logo_feed = ?,
                            pubdate_feed = ?, is_active = ?,
                            send_latest_on_reactivation = 1,
                            first_sent_time = NULL, last_fetch_time = NULL
                        WHERE link_feed = ? AND link_atom_feed = ? AND channel_id = ?
                        ''', (feed_dto.get_title_feed(), feed_dto.get_description_feed(),
                              feed_dto.get_logo_feed(), feed_dto.get_pubdate_feed(),
                              feed_dto.get_state(), feed_dto.get_link_feed(),
                              feed_dto.get_link_atom_feed(), feed_dto.get_channel_id()))
                    updated = self.cursor.rowcount
                    self.cursor.execute('''
                        DELETE FROM tbl_feed_health
                        WHERE link_atom_feed = ? AND channel_id = ?
                        ''', (feed_dto.get_link_atom_feed(), feed_dto.get_channel_id()))
                    logger.info("Inactive feed record updated in 'tbl_feed'.")
                    return "ok" if updated > 0 else "error"

                self.cursor.execute('''
                    INSERT INTO tbl_feed (link_feed, link_atom_feed, title_feed, description_feed, logo_feed, pubdate_feed, channel_id, is_active, created_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                    ''', (feed_dto.get_link_feed(), feed_dto.get_link_atom_feed(), feed_dto.get_title_feed(),
                          feed_dto.get_description_feed(), feed_dto.get_logo_feed(), feed_dto.get_pubdate_feed(),
                          feed_dto.get_channel_id(), feed_dto.get_state(), feed_dto.get_created_time()))
                self.connection.commit()
                logger.info(f"Data inserted into 'tbl_feed' successfully.")
                return "ok"
        except sqlite3.IntegrityError as e:
            logger.error(f"Feed with link_atom_feed={feed_dto.get_link_atom_feed()} and link_feed={feed_dto.get_link_feed()} already exists in 'tbl_feed'")
            return "exists"
        except sqlite3.Error as e:
            logger.error(f"Error inserting data into 'tbl_feed': {e}")
            return "error"
        finally:
            self.close_connection()
            
    def delete_feed_by_link_atom_feed_and_channel_id(self, link_atom_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_feed SET is_active = 0
                WHERE link_atom_feed = ? and channel_id = ? AND is_active = 1
                ''', (link_atom_feed,channel_id))
                self.cursor.execute(
                    "DELETE FROM tbl_feed_health WHERE link_atom_feed = ? AND channel_id = ?",
                    (link_atom_feed, channel_id),
                )
                self.connection.commit()
                logger.info(f"Data deleted from 'tbl_feed' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_feed': {e}")
            return False
        finally:
            self.close_connection()

    def clear_reactivation_flag(self, link_atom_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                UPDATE tbl_feed
                SET send_latest_on_reactivation = 0
                WHERE link_atom_feed = ? AND channel_id = ?
                    AND is_active = 1 AND send_latest_on_reactivation = 1
            """, (link_atom_feed, channel_id))
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error("Error clearing reactivation flag for feed %s: %s", link_atom_feed, e)
            return False
        finally:
            self.close_connection()
            
    def delete_feed_by_link_feed_and_channel_id(self, link_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_feed SET is_active = 0
                WHERE link_feed = ? and channel_id = ? AND is_active = 1
                ''', (link_feed,channel_id))
                self.cursor.execute('''
                    DELETE FROM tbl_feed_health
                    WHERE channel_id = ? AND link_atom_feed IN (
                        SELECT link_atom_feed FROM tbl_feed WHERE link_feed = ? AND channel_id = ?
                    )
                    ''', (channel_id, link_feed, channel_id))
                self.connection.commit()
                logger.info(f"Data deleted from 'tbl_feed' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_feed': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_feed_by_channel_id(self, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_feed SET is_active = 0
                WHERE channel_id = ? AND is_active = 1
                ''', (channel_id,))
                self.cursor.execute(
                    "DELETE FROM tbl_feed_health WHERE channel_id = ?",
                    (channel_id,),
                )
                self.connection.commit()
                logger.info(f"Data deleted from 'tbl_feed' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_feed': {e}")
            return False
        finally:
            self.close_connection()
        
    def delete_all_feed(self) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_feed SET is_active = 0
                WHERE is_active = 1
                ''')
                self.cursor.execute("DELETE FROM tbl_feed_health")
                self.connection.commit()
                logger.info(f"All data deleted into 'tbl_feed' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data into 'tbl_feed': {e}")
            return False
        finally:
            self.close_connection()

    def record_feed_failure(
        self, link_atom_feed: str, channel_id: str, error: str
    ) -> Tuple[float, str, bool]:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                    INSERT INTO tbl_feed_health (
                        link_atom_feed, channel_id, failure_since, last_error
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(link_atom_feed, channel_id) DO UPDATE SET
                        last_error = excluded.last_error
                    ''', (link_atom_feed, channel_id, time.time(), error[:500]))
                self.cursor.execute('''
                    SELECT failure_since, last_error, alert_sent
                    FROM tbl_feed_health
                    WHERE link_atom_feed = ? AND channel_id = ?
                    ''', (link_atom_feed, channel_id))
                row = self.cursor.fetchone()
                if row is None:
                    raise sqlite3.DatabaseError("Feed health state was not saved")
                return float(row[0]), str(row[1]), bool(row[2])
        except sqlite3.Error:
            logger.exception("Could not record feed failure for %s", link_atom_feed)
            raise
        finally:
            self.close_connection()

    def mark_feed_failure_alerted(self, link_atom_feed: str, channel_id: str) -> None:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                    UPDATE tbl_feed_health SET alert_sent = 1
                    WHERE link_atom_feed = ? AND channel_id = ?
                    ''', (link_atom_feed, channel_id))
        except sqlite3.Error:
            logger.exception("Could not mark feed failure alert for %s", link_atom_feed)
            raise
        finally:
            self.close_connection()

    def clear_feed_failure(self, link_atom_feed: str, channel_id: str) -> None:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                    DELETE FROM tbl_feed_health
                    WHERE link_atom_feed = ? AND channel_id = ?
                    ''', (link_atom_feed, channel_id))
        except sqlite3.Error:
            logger.exception("Could not clear feed failure for %s", link_atom_feed)
            raise
        finally:
            self.close_connection()
            
    def update_feed_by_link_atom_feed_and_channel_id(self, link_atom_feed: str, channel_id: str, feed_dto: FeedDTO) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_feed SET link_feed = ?, link_atom_feed = ?, title_feed = ?, description_feed = ?, logo_feed = ?, pubdate_feed = ?
                WHERE link_atom_feed = ? and channel_id = ? AND is_active = 1
                ''', (feed_dto.get_link_feed(), feed_dto.get_link_atom_feed(), feed_dto.get_title_feed(), 
                      feed_dto.get_description_feed(), feed_dto.get_logo_feed(), feed_dto.get_pubdate_feed(), link_atom_feed, channel_id))
                self.cursor.execute(
                    "DELETE FROM tbl_feed_health WHERE link_atom_feed = ? AND channel_id = ?",
                    (link_atom_feed, channel_id),
                )
                self.connection.commit()
                logger.info(f"Data updated in 'tbl_feed' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error updating data in 'tbl_feed': {e}")
            return False
        finally:
            self.close_connection()
            
    def get_feed_by_link_atom_feed_and_channel_id(self, link_atom_feed: str, channel_id: str) -> Optional[FeedDTO]:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                SELECT * FROM tbl_feed WHERE link_atom_feed = ? and channel_id = ? AND is_active = 1
                ''', (link_atom_feed, channel_id))
                row = self.cursor.fetchone()
                if row:
                    return _row_to_feed(row)
                return None
        except sqlite3.Error as e:
            logger.error(f"Error fetching data from 'tbl_feed': {e}")
            return None
        finally:
            self.close_connection()
        
    def get_all_feed(self) -> List[FeedDTO]:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                SELECT * FROM tbl_feed WHERE is_active = 1
                ''')
                rows = self.cursor.fetchall()
                if rows:
                    return [_row_to_feed(row) for row in rows]
                else:
                    return []
        except sqlite3.Error as e:
            logger.error(f"Error fetching all data from 'tbl_feed': {e}")
            return []
        finally:
            self.close_connection()

    def get_all_feed_by_channel_id(self, channel_id: str) -> List[FeedDTO]:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                SELECT * FROM tbl_feed WHERE channel_id =? AND is_active = 1
                ''', (channel_id,))
                rows = self.cursor.fetchall()
                if rows:
                    return [_row_to_feed(row) for row in rows]
                else:
                    return []
        except sqlite3.Error as e:
            logger.error(f"Error fetching all data from 'tbl_feed': {e}")
            return []
        finally:
            self.close_connection()

    def mark_feed_sent(self, link_atom_feed: str, channel_id: str) -> bool:
        """Record a delivery: starts the update-interval clock on the first one."""
        self.open_connection()
        try:
            now = time.time()
            self.cursor.execute(
                "UPDATE tbl_feed SET first_sent_time = COALESCE(first_sent_time, ?), "
                "last_fetch_time = ? WHERE link_atom_feed = ? AND channel_id = ? AND is_active = 1",
                (now, now, link_atom_feed, channel_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error("Error marking feed %s as sent: %s", link_atom_feed, e)
            return False
        finally:
            self.close_connection()

    def touch_feed_fetch(self, link_atom_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_feed SET last_fetch_time = ? "
                "WHERE link_atom_feed = ? AND channel_id = ? AND is_active = 1",
                (time.time(), link_atom_feed, channel_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error("Error updating fetch time of feed %s: %s", link_atom_feed, e)
            return False
        finally:
            self.close_connection()

    def get_usage_by_owner(self, discord_id: str) -> Tuple[int, int]:
        """(servers with active feeds, active feeds) in servers owned by the user."""
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT COUNT(DISTINCT s.server_id), COUNT(*) FROM tbl_feed f "
                "JOIN tbl_channel c ON c.channel_id = f.channel_id AND c.is_active = 1 "
                "JOIN tbl_server s ON s.server_id = c.server_id AND s.is_active = 1 "
                "WHERE f.is_active = 1 AND s.owner_discord_id = ?",
                (discord_id,),
            )
            row = self.cursor.fetchone()
            return int(row[0]), int(row[1])
        except sqlite3.Error as e:
            logger.error("Error counting usage for %s: %s", discord_id, e)
            return 0, 0
        finally:
            self.close_connection()

    def count_active_feeds_in_server(self, server_id: str) -> int:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT COUNT(*) FROM tbl_feed f "
                "JOIN tbl_channel c ON c.channel_id = f.channel_id AND c.is_active = 1 "
                "WHERE f.is_active = 1 AND c.server_id = ?",
                (server_id,),
            )
            return int(self.cursor.fetchone()[0])
        except sqlite3.Error as e:
            logger.error("Error counting feeds of server %s: %s", server_id, e)
            return 0
        finally:
            self.close_connection()
