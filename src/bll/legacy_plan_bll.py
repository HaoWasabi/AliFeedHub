"""Transition for servers whose paid plan was migrated from the old per-user plans.

Policy (owner decision):
- Legacy grants stay free until the transition starts. An admin starts it once
  production payments are ready; every legacy grant then ends 60 days later.
- Reminders go out 30, 7 and 1 day(s) before the end. After the end the server
  uses Free. Nothing is charged automatically and no feed or data is deleted.
- An admin may extend one server's grant; a reason is required and audited.
- Restarting the transition or re-running the migration never resets a deadline.
"""
import logging
import math
from datetime import datetime, timedelta
from typing import List, Optional

from bll.plan_bll import PlanBLL
from bll.server_subscription_bll import BillingError
from bll.singleton import Singleton
from dal.server_subscription_dal import ServerSubscriptionDAL
from dto.server_subscription_dto import format_time, parse_time, utcnow
from services.paypal_client import PayPalClient

logger = logging.getLogger("billing")

GRACE_DAYS = 60
REMINDER_DAYS = (30, 7, 1)
MAX_EXTENSION_DAYS = 365
TRANSITION_KEY = "legacy_transition_started_at"


class LegacyPlanBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__dal = ServerSubscriptionDAL()
            self._initialized = True

    # -- readiness ----------------------------------------------------------
    @staticmethod
    def production_blockers() -> List[str]:
        """What is still missing before production payments count as ready."""
        client = PayPalClient()
        missing = []
        if client.mode != "live":
            missing.append("paypal_mode_not_live")
        if not PayPalClient.is_configured():
            missing.append("paypal_credentials")
        if not PayPalClient.webhook_id():
            missing.append("paypal_webhook_id")
        if not any(plan.is_purchasable() for plan in PlanBLL().get_all_plans()):
            missing.append("no_purchasable_plan")
        return missing

    def transition_started_at(self) -> Optional[str]:
        return self.__dal.get_setting(TRANSITION_KEY)

    def start_transition(self, actor: str, now: Optional[datetime] = None) -> str:
        """Start the 60-day window once. Calling again keeps the first start time."""
        if self.production_blockers():
            raise BillingError("production_not_ready")
        now = now or utcnow()
        started = format_time(now)
        deadline = format_time(now + timedelta(days=GRACE_DAYS))
        stored = self.__dal.start_legacy_transition(TRANSITION_KEY, started, deadline, actor)
        logger.info("Legacy transition started at %s by %s", stored, actor)
        return stored

    # -- admin extension -------------------------------------------------
    def extend(self, server_id: str, days: int, reason: str, actor: str,
               now: Optional[datetime] = None) -> str:
        reason = (reason or "").strip()
        if not reason:
            raise BillingError("reason_required")
        if len(reason) > 500:
            raise BillingError("reason_too_long")
        if not isinstance(days, int) or not 1 <= days <= MAX_EXTENSION_DAYS:
            raise BillingError("invalid_days")
        subscription = self.__dal.get(server_id)
        if not subscription or not subscription.is_legacy:
            raise BillingError("not_legacy")
        if not subscription.legacy_expires_at:
            raise BillingError("transition_not_started")
        now = now or utcnow()
        current = parse_time(subscription.legacy_expires_at)
        new_deadline = format_time(max(current, now) + timedelta(days=days))
        if not self.__dal.extend_legacy(server_id, subscription.legacy_expires_at,
                                        new_deadline, actor, reason):
            raise BillingError("concurrent_change")
        return new_deadline

    def list_legacy(self):
        return self.__dal.list_legacy()

    def audit_log(self, limit: int = 100) -> list:
        return self.__dal.list_audit(limit)

    # -- reminders --------------------------------------------------------
    def due_reminders(self, now: Optional[datetime] = None) -> List[dict]:
        """Reminders to send now: at most one per server, the most urgent one due.

        A reminder whose day already passed (e.g. the bot was offline) is skipped
        in favour of the nearer one, so nobody gets three messages at once.
        """
        now = now or utcnow()
        due = []
        for subscription in self.__dal.list_legacy():
            deadline = parse_time(subscription.legacy_expires_at)
            if not deadline or deadline <= now or subscription.status != "active":
                continue
            days_left = math.ceil((deadline - now).total_seconds() / 86400)
            reached = [d for d in REMINDER_DAYS if days_left <= d]
            if not reached:
                continue
            target = min(reached)
            done = self.__dal.reminders_for(subscription.server_id, subscription.legacy_expires_at)
            if target in done:
                continue
            due.append({
                "server_id": subscription.server_id,
                "recipient": subscription.payer_discord_id,
                "plan_code": subscription.plan_code,
                "deadline": subscription.legacy_expires_at,
                "days_before": target,
                "days_left": days_left,
                "skipped": [d for d in reached if d != target and d not in done],
            })
        return due

    def claim_reminder(self, reminder: dict) -> bool:
        """Reserve a reminder before sending it; False if another worker took it."""
        for days in reminder.get("skipped", []):
            self.__dal.record_reminder(reminder["server_id"], reminder["deadline"], days, "skipped")
        return self.__dal.record_reminder(
            reminder["server_id"], reminder["deadline"], reminder["days_before"], "sending")

    def finish_reminder(self, reminder: dict, status: str) -> None:
        self.__dal.update_reminder_status(
            reminder["server_id"], reminder["deadline"], reminder["days_before"], status)


def format_reminder_en(reminder: dict, server_name: str, plan_name: str) -> str:
    deadline = parse_time(reminder["deadline"])
    when = deadline.strftime("%Y-%m-%d %H:%M UTC") if deadline else reminder["deadline"]
    days = reminder["days_left"]
    return (
        f"The free transition {plan_name} plan of **{server_name}** ends in {days} "
        f"day{'s' if days != 1 else ''} ({when}). After that the server uses the Free plan. "
        "You will not be charged automatically, and no feed or data is deleted; feeds above "
        "the Free limit keep their settings but no new feed can be added. To keep the plan, "
        "subscribe on the website's Billing page."
    )
