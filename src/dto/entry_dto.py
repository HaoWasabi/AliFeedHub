from datetime import datetime
from types import NotImplementedType
from typing import Optional

class EntryDTO:
    def __init__(self, link_entry: str, link_feed: str, link_atom_feed: str, title_entry: str, description_entry: str, image_entry: str, pubdate_entry: datetime, channel_id: Optional[str]=None, created_time: Optional[datetime] = None, entry_key: Optional[str] = None, delivery_status: str = "pending"):
        self.__link_entry = link_entry
        self.__link_feed = link_feed
        self.__link_atom_feed = link_atom_feed
        self.__title_entry = title_entry
        self.__description_entry = description_entry
        self.__image_entry = image_entry
        self.__pubdate_entry = pubdate_entry
        self.__channel_id = channel_id
        self.__created_time = created_time
        self.__entry_key = entry_key or link_entry
        self.__delivery_status = delivery_status
        
    def __str__(self) -> str:
        return f"EntryDTO(link_entry={self.__link_entry}, link_feed={self.__link_feed}, link_atom_feed={self.__link_atom_feed}, title_entry={self.__title_entry}, description_entry={self.__description_entry}, image_entry={self.__image_entry}, pubdate_entry={self.__pubdate_entry}, channel_id={self.__channel_id}, created_time={self.__created_time}, entry_key={self.__entry_key}, delivery_status={self.__delivery_status})"
        
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EntryDTO):
            return NotImplementedType
        
        return self.__link_entry == other.__link_entry and \
            self.__title_entry == other.__title_entry and \
            self.__description_entry == other.__description_entry and \
            self.__image_entry == other.__image_entry and \
            self.__pubdate_entry == other.__pubdate_entry and \
            self.__link_feed == other.__link_feed and \
            self.__channel_id == other.__channel_id and \
            self.__created_time == other.__created_time and \
            self.__link_atom_feed == other.__link_atom_feed and \
            self.__entry_key == other.__entry_key and \
            self.__delivery_status == other.__delivery_status
        
    def set_link_entry(self, link_entry: str) -> None:
        self.__link_entry = link_entry
        
    def set_link_feed(self, link_feed: str) -> None:
        self.__link_feed = link_feed
        
        
    def set_link_atom_entry(self, link_atom_feed: str) -> None:
        self.__link_atom_feed = link_atom_feed
        
    def set_title_entry(self, title_entry: str) -> None:
        self.__title_entry = title_entry
    
    def set_description_entry(self, description_entry: str) -> None:
        self.__description_entry = description_entry
    
    def set_image_entry(self, image_entry: str) -> None:
        self.__image_entry = image_entry
    
    def set_pubdate_entry(self, pubdate_entry: datetime) -> None:
        self.__pubdate_entry = pubdate_entry
        
    def set_channel_id(self, channel_id: str) -> None:
        self.__channel_id = channel_id

    def set_created_time(self, created_time: datetime) -> None:
        self.__created_time = created_time

    def set_entry_key(self, entry_key: str) -> None:
        self.__entry_key = entry_key

    def set_delivery_status(self, delivery_status: str) -> None:
        self.__delivery_status = delivery_status
        
    def get_link_entry(self) -> str:
        return self.__link_entry
    
    def get_link_feed(self) -> str:
        return self.__link_feed
    
    def get_link_atom_feed(self) -> str:
        return self.__link_atom_feed
    
    def get_title_entry(self) -> str:
        return self.__title_entry
    
    def get_description_entry(self) -> str:
        return self.__description_entry
    
    def get_image_entry(self) -> str:
        return self.__image_entry
    
    def get_pubdate_entry(self) -> datetime:
        return self.__pubdate_entry
    
    def get_channel_id(self) -> Optional[str]:
        return self.__channel_id

    def get_created_time(self) -> Optional[datetime]:
        return self.__created_time

    def get_entry_key(self) -> str:
        return self.__entry_key

    def get_delivery_status(self) -> str:
        return self.__delivery_status
    