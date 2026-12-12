from datetime import datetime
from typing import Optional


class UserDTO:
    def __init__(
        self,
        discord_id: str,
        username: str,
        global_name: Optional[str] = None,
        avatar_url: Optional[str] = None,
        created_time: Optional[datetime] = None,
    ):
        self.__discord_id = discord_id
        self.__username = username
        self.__global_name = global_name
        self.__avatar_url = avatar_url
        self.__created_time = created_time

    def get_discord_id(self) -> str:
        return self.__discord_id

    def get_username(self) -> str:
        return self.__username

    def get_global_name(self) -> Optional[str]:
        return self.__global_name

    def get_avatar_url(self) -> Optional[str]:
        return self.__avatar_url

    def get_created_time(self) -> Optional[datetime]:
        return self.__created_time
