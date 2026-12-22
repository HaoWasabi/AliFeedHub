from datetime import datetime
from types import NotImplementedType
from typing import Optional

class FeedDTO:
    def __init__(self, link_feed: str, link_atom_feed: str, title_feed: str, description_feed: str, logo_feed: str, pubDate_feed: datetime, channel_id: Optional[str]=None, is_active: int = 1, created_time: Optional[datetime] = None, send_latest_on_reactivation: bool = False, first_sent_time: Optional[float] = None, last_fetch_time: Optional[float] = None):
        self.__link_feed = link_feed
        self.__link_atom_feed = link_atom_feed
        self.__title_feed = title_feed
        self.__description_feed = description_feed
        self.__logo_feed = logo_feed
        self.__pubdate_feed = pubDate_feed
        self.__channel_id = channel_id
        self.__is_active = int(is_active)
        self.__created_time = created_time
        self.__send_latest_on_reactivation = bool(send_latest_on_reactivation)
        self.__first_sent_time = first_sent_time
        self.__last_fetch_time = last_fetch_time

    def __str__(self) -> str:
        return f"FeedDTO(link_feed={self.__link_feed}, link_atom_feed={self.__link_atom_feed}, title_feed={self.__title_feed}, description_feed={self.__description_feed}, logo_feed={self.__logo_feed}, pubdate_feed={self.__pubdate_feed}, channel_id={self.__channel_id}, is_active={self.__is_active}, created_time={self.__created_time}, send_latest_on_reactivation={self.__send_latest_on_reactivation})"

    def __eq__(self, other: object) -> bool | NotImplementedType:
        if not isinstance(other, FeedDTO):
            return NotImplementedType
        return self.__link_feed == other.__link_feed and self.__link_atom_feed == other.__link_atom_feed and self.__title_feed == other.__title_feed and self.__description_feed == other.__description_feed \
            and self.__logo_feed == other.__logo_feed and self.__pubdate_feed == other.__pubdate_feed and self.__channel_id == other.__channel_id \
            and self.__is_active == other.__is_active and self.__created_time == other.__created_time \
            and self.__send_latest_on_reactivation == other.__send_latest_on_reactivation
    
    def set_link_feed(self, link_feed: str) -> None:
        self.__link_feed = link_feed
    
    def set_link_atom_feed(self, link_atom_feed: str) -> None:
        self.__link_atom_feed = link_atom_feed
        
    def set_title_feed(self, title_feed: str) -> None:
        self.__title_feed = title_feed
    
    def set_description_feed(self, description_feed: str) -> None:
        self.__description_feed = description_feed
    
    def set_logo_feed(self, logo_feed: str) -> None:
        self.__logo_feed = logo_feed
    
    def set_pubdate_feed(self, pubdate_feed: datetime) -> None:
        self.__pubdate_feed = pubdate_feed
    
    def set_channel_id(self, channel_id: str) -> None:
        self.__channel_id = channel_id

    def set_state(self, is_active: int) -> None:
        self.__is_active = int(is_active)

    def set_created_time(self, created_time: datetime) -> None:
        self.__created_time = created_time

    def set_send_latest_on_reactivation(self, value: bool) -> None:
        self.__send_latest_on_reactivation = bool(value)
        
    def get_link_feed(self) -> str:
        return self.__link_feed
    
    def get_link_atom_feed(self) -> str:
        return self.__link_atom_feed
    
    def get_title_feed(self) -> str:
        return self.__title_feed
    
    def get_description_feed(self) -> str:
        return self.__description_feed
    
    def get_logo_feed(self) -> str:
        return self.__logo_feed
    
    def get_pubdate_feed(self) -> datetime:
        return self.__pubdate_feed
    
    def get_channel_id(self) -> str:
        return self.__channel_id

    def get_state(self) -> int:
        return self.__is_active

    def get_created_time(self) -> Optional[datetime]:
        return self.__created_time

    def get_send_latest_on_reactivation(self) -> bool:
        return self.__send_latest_on_reactivation
    def get_first_sent_time(self) -> Optional[float]:
        return self.__first_sent_time
    def get_last_fetch_time(self) -> Optional[float]:
        return self.__last_fetch_time
