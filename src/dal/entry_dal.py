import sqlite3
from typing import Optional, List
from dto.entry_dto import EntryDTO
from .base_dal import BaseDAL, logger

class EntryDAL(BaseDAL):
    def __init__(self):
        super().__init__()

    def _create_entry_table(self):
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS tbl_entry(
                link_entry TEXT,
                link_feed TEXT,
                link_atom_feed TEXT,
                title_entry TEXT,
                description_entry TEXT,
                image_entry TEXT,
                pubdate_entry DATETIME,
                channel_id TEXT,
                created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                entry_key TEXT NOT NULL,
                delivery_status TEXT NOT NULL DEFAULT 'sent',
                PRIMARY KEY (entry_key, channel_id),
                FOREIGN KEY (link_feed) REFERENCES tbl_feed(link_feed),
                FOREIGN KEY (link_atom_feed) REFERENCES tbl_feed(link_atom_feed),
                FOREIGN KEY (channel_id) REFERENCES tbl_feed(channel_id)
            )
        ''')

    def create_table(self):
        self.open_connection()
        try:
            self._create_entry_table()
            self.cursor.execute("PRAGMA table_info(tbl_entry)")
            columns = {column[1] for column in self.cursor.fetchall()}
            if "created_time" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_entry ADD COLUMN created_time TIMESTAMP"
                )
                self.cursor.execute(
                    "UPDATE tbl_entry SET created_time = CURRENT_TIMESTAMP WHERE created_time IS NULL"
                )
            if "entry_key" not in columns:
                status_column = (
                    "delivery_status" if "delivery_status" in columns else "'sent'"
                )
                self.cursor.execute("ALTER TABLE tbl_entry RENAME TO tbl_entry_legacy")
                self._create_entry_table()
                self.cursor.execute(f'''
                    INSERT INTO tbl_entry (
                        link_entry, link_feed, link_atom_feed, title_entry,
                        description_entry, image_entry, pubdate_entry, channel_id,
                        created_time, entry_key, delivery_status
                    )
                    SELECT link_entry, link_feed, link_atom_feed, title_entry,
                        description_entry, image_entry, pubdate_entry, channel_id,
                        created_time,
                        COALESCE(NULLIF(link_entry, ''), 'legacy:' || rowid),
                        {status_column}
                    FROM tbl_entry_legacy
                ''')
                self.cursor.execute("DROP TABLE tbl_entry_legacy")
            elif "delivery_status" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_entry ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'sent'"
                )
            self.cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_tbl_entry_feed_channel
                ON tbl_entry (link_atom_feed, channel_id)
            ''')
            self.connection.commit()
            logger.info("Table 'tbl_entry' created successfully.")
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_entry': {e}")
            raise
        finally:
            self.close_connection()


    def insert_entry(self, entry_dto: EntryDTO) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                INSERT INTO tbl_entry (
                    link_entry, link_feed, link_atom_feed, title_entry,
                    description_entry, image_entry, pubdate_entry, channel_id,
                    created_time, entry_key, delivery_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP), ?, 'pending')
                ''', (
                    entry_dto.get_link_entry(), entry_dto.get_link_feed(),
                    entry_dto.get_link_atom_feed(), entry_dto.get_title_entry(),
                    entry_dto.get_description_entry(), entry_dto.get_image_entry(),
                    entry_dto.get_pubdate_entry(), entry_dto.get_channel_id(),
                    entry_dto.get_created_time(), entry_dto.get_entry_key(),
                ))
                self.connection.commit()
                logger.info("Data inserted into 'tbl_entry' successfully.")
                return True
        except sqlite3.IntegrityError as e:
            logger.info(
                "Entry %s is already tracked in channel %s",
                entry_dto.get_entry_key(),
                entry_dto.get_channel_id(),
            )
            return False
        except sqlite3.Error as e:
            logger.error(f"Error inserting data into 'tbl_entry': {e}")
            return False
        finally:
            self.close_connection()

    def get_entry_delivery_status(
        self, entry_key: str, link_entry: str, link_atom_feed: str, channel_id: str
    ) -> Optional[str]:
        self.open_connection()
        try:
            self.cursor.execute('''
                SELECT delivery_status FROM tbl_entry
                WHERE link_atom_feed = ? AND channel_id = ?
                    AND (entry_key = ? OR (? != '' AND link_entry = ?))
                ORDER BY CASE WHEN entry_key = ? THEN 0 ELSE 1 END
                LIMIT 1
            ''', (
                link_atom_feed, channel_id, entry_key, link_entry, link_entry,
                entry_key,
            ))
            row = self.cursor.fetchone()
            return str(row[0]) if row else None
        except sqlite3.Error as e:
            logger.error("Could not read delivery status for entry %s: %s", entry_key, e)
            return None
        finally:
            self.close_connection()

    def has_entries_by_feed(self, link_atom_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute('''
                SELECT 1 FROM tbl_entry
                WHERE link_atom_feed = ? AND channel_id = ?
                LIMIT 1
            ''', (link_atom_feed, channel_id))
            return self.cursor.fetchone() is not None
        except sqlite3.Error as e:
            logger.error("Could not check feed entry history for %s: %s", link_atom_feed, e)
            return False
        finally:
            self.close_connection()

    def normalize_entries_feed_link(
        self, parsed_feed_id: str, subscribed_feed_url: str, channel_id: str
    ) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute("""
                    UPDATE tbl_entry
                    SET link_atom_feed = ?
                    WHERE link_atom_feed = ? AND channel_id = ?
                """, (subscribed_feed_url, parsed_feed_id, channel_id))
            return True
        except sqlite3.Error as e:
            logger.error(
                "Could not normalize entry feed ID %s for channel %s: %s",
                parsed_feed_id,
                channel_id,
                e,
            )
            return False
        finally:
            self.close_connection()

    def mark_entry_sent(self, entry_key: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                    UPDATE tbl_entry SET delivery_status = 'sent'
                    WHERE entry_key = ? AND channel_id = ? AND delivery_status = 'pending'
                ''', (entry_key, channel_id))
                return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error("Could not mark entry %s as sent: %s", entry_key, e)
            return False
        finally:
            self.close_connection()

    def prepare_entry_for_redelivery(
        self, entry_dto: EntryDTO, channel_id: str
    ) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("""
                UPDATE tbl_entry
                SET link_entry = ?, link_feed = ?, link_atom_feed = ?,
                    title_entry = ?, description_entry = ?, image_entry = ?,
                    pubdate_entry = ?, created_time = CURRENT_TIMESTAMP,
                    delivery_status = 'pending'
                WHERE entry_key = ? AND channel_id = ?
                    AND delivery_status = 'sent'
            """, (
                entry_dto.get_link_entry(),
                entry_dto.get_link_feed(),
                entry_dto.get_link_atom_feed(),
                entry_dto.get_title_entry(),
                entry_dto.get_description_entry(),
                entry_dto.get_image_entry(),
                entry_dto.get_pubdate_entry(),
                entry_dto.get_entry_key(),
                channel_id,
            ))
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(
                "Could not prepare entry %s for redelivery: %s",
                entry_dto.get_entry_key(),
                e,
            )
            return False
        finally:
            self.close_connection()


    def delete_entry_by_link_entry_and_channel_id(self, entry_link: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                DELETE FROM tbl_entry WHERE link_entry = ? AND channel_id = ?
                ''', (entry_link, channel_id))
                self.connection.commit()
                logger.info("Data deleted from 'tbl_entry' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_entry': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_entry_by_link_atom_and_channel_id(self, link_atom_feed: str, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                DELETE FROM tbl_entry WHERE link_atom_feed = ? AND channel_id = ?
                ''', (link_atom_feed, channel_id))
                self.connection.commit()
                logger.info("Data deleted from 'tbl_entry' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_entry': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_entry_by_channel_id(self, channel_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                DELETE FROM tbl_entry WHERE channel_id = ?
                ''', (channel_id,))
                self.connection.commit()
                logger.info("Data deleted from 'tbl_entry' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_entry': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_all_entry(self) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                DELETE FROM tbl_entry
                ''')
                self.connection.commit()
                logger.info("All data deleted from 'tbl_entry' successfully.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting all data from 'tbl_entry': {e}")
            return False
        self.close_connection()

    def get_entry_by_link_entry_and_channel_id(self, entry_link: str, channel_id: str) -> Optional[EntryDTO]:
        self.open_connection()
        try:
            self.cursor.execute('''
            SELECT * FROM tbl_entry WHERE link_entry = ? AND channel_id = ?
            ''', (entry_link, channel_id))
            row = self.cursor.fetchone()
            if row:
                return EntryDTO(
                    row[0], row[1], row[2], row[3], row[4], row[5], row[6],
                    row[7], row[8], row[9], row[10],
                )
            else:
                return None
        except sqlite3.Error as e:
            logger.error(f"Error fetching data from 'tbl_entry': {e}")
            return None
        finally:
            self.close_connection()

    def get_entry_by_entry_key_and_channel_id(
        self, entry_key: str, channel_id: str
    ) -> Optional[EntryDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT * FROM tbl_entry
                WHERE entry_key = ? AND channel_id = ?
            """, (entry_key, channel_id))
            row = self.cursor.fetchone()
            return EntryDTO(
                row[0], row[1], row[2], row[3], row[4], row[5],
                row[6], row[7], row[8], row[9], row[10],
            ) if row else None
        except sqlite3.Error as e:
            logger.error("Error fetching entry %s: %s", entry_key, e)
            return None
        finally:
            self.close_connection()

    def get_entries_by_feed_and_channel_id(
        self, link_atom_feed: str, channel_id: str
    ) -> List[EntryDTO]:
        self.open_connection()
        try:
            self.cursor.execute("""
                SELECT * FROM tbl_entry
                WHERE link_atom_feed = ? AND channel_id = ?
                    AND delivery_status = 'sent'
                ORDER BY created_time DESC, rowid DESC
            """, (link_atom_feed, channel_id))
            rows = self.cursor.fetchall()
            return [
                EntryDTO(
                    row[0], row[1], row[2], row[3], row[4], row[5],
                    row[6], row[7], row[8], row[9], row[10],
                )
                for row in rows
            ]
        except sqlite3.Error as e:
            logger.error("Error fetching entries for feed %s: %s", link_atom_feed, e)
            return []
        finally:
            self.close_connection()


    def get_all_entry(self) -> List[EntryDTO]:
        self.open_connection()
        try:
            self.cursor.execute('''
            SELECT * FROM tbl_entry
            ''')
            rows = self.cursor.fetchall()
            if rows:
                return [
                    EntryDTO(
                        row[0], row[1], row[2], row[3], row[4], row[5],
                        row[6], row[7], row[8], row[9], row[10],
                    )
                    for row in rows
                ]
            else:
                return []
        except sqlite3.Error as e:
            logger.error(f"Error fetching all data from 'tbl_entry': {e}")
            return []
        finally:
            self.close_connection()

    def get_recent_entries_by_channel_ids(
        self, channel_ids: List[str], limit: int = 5
    ) -> List[EntryDTO]:
        if not channel_ids:
            return []
        self.open_connection()
        try:
            placeholders = ",".join("?" for _ in channel_ids)
            self.cursor.execute(f"""
                SELECT * FROM tbl_entry
                WHERE channel_id IN ({placeholders})
                ORDER BY created_time DESC
                LIMIT ?
            """, (*channel_ids, limit))
            rows = self.cursor.fetchall()
            return [
                EntryDTO(
                    row[0], row[1], row[2], row[3], row[4], row[5],
                    row[6], row[7], row[8], row[9], row[10],
                )
                for row in rows
            ]
        except sqlite3.Error as e:
            logger.error(f"Error fetching recent entries from 'tbl_entry': {e}")
            return []
        finally:
            self.close_connection()