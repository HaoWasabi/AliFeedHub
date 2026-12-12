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

    def get_all_entry(self) -> List[EntryDTO]:
        return self.__entryDAL.get_all_entry()

    def get_recent_entries_by_channel_ids(
        self, channel_ids: List[str], limit: int = 8
    ) -> List[EntryDTO]:
        return self.__entryDAL.get_recent_entries_by_channel_ids(channel_ids, limit)
