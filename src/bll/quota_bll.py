"""Plan limits: how many servers/feeds a user may run and how often feeds refresh.

Limits belong to the *owner* of a server: the first user who configured a feed
there. Anyone else who adds a feed to that server is counted against the
owner's plan. A server with no active feeds can be taken over by the next user
who adds one.
"""
from dataclasses import dataclass
from typing import Optional

from bll.feed_bll import FeedBLL
from bll.plan_bll import PlanBLL
from bll.server_bll import ServerBLL
from bll.singleton import Singleton
from bll.subscription_bll import SubscriptionBLL
from dto.plan_dto import PlanDTO

FALLBACK_FREE_PLAN = PlanDTO(
    "free", "Free", max_servers=3, max_feeds=5, update_interval_seconds=86400
)


@dataclass
class QuotaDenial:
    kind: str  # "servers" or "feeds"
    limit: int
    plan_name: str


@dataclass
class UsageSummary:
    plan: PlanDTO
    servers: int
    feeds: int


class QuotaBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self._initialized = True

    def effective_plan(self, discord_id: Optional[str]) -> PlanDTO:
        """Plan whose limits apply. Pending requests and unknown plans mean Free."""
        plan_bll = PlanBLL()
        if discord_id:
            subscription = SubscriptionBLL().get_subscription(discord_id)
            code = None
            if subscription and subscription.get_status() == "active":
                code = subscription.get_plan_code()
            elif subscription and subscription.get_status() == "pending":
                # Keep the plan the user had before the request.
                code = subscription.get_previous_plan_code()
            plan = plan_bll.get_plan(code) if code else None
            if plan:
                return plan
        return plan_bll.get_plan("free") or FALLBACK_FREE_PLAN

    def usage(self, discord_id: str) -> UsageSummary:
        servers, feeds = FeedBLL().get_usage_by_owner(discord_id)
        return UsageSummary(self.effective_plan(discord_id), servers, feeds)

    def check_can_add_feed(self, actor_id: str, server_id: str) -> Optional[QuotaDenial]:
        """Return why a feed cannot be added to the server, or None if allowed.

        Call before inserting the feed and after the server row exists.
        """
        server_bll = ServerBLL()
        owner = server_bll.get_owner(server_id)
        if not owner or FeedBLL().count_active_feeds_in_server(server_id) == 0:
            owner = actor_id
        plan = self.effective_plan(owner)
        servers, feeds = FeedBLL().get_usage_by_owner(owner)
        already_owned = server_bll.get_owner(server_id) == owner
        server_is_new = not (
            already_owned and FeedBLL().count_active_feeds_in_server(server_id) > 0
        )
        if plan.max_feeds > 0 and feeds >= plan.max_feeds:
            return QuotaDenial("feeds", plan.max_feeds, plan.name)
        if server_is_new and plan.max_servers > 0 and servers >= plan.max_servers:
            return QuotaDenial("servers", plan.max_servers, plan.name)
        if not already_owned:
            server_bll.set_owner(server_id, owner)
        return None

    def update_interval_for_server(self, server_id: str) -> int:
        """Seconds between checks of one feed in this server (0 = every cycle)."""
        owner = ServerBLL().get_owner(server_id)
        if not owner:
            return self.effective_plan(None).update_interval_seconds
        return self.effective_plan(owner).update_interval_seconds


def format_denial_en(denial: QuotaDenial) -> str:
    noun = "servers" if denial.kind == "servers" else "feeds"
    return (
        f"The {denial.plan_name} plan allows up to {denial.limit} {noun}. "
        "Upgrade your plan on the website or remove one first."
    )
