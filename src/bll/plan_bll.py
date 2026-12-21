from typing import Optional

from bll.singleton import Singleton
from dal.plan_dal import PlanDAL
from dto.plan_dto import PlanDTO


class PlanBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__dal = PlanDAL()
            self._initialized = True

    def get_all_plans(self) -> list[PlanDTO]:
        return self.__dal.get_all_plans()

    def get_plan(self, plan_code: str) -> Optional[PlanDTO]:
        return self.__dal.get_plan(plan_code)

    def insert_plan(self, plan: PlanDTO) -> bool:
        return self.__dal.insert_plan(plan)

    def update_plan(self, plan: PlanDTO) -> bool:
        return self.__dal.update_plan(plan)

    def set_active(self, plan_code: str, is_active: bool) -> bool:
        return self.__dal.set_active(plan_code, is_active)

    def count_subscribers(self, plan_code: str) -> int:
        return self.__dal.count_subscribers(plan_code)
