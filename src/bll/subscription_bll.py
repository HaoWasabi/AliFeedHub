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

    def request_plan(self, discord_id: str, plan_code: str) -> bool:
        return self.__subscription_dal.request_plan(discord_id, plan_code)

    def resolve_request(self, discord_id: str, approve: bool) -> bool:
        return self.__subscription_dal.resolve_request(discord_id, approve)

    def get_subscription(self, discord_id: str) -> Optional[SubscriptionDTO]:
        return self.__subscription_dal.get_subscription(discord_id)

    def get_all_subscriptions(self) -> dict:
        return self.__subscription_dal.get_all_subscriptions()

    def set_status(self, discord_id: str, plan_code: str, status: str) -> bool:
        return self.__subscription_dal.set_status(discord_id, plan_code, status)
