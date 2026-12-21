from typing import Optional

from bll.singleton import Singleton
from dal.promotion_dal import PromotionDAL
from dto.promotion_dto import PromotionDTO


class PromotionBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__dal = PromotionDAL()
            self._initialized = True

    def get_all_promotions(self) -> list[PromotionDTO]:
        return self.__dal.get_all_promotions()

    def get_promotion(self, code: str) -> Optional[PromotionDTO]:
        return self.__dal.get_promotion(code)

    def insert_promotion(self, promo: PromotionDTO) -> bool:
        return self.__dal.insert_promotion(promo)

    def update_promotion(self, promo: PromotionDTO) -> bool:
        return self.__dal.update_promotion(promo)

    def set_active(self, code: str, is_active: bool) -> bool:
        return self.__dal.set_active(code, is_active)
