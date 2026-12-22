from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class PlanDTO:
    plan_code: str
    name: str
    description: str = ""
    price: float = 0.0
    duration_days: int = 30
    is_active: int = 1
    created_time: Optional[datetime] = None
    # Limits. 0 means unlimited.
    max_servers: int = 0
    max_feeds: int = 0
    # Minimum seconds between checks for new posts of one feed. 0 = every cycle.
    update_interval_seconds: int = 0
