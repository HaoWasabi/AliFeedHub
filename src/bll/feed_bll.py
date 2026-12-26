from bll.singleton import Singleton
from dto.feed_dto import FeedDTO
from dal.feed_dal import FeedDAL
from typing import List, Optional, Tuple

class FeedBLL(Singleton):
    def __init__(self):
        if not hasattr(self, '_initialized'):
            self.__feedDAL = FeedDAL()
            self._initialized = True

    def insert_feed(self, feed_dto: FeedDTO) -> bool:
        return self.__feedDAL.insert_feed(feed_dto)

    def insert_feed_with_limit(self, feed_dto: FeedDTO, server_id: str, max_feeds: int) -> str:
        """"ok", "exists", "limit" or "error". See FeedDAL.insert_feed_with_limit."""
        return self.__feedDAL.insert_feed_with_limit(feed_dto, server_id, max_feeds)

    def delete_feed_by_link_atom_feed_and_channel_id(self, linkAtom_feed: str, channel_id: str) -> bool:
        return self.__feedDAL.delete_feed_by_link_atom_feed_and_channel_id(linkAtom_feed, channel_id)
    
    def delete_feed_by_link_feed_and_channel_id(self, link_feed: str, channel_id: str) -> bool:
        return self.__feedDAL.delete_feed_by_link_feed_and_channel_id(link_feed, channel_id)
   
    def delete_feed_by_channel_id(self, channel_id: str) -> bool:
        return self.__feedDAL.delete_feed_by_channel_id(channel_id)
    
    def delete_all_feed(self) -> bool:
        return self.__feedDAL.delete_all_feed()

    def update_feed_by_link_atom_feed_and_channel_id(self, linkAtom_feed: str, channel_id: str, feed_dto: FeedDTO) -> bool:
        return self.__feedDAL.update_feed_by_link_atom_feed_and_channel_id(linkAtom_feed, channel_id, feed_dto)

    def get_feed_by_link_atom_feed_and_channel_id(self, linkAtom_feed: str, channel_id: str) -> Optional[FeedDTO]:
        return self.__feedDAL.get_feed_by_link_atom_feed_and_channel_id(linkAtom_feed, channel_id)

    def get_all_feed(self) -> List[FeedDTO]:
        return self.__feedDAL.get_all_feed()
    
    def get_all_feed_by_channel_id(self, channel_id: str) -> List[FeedDTO]:
        return self.__feedDAL.get_all_feed_by_channel_id(channel_id)

    def clear_reactivation_flag(self, link_atom_feed: str, channel_id: str) -> bool:
        return self.__feedDAL.clear_reactivation_flag(link_atom_feed, channel_id)

    def record_feed_failure(self, link_atom_feed: str, channel_id: str, error: str) -> Tuple[float, str, bool]:
        return self.__feedDAL.record_feed_failure(link_atom_feed, channel_id, error)

    def mark_feed_failure_alerted(self, link_atom_feed: str, channel_id: str) -> None:
        self.__feedDAL.mark_feed_failure_alerted(link_atom_feed, channel_id)

    def clear_feed_failure(self, link_atom_feed: str, channel_id: str) -> None:
        self.__feedDAL.clear_feed_failure(link_atom_feed, channel_id)
    def mark_feed_sent(self, link_atom_feed: str, channel_id: str) -> bool:
        return self.__feedDAL.mark_feed_sent(link_atom_feed, channel_id)
    def touch_feed_fetch(self, link_atom_feed: str, channel_id: str) -> bool:
        return self.__feedDAL.touch_feed_fetch(link_atom_feed, channel_id)
    def get_usage_by_owner(self, discord_id: str) -> Tuple[int, int]:
        return self.__feedDAL.get_usage_by_owner(discord_id)
    def count_active_feeds_in_server(self, server_id: str) -> int:
        return self.__feedDAL.count_active_feeds_in_server(server_id)
