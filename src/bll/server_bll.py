from bll.singleton import Singleton
from dto.server_dto import ServerDTO
from dal.server_dal import ServerDAL
from typing import Optional
from typing import List

class ServerBLL(Singleton):
    def __init__(self):
        if not hasattr(self, '_initialized'):
            self.__serverDAL = ServerDAL()
            self._initialized = True
        
    def insert_server(self, server_dto: ServerDTO) -> bool:
            return self.__serverDAL.insert_server(server_dto)

            
    def update_server(self, server_dto: ServerDTO) -> bool:
            return self.__serverDAL.update_server(server_dto)

            
    def delete_all_server(self) -> bool:
            return self.__serverDAL.delete_all_server()

            
    def delete_server_by_server_id(self, server_id: str) -> bool:
            return self.__serverDAL.delete_server_by_server_id(server_id)

            
    def get_server_by_server_id(self, server_id: str) -> Optional[ServerDTO]:
            return self.__serverDAL.get_server_by_server_id(server_id)

    def get_owner(self, server_id: str) -> Optional[str]:
        return self.__serverDAL.get_owner(server_id)

    def set_owner(self, server_id: str, discord_id: str) -> bool:
        return self.__serverDAL.set_owner(server_id, discord_id)

    def get_feed_roles(self, server_id: str) -> List[str]:
        return self.__serverDAL.get_feed_roles(server_id)

    def set_feed_roles(self, server_id: str, role_ids: List[str]) -> bool:
        return self.__serverDAL.set_feed_roles(server_id, role_ids)

    def get_feed_users(self, server_id: str) -> List[str]:
        return self.__serverDAL.get_feed_users(server_id)

    def set_feed_access(self, server_id: str, role_ids: List[str], user_ids: List[str]) -> bool:
        return self.__serverDAL.set_feed_access(server_id, role_ids, user_ids)

    def get_all_server(self) -> List[ServerDTO]:
            return self.__serverDAL.get_all_server()

            