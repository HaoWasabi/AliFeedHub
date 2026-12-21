from typing import Optional

from bll.singleton import Singleton
from dal.user_dal import UserDAL
from dto.user_dto import UserDTO


class UserBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__user_dal = UserDAL()
            self._initialized = True

    def save_user(self, user: UserDTO) -> bool:
        return self.__user_dal.save_user(user)

    def record_login(self, discord_id: str) -> bool:
        return self.__user_dal.record_login(discord_id)

    def get_user(self, discord_id: str) -> Optional[UserDTO]:
        return self.__user_dal.get_user(discord_id)

    def get_all_users(self) -> list[UserDTO]:
        return self.__user_dal.get_all_users()

    def set_active(self, discord_id: str, is_active: bool) -> bool:
        return self.__user_dal.set_active(discord_id, is_active)

    def get_login_history(self, discord_id: str, limit: int = 10) -> list:
        return self.__user_dal.get_login_history(discord_id, limit)
