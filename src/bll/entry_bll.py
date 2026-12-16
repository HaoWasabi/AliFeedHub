from click import prompt
from bll.singleton import Singleton
from dto.entry_dto import EntryDTO
from dal.entry_dal import EntryDAL
from typing import Optional
from typing import List

class EntryBLL(Singleton):
    def __init__(self):
        if not hasattr(self, '_initialized'):
            self.__entryDAL = EntryDAL()
            self._initialized = True

    def insert_entry(self, entry_dto: EntryDTO) -> bool:
        return self.__entryDAL.insert_entry(entry_dto)

    def get_entry_delivery_status(
        self, entry_dto: EntryDTO, channel_id: str
    ) -> Optional[str]:
        return self.__entryDAL.get_entry_delivery_status(
            entry_dto.get_entry_key(),
            entry_dto.get_link_entry(),
            entry_dto.get_link_atom_feed(),
            channel_id,
        )

    def has_entries_by_feed(self, link_atom_feed: str, channel_id: str) -> bool:
        return self.__entryDAL.has_entries_by_feed(link_atom_feed, channel_id)

    def normalize_entries_feed_link(
        self, parsed_feed_id: str, subscribed_feed_url: str, channel_id: str
    ) -> bool:
        return self.__entryDAL.normalize_entries_feed_link(
            parsed_feed_id, subscribed_feed_url, channel_id
        )

    def mark_entry_sent(self, entry_dto: EntryDTO, channel_id: str) -> bool:
        return self.__entryDAL.mark_entry_sent(
            entry_dto.get_entry_key(), channel_id
        )

    def prepare_entry_for_redelivery(
        self, entry_dto: EntryDTO, channel_id: str
    ) -> bool:
        return self.__entryDAL.prepare_entry_for_redelivery(
            entry_dto, channel_id
        )

    def delete_entry_by_link_entry_and_channel_id(self, entry_link: str, channel_id: str) -> bool:
        return self.__entryDAL.delete_entry_by_link_entry_and_channel_id(entry_link, channel_id)

    def delete_entry_by_link_atom_feed_and_channel_id(self, link_atom_feed: str, channel_id: str) -> bool:
        return self.__entryDAL.delete_entry_by_link_atom_and_channel_id(link_atom_feed, channel_id)
    
    def delete_entry_by_channel_id(self, channel_id: str) -> bool:
        return self.__entryDAL.delete_entry_by_channel_id(channel_id)
    
    def delete_all_entry(self) -> bool:
        return self.__entryDAL.delete_all_entry()

    def get_entry_by_link_entry_and_channel_id(self, entry_link: str, channel_id: str) -> Optional[EntryDTO]:
        return self.__entryDAL.get_entry_by_link_entry_and_channel_id(entry_link, channel_id)

    def get_entry_by_entry_key_and_channel_id(
        self, entry_key: str, channel_id: str
    ) -> Optional[EntryDTO]:
        return self.__entryDAL.get_entry_by_entry_key_and_channel_id(
            entry_key, channel_id
        )

    def get_entries_by_feed_and_channel_id(
        self, link_atom_feed: str, channel_id: str
    ) -> List[EntryDTO]:
        return self.__entryDAL.get_entries_by_feed_and_channel_id(
            link_atom_feed, channel_id
        )

    def get_all_entry(self) -> List[EntryDTO]:
        return self.__entryDAL.get_all_entry()

    def get_recent_entries_by_channel_ids(
        self, channel_ids: List[str], limit: int = 5
    ) -> List[EntryDTO]:
        return self.__entryDAL.get_recent_entries_by_channel_ids(channel_ids, limit)
