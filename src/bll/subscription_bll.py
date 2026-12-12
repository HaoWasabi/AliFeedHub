from typing import Optional

from bll.singleton import Singleton
from dal.subscription_dal import SubscriptionDAL
from dto.subscription_dto import SubscriptionDTO


class SubscriptionBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__subscription_dal = SubscriptionDAL()
            self._initialized = True

    def ensure_free_plan(self, discord_id: str) -> bool:
        return self.__subscription_dal.ensure_free_plan(discord_id)

    def request_pro_plan(self, discord_id: str) -> bool:
        return self.__subscription_dal.request_pro_plan(discord_id)

    def get_subscription(self, discord_id: str) -> Optional[SubscriptionDTO]:
        return self.__subscription_dal.get_subscription(discord_id)
