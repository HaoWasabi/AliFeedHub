import sqlite3
from typing import Optional, List
from dto.entry_dto import EntryDTO
from .base_dal import BaseDAL, logger

class EntryDAL(BaseDAL):
    def __init__(self):
        super().__init__()

    def create_table(self):
        self.open_connection()
        try:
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
                    PRIMARY KEY (link_entry, channel_id),
                    FOREIGN KEY (link_feed) REFERENCES tbl_feed(link_feed),
                    FOREIGN KEY (link_atom_feed) REFERENCES tbl_feed(link_atom_feed),
                    FOREIGN KEY (channel_id) REFERENCES tbl_feed(channel_id)
                )
            ''')
            self.cursor.execute("PRAGMA table_info(tbl_entry)")
            columns = {column[1] for column in self.cursor.fetchall()}
            if "created_time" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_entry ADD COLUMN created_time TIMESTAMP"
                )
                self.cursor.execute(
                    "UPDATE tbl_entry SET created_time = CURRENT_TIMESTAMP WHERE created_time IS NULL"
                )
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
                INSERT INTO tbl_entry (link_entry, link_feed, link_atom_feed, title_entry, description_entry, image_entry, pubdate_entry, channel_id, created_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                ''', (entry_dto.get_link_entry(), entry_dto.get_link_feed(), entry_dto.get_link_atom_feed(),
                    entry_dto.get_title_entry(), entry_dto.get_description_entry(), entry_dto.get_image_entry(),
                    entry_dto.get_pubdate_entry(), entry_dto.get_channel_id(), entry_dto.get_created_time()))
                self.connection.commit()
                logger.info("Data inserted into 'tbl_entry' successfully.")
                return True
        except sqlite3.IntegrityError as e:
            logger.error(f"Entry with link_entry={entry_dto.get_link_entry()} and channel_id={entry_dto.get_channel_id()} already exists.")
            return False
        except sqlite3.Error as e:
            logger.error(f"Error inserting data into 'tbl_entry': {e}")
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
                return EntryDTO(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7], row[8])
            else:
                return None
        except sqlite3.Error as e:
            logger.error(f"Error fetching data from 'tbl_entry': {e}")
            return None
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
                return [EntryDTO(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7], row[8]) for row in rows]
            else:
                return []
        except sqlite3.Error as e:
            logger.error(f"Error fetching all data from 'tbl_entry': {e}")
            return []
        finally:
            self.close_connection()

    def get_recent_entries_by_channel_ids(
        self, channel_ids: List[str], limit: int = 8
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
                    row[6], row[7], row[8],
                )
                for row in rows
            ]
        except sqlite3.Error as e:
            logger.error(f"Error fetching recent entries from 'tbl_entry': {e}")
            return []
        finally:
            self.close_connection()