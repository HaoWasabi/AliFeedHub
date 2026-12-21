from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional


@dataclass
class PromotionDTO:
    code: str
    name: str
    description: str = ""
    discount_percent: int = 0
    start_date: str = ""
    end_date: str = ""
    is_active: int = 1
    created_time: Optional[datetime] = None

    def period_status(self, today: Optional[str] = None) -> str:
        """Return 'upcoming', 'running' or 'expired' based on ISO dates."""
        today = today or date.today().isoformat()
        if self.start_date and today < self.start_date:
            return "upcoming"
        if self.end_date and today > self.end_date:
            return "expired"
        return "running"
