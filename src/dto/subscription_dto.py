from datetime import datetime
from typing import Optional


class SubscriptionDTO:
    def __init__(
        self,
        discord_id: str,
        plan_code: str = "free",
        status: str = "active",
        created_time: Optional[datetime] = None,
    ):
        self.__discord_id = discord_id
        self.__plan_code = plan_code
        self.__status = status
        self.__created_time = created_time

    def get_discord_id(self) -> str:
        return self.__discord_id

    def get_plan_code(self) -> str:
        return self.__plan_code

    def get_status(self) -> str:
        return self.__status

    def get_created_time(self) -> Optional[datetime]:
        return self.__created_time
