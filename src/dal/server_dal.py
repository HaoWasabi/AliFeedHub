import sqlite3
from typing import Optional, List
from dto.server_dto import ServerDTO
from .base_dal import BaseDAL, logger

class ServerDAL(BaseDAL):
    def __init__(self):
        super().__init__()
        
    def create_table(self):
        self.open_connection()
        try:
            self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS tbl_server(
                server_id TEXT PRIMARY KEY,
                server_name TEXT,
                hex_color TEXT,
                is_active INTEGER DEFAULT 1,
                created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            ''')
            self.cursor.execute("PRAGMA table_info(tbl_server)")
            columns = {column[1]: column for column in self.cursor.fetchall()}
            active_column = columns.get("is_active")
            if active_column is None:
                self.cursor.execute(
                    "ALTER TABLE tbl_server ADD COLUMN is_active INTEGER DEFAULT 1"
                )
            if "created_time" not in columns:
                self.cursor.execute(
                    "ALTER TABLE tbl_server ADD COLUMN created_time TIMESTAMP"
                )
                self.cursor.execute(
                    "UPDATE tbl_server SET created_time = CURRENT_TIMESTAMP WHERE created_time IS NULL"
                )
            if active_column is not None and active_column[2].upper() != "INTEGER":
                self.cursor.execute("PRAGMA foreign_keys = OFF")
                self.cursor.execute("""
                    CREATE TABLE tbl_server_new(
                        server_id TEXT PRIMARY KEY,
                        server_name TEXT,
                        hex_color TEXT,
                        is_active INTEGER DEFAULT 1,
                        created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                self.cursor.execute("""
                    INSERT INTO tbl_server_new (server_id, server_name, hex_color, is_active, created_time)
                    SELECT server_id, server_name, hex_color, is_active, created_time
                    FROM tbl_server
                """)
                self.cursor.execute("DROP TABLE tbl_server")
                self.cursor.execute(
                    "ALTER TABLE tbl_server_new RENAME TO tbl_server"
                )
            self.cursor.execute("PRAGMA table_info(tbl_server)")
            if "owner_discord_id" not in {c[1] for c in self.cursor.fetchall()}:
                # User whose plan limits apply to this server's feeds.
                self.cursor.execute(
                    "ALTER TABLE tbl_server ADD COLUMN owner_discord_id TEXT"
                )
            self.connection.commit()
            logger.info(f"Table 'tbl_server' created successfully.")
        except sqlite3.Error as e:
            logger.error(f"Error creating table 'tbl_server': {e}")
            raise
        finally:
            self.close_connection()
            
    def insert_server(self, server_dto: ServerDTO) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                    INSERT INTO tbl_server (server_id, server_name, hex_color, created_time)
                    VALUES (?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                    ''', (server_dto.get_server_id(), server_dto.get_server_name(), server_dto.get_hex_color(), server_dto.get_created_time()))
                self.connection.commit()
                logger.info(f"Data inserted successfully into 'tbl_server'.")
                return True
        except sqlite3.IntegrityError as e:
            logger.error(f"Server with server_id={server_dto.get_server_id()} already exists in 'tbl_server'")
            return False
        except sqlite3.Error as e:
            logger.error(f"Error inserting data into 'tbl_server': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_server_by_server_id(self, server_id: str) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_server
                SET is_active = 0
                WHERE server_id = ?
                ''', (server_id,))
                self.connection.commit()
                logger.info(f"Data deleted successfully from 'tbl_server'.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting data from 'tbl_server': {e}")
            return False
        finally:
            self.close_connection()
            
    def delete_all_server(self) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.connection.execute('''
                UPDATE tbl_server
                SET is_active = 0
                ''')
                self.connection.commit()
                logger.info(f"All data deleted successfully from 'tbl_server'.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error deleting all data from 'tbl_server': {e}")
            return False
        finally:
            self.close_connection()
        
    def update_server(self, server_dto: ServerDTO) -> bool:
        self.open_connection()
        try:
            with self.connection:
                self.cursor.execute('''
                UPDATE tbl_server
                SET server_name = ?, hex_color = ?, is_active = ?
                WHERE server_id = ?
                ''', (server_dto.get_server_name(), server_dto.get_hex_color(), server_dto.get_state(), server_dto.get_server_id()))
                self.connection.commit()
                logger.info(f"ALl data updated successfully in 'tbl_server'.")
                return True
        except sqlite3.Error as e:
            logger.error(f"Error updating data by server_id in 'tbl_server': {e}")
            return False
        finally:
            self.close_connection()
            
    def get_server_by_server_id(self, server_id: str) -> Optional[ServerDTO]:
        self.open_connection()
        try:
            self.cursor.execute('''
            SELECT * FROM tbl_server
            WHERE server_id = ?
            ''', (server_id,))
            row = self.cursor.fetchone()
            if row:
                return ServerDTO(row[0], row[1], row[2], int(row[3]), row[4])
            else:
                return None
        except sqlite3.Error as e:
            logger.error(f"Error fetching data by server_id from 'tbl_server': {e}")
            return None
        finally:
            self.close_connection()
        
    def get_owner(self, server_id: str) -> Optional[str]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT owner_discord_id FROM tbl_server WHERE server_id = ?", (server_id,)
            )
            row = self.cursor.fetchone()
            return row[0] if row and row[0] else None
        except sqlite3.Error as e:
            logger.error(f"Error fetching owner of server {server_id}: {e}")
            return None
        finally:
            self.close_connection()

    def set_owner(self, server_id: str, discord_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_server SET owner_discord_id = ? WHERE server_id = ?",
                (discord_id, server_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error setting owner of server {server_id}: {e}")
            return False
        finally:
            self.close_connection()

    def get_all_server(self, ignore_state=False, is_active: int = 1) -> List[ServerDTO]:
        self.open_connection()
        try:
            if ignore_state:
                self.cursor.execute('''
                SELECT * FROM tbl_server
                ''')
            else:
                self.cursor.execute('''
                SELECT * FROM tbl_server
                WHERE is_active = ?
                ''', (is_active,))
            rows = self.cursor.fetchall()
            if rows:
                return [ServerDTO(row[0], row[1], row[2], int(row[3]), row[4]) for row in rows]
            else:
                return []
        except sqlite3.Error as e:
            logger.error(f"Error fetching all data from 'tbl_server': {e}")
            return []
        finally:
            self.close_connection()
    