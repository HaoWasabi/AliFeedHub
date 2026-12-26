from dataclasses import dataclass
from datetime import datetime
from typing import Optional

INTERVAL_MONTHS = {"MONTH": 1, "YEAR": 12}


@dataclass
class PlanDTO:
    plan_code: str
    name: str
    description: str = ""
    price: float = 0.0
    duration_days: int = 30
    is_active: int = 1
    created_time: Optional[datetime] = None
    # Limits. 0 means unlimited. A plan applies to ONE server, so max_servers is
    # no longer enforced (the column is kept for databases created earlier).
    max_servers: int = 0
    # Active feeds allowed in one server.
    max_feeds: int = 0
    # Minimum seconds between checks for new posts of one feed. 0 = every cycle.
    update_interval_seconds: int = 0
    # Billing: `price` in `currency` is charged every `billing_interval_count`
    # `billing_interval`s (e.g. 1 USD every 3 MONTH). A plan can be bought only
    # when it also has the matching PayPal plan id (set after Sandbox testing).
    currency: str = "USD"
    billing_interval: str = ""
    paypal_plan_id: str = ""
    billing_interval_count: int = 1

    def is_purchasable(self) -> bool:
        return bool(
            self.is_active == 1 and self.plan_code != "free" and self.price > 0
            and self.billing_interval in INTERVAL_MONTHS and self.billing_interval_count >= 1
            and self.paypal_plan_id
        )

    def months_per_cycle(self) -> int:
        return INTERVAL_MONTHS.get(self.billing_interval, 0) * max(self.billing_interval_count, 1)

    def rank(self) -> tuple:
        """Order plans for upgrade/downgrade: price per month, then feed allowance."""
        months = self.months_per_cycle()
        monthly = self.price / months if months else 0.0
        feeds = self.max_feeds if self.max_feeds > 0 else float("inf")
        return (round(monthly, 6), feeds, -self.update_interval_seconds)
