"""Plan limits of one server.

A plan belongs to a server (workspace), not to a user. The server's entitlement
comes from its subscription (see ServerSubscriptionBLL); a server without an
entitled paid plan uses the Free plan. Lowering the plan never deletes or stops
feeds that already run: it only blocks adding more.
"""
from dataclasses import dataclass
from typing import Optional

from bll.feed_bll import FeedBLL
from bll.plan_bll import PlanBLL
from bll.server_subscription_bll import ServerSubscriptionBLL
from bll.singleton import Singleton
from dto.feed_dto import FeedDTO
from dto.plan_dto import PlanDTO

FALLBACK_FREE_PLAN = PlanDTO("free", "Free", max_feeds=5, update_interval_seconds=86400)


@dataclass
class QuotaDenial:
    kind: str  # "feeds"
    limit: int
    plan_name: str


@dataclass
class UsageSummary:
    plan: PlanDTO
    feeds: int


class QuotaBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self._initialized = True

    def effective_plan(self, server_id: Optional[str]) -> PlanDTO:
        """Plan whose limits apply to the server right now."""
        plan_bll = PlanBLL()
        code = ServerSubscriptionBLL().entitled_plan_code(server_id) if server_id else None
        plan = plan_bll.get_plan(code) if code else None
        return plan or plan_bll.get_plan("free") or FALLBACK_FREE_PLAN

    def usage(self, server_id: str) -> UsageSummary:
        return UsageSummary(
            self.effective_plan(server_id), FeedBLL().count_active_feeds_in_server(server_id)
        )

    def add_feed(self, feed_dto: FeedDTO, server_id: str):
        """Add a feed within the server's limit.

        Returns (result, denial): result is "ok", "exists", "limit" or "error";
        denial describes the limit when result is "limit". The check and the
        insert are one atomic database transaction.
        """
        plan = self.effective_plan(server_id)
        result = FeedBLL().insert_feed_with_limit(feed_dto, server_id, plan.max_feeds)
        denial = QuotaDenial("feeds", plan.max_feeds, plan.name) if result == "limit" else None
        return result, denial

    def update_interval_for_server(self, server_id: str) -> int:
        """Seconds between checks of one feed in this server (0 = every cycle)."""
        return self.effective_plan(server_id).update_interval_seconds


def format_denial_en(denial: QuotaDenial) -> str:
    return (
        f"This server's {denial.plan_name} plan allows up to {denial.limit} active feeds. "
        "Existing feeds keep running. Upgrade the server's plan on the website "
        "(Billing page) or remove a feed to add a new one."
    )
