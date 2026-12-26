"""Server plans: subscribing, changing, cancelling and PayPal reconciliation.

Rules that keep payments trustworthy:
- Prices and PayPal plan ids come from our plan catalog, never from the client.
- A server's entitlement changes only after the backend read the subscription
  from PayPal itself (return page, webhook or cancel call). The redirect after
  checkout and the webhook payload are only triggers to ask PayPal.
- Webhook events are idempotent: handling one twice has no extra effect.
"""
import logging
import os
import uuid
from typing import Optional

from bll.plan_bll import PlanBLL
from bll.singleton import Singleton
from dal.server_subscription_dal import ServerSubscriptionDAL
from dto.server_subscription_dto import (
    STATUS_ACTIVE, STATUS_CANCELLED, STATUS_EXPIRED, STATUS_PAST_DUE, STATUS_PENDING,
    STATUS_SUSPENDED, ServerSubscriptionDTO, format_time, parse_time, utcnow,
)
from services.paypal_client import PayPalClient, PayPalError

logger = logging.getLogger("billing")

_REMOTE_STATUS = {
    "APPROVAL_PENDING": STATUS_PENDING,
    "APPROVED": STATUS_PENDING,
    "ACTIVE": STATUS_ACTIVE,
    "SUSPENDED": STATUS_SUSPENDED,
    "CANCELLED": STATUS_CANCELLED,
    "EXPIRED": STATUS_EXPIRED,
}
_SUBSCRIPTION_EVENT_PREFIX = "BILLING.SUBSCRIPTION."


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def upgrade_enabled() -> bool:
    """Plan upgrades stay off until a Sandbox run confirmed what PayPal charges (proration)."""
    return _flag("BILLING_UPGRADE_ENABLED")


def downgrade_enabled() -> bool:
    """Downgrades stay off until a Sandbox run confirmed PayPal bills the lower
    price only from the next renewal."""
    return _flag("BILLING_DOWNGRADE_ENABLED")


def is_downgrade(from_code: Optional[str], to_code: Optional[str]) -> bool:
    plans = PlanBLL()
    old = plans.get_plan(from_code) if from_code else None
    new = plans.get_plan(to_code) if to_code else None
    return bool(old and new and new.rank() < old.rank())


class BillingError(Exception):
    """A billing request cannot be completed. `code` is mapped to a message by the UI."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


class ServerSubscriptionBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            self.__dal = ServerSubscriptionDAL()
            self._client: Optional[PayPalClient] = None
            self._initialized = True

    # -- PayPal client (replaceable in tests) --------------------------
    @property
    def client(self) -> PayPalClient:
        if self._client is None:
            self._client = PayPalClient()
        return self._client

    def set_client(self, client) -> None:
        self._client = client

    # -- entitlement ------------------------------------------------------
    def get(self, server_id: str) -> Optional[ServerSubscriptionDTO]:
        return self.__dal.get(server_id)

    def entitled_plan_code(self, server_id: str) -> Optional[str]:
        subscription = self.__dal.get(server_id)
        return subscription.entitled_plan_code() if subscription else None

    def change_direction(self, server_id: str, plan_code: str) -> Optional[str]:
        """"upgrade", "downgrade" or None (no paid PayPal subscription to change)."""
        current = self.__dal.get(server_id)
        if not current or current.status != STATUS_ACTIVE or not current.paypal_subscription_id:
            return None
        entitled = current.entitled_plan_code()
        if not entitled or entitled == plan_code:
            return None
        return "downgrade" if is_downgrade(entitled, plan_code) else "upgrade"

    def count_by_plan(self, plan_code: str) -> int:
        return self.__dal.count_by_plan(plan_code)

    def status_counts(self) -> list:
        return self.__dal.status_counts()

    # -- user actions -----------------------------------------------------
    def _require_configured(self):
        if not PayPalClient.is_configured():
            raise BillingError("not_configured")

    def start_subscription(self, server_id: str, plan_code: str, payer_discord_id: str,
                           return_url: str, cancel_url: str) -> str:
        """Create a PayPal subscription and return the approval URL to send the payer to."""
        self._require_configured()
        plan = PlanBLL().get_plan(plan_code)
        if not plan or not plan.is_purchasable():
            raise BillingError("plan_unavailable")
        current = self.__dal.get(server_id)
        if current and current.paypal_subscription_id:
            if current.status in (STATUS_ACTIVE, STATUS_PAST_DUE):
                raise BillingError("already_subscribed")
            if current.status == STATUS_SUSPENDED:
                # Reactivate or cancel at PayPal first, or two subscriptions could bill.
                raise BillingError("subscription_suspended")
            if current.status == STATUS_CANCELLED and current.is_entitled():
                # A new subscription now would end the paid period early (an unscheduled
                # plan change). It can start once the paid period is over.
                raise BillingError("current_plan_running", current.current_period_end or "")
        try:
            self.client.verify_plan(plan.paypal_plan_id, plan.price, plan.currency,
                                    plan.billing_interval, plan.billing_interval_count)
            created = self.client.create_subscription(
                plan.paypal_plan_id, server_id, return_url, cancel_url,
                request_id=f"sub-{uuid.uuid4()}",
            )
        except PayPalError as error:
            logger.warning("Cannot create subscription for server %s: %s", server_id, error)
            raise BillingError("paypal_error", error.debug_id or "") from error
        if not created.get("id") or not created.get("approve_url"):
            raise BillingError("paypal_error")
        if not self.__dal.begin_pending(created["id"], server_id, plan.plan_code, payer_discord_id):
            raise BillingError("paypal_error")
        logger.info("Subscription %s created for server %s plan %s",
                    created["id"], server_id, plan.plan_code)
        return created["approve_url"]

    def change_plan(self, server_id: str, plan_code: str, return_url: str, cancel_url: str) -> str:
        """Switch an active subscription to another plan; returns PayPal's re-approval URL.

        The plan only changes here after PayPal reports it on the subscription.
        """
        self._require_configured()
        current = self.__dal.get(server_id)
        if not current or current.status != STATUS_ACTIVE or not current.paypal_subscription_id:
            raise BillingError("no_active_subscription")
        plan = PlanBLL().get_plan(plan_code)
        if not plan or not plan.is_purchasable():
            raise BillingError("plan_unavailable")
        if plan.plan_code == current.entitled_plan_code():
            raise BillingError("same_plan")
        direction = self.change_direction(server_id, plan.plan_code)
        if direction == "upgrade" and not upgrade_enabled():
            raise BillingError("upgrade_unavailable")
        if direction == "downgrade" and not downgrade_enabled():
            raise BillingError("downgrade_unavailable")
        try:
            self.client.verify_plan(plan.paypal_plan_id, plan.price, plan.currency,
                                    plan.billing_interval, plan.billing_interval_count)
            approve_url = self.client.revise_subscription(
                current.paypal_subscription_id, plan.paypal_plan_id, return_url, cancel_url
            )
        except PayPalError as error:
            logger.warning("Cannot change plan of server %s: %s", server_id, error)
            raise BillingError("paypal_error", error.debug_id or "") from error
        if not approve_url:
            # Subscriptions paid by card are revised without re-approval.
            self.sync_subscription(current.paypal_subscription_id)
            return ""
        self.__dal.set_pending_plan(server_id, plan.plan_code)
        return approve_url

    def cancel(self, server_id: str) -> ServerSubscriptionDTO:
        """Stop renewals. The plan stays until the end of the paid period."""
        self._require_configured()
        current = self.__dal.get(server_id)
        if not current or not current.paypal_subscription_id or current.status not in (
            STATUS_ACTIVE, STATUS_PAST_DUE, STATUS_SUSPENDED
        ):
            raise BillingError("no_active_subscription")
        pid = current.paypal_subscription_id
        try:
            self.sync_subscription(pid)  # refresh the paid-until date before cancelling
            self.client.cancel_subscription(pid, "Cancelled by server manager")
        except PayPalError as error:
            logger.warning("Cannot cancel subscription of server %s: %s", server_id, error)
            raise BillingError("paypal_error", error.debug_id or "") from error
        self.sync_subscription(pid)
        return self.__dal.get(server_id)

    # -- reconciliation ---------------------------------------------------
    def _plan_code_for_remote(self, remote_plan_id: Optional[str]) -> Optional[str]:
        if not remote_plan_id:
            return None
        for plan in PlanBLL().get_all_plans():
            if plan.paypal_plan_id and plan.paypal_plan_id == remote_plan_id:
                return plan.plan_code
        logger.error("PayPal plan %s is not in the catalog.", remote_plan_id)
        return None

    @staticmethod
    def _status_from_remote(remote: dict) -> Optional[str]:
        status = _REMOTE_STATUS.get(str(remote.get("status", "")).upper())
        if status != STATUS_ACTIVE:
            return status
        billing = remote.get("billing_info") or {}
        failed = parse_time(((billing.get("last_failed_payment") or {}).get("time")))
        paid = parse_time(((billing.get("last_payment") or {}).get("time")))
        if failed and (not paid or failed > paid):
            return STATUS_PAST_DUE
        return status

    def sync_subscription(self, paypal_subscription_id: str) -> Optional[ServerSubscriptionDTO]:
        """Read the subscription from PayPal and store its state. Returns the server's row."""
        ledger = self.__dal.get_ledger(paypal_subscription_id)
        if not ledger:
            logger.warning("Ignoring unknown PayPal subscription %s", paypal_subscription_id)
            return None
        remote = self.client.get_subscription(paypal_subscription_id)
        if remote.get("id") != paypal_subscription_id:
            raise PayPalError("PayPal returned a different subscription.")
        status = self._status_from_remote(remote)
        if status is None:
            logger.error("Unknown PayPal status for %s", paypal_subscription_id)
            return self.__dal.get(ledger["server_id"])
        billing = remote.get("billing_info") or {}
        period_end = billing.get("next_billing_time")
        if period_end:
            period_end = format_time(parse_time(period_end)) if parse_time(period_end) else None
        remote_plan = self._plan_code_for_remote(remote.get("plan_id")) or ledger["plan_code"]
        plan_code, scheduled, scheduled_time = remote_plan, None, None
        current = self.__dal.get(ledger["server_id"])
        now = utcnow()
        if current and current.paypal_subscription_id == paypal_subscription_id:
            if status == STATUS_CANCELLED and current.status == STATUS_SUSPENDED:
                # Cancelling a suspended subscription must not restore the plan.
                period_end = format_time(now)
            in_force = current.entitled_plan_code(now)
            end = parse_time(current.current_period_end)
            if (in_force and in_force != remote_plan and is_downgrade(in_force, remote_plan)
                    and end and end > now):
                # Confirmed downgrade: keep the paid plan until the end of the paid period.
                due = current.scheduled_time if current.scheduled_plan_code == remote_plan \
                    else current.current_period_end
                plan_code, scheduled, scheduled_time = in_force, remote_plan, due
        outcome = self.__dal.apply_remote(
            paypal_subscription_id, status, plan_code, period_end,
            remote.get("update_time") or remote.get("status_update_time"),
            scheduled_plan_code=scheduled, scheduled_time=scheduled_time,
        )
        if outcome == "duplicate":
            # The server is already served by another subscription: stop billing this one.
            logger.warning("Duplicate subscription %s for server %s; cancelling it.",
                           paypal_subscription_id, ledger["server_id"])
            self.__dal.revoke(paypal_subscription_id, "duplicate")
            try:
                self.client.cancel_subscription(paypal_subscription_id, "Duplicate subscription")
            except PayPalError:
                logger.exception("Could not cancel duplicate %s", paypal_subscription_id)
        return self.__dal.get(ledger["server_id"])

    def sync_billing_return(self, server_id: str, paypal_subscription_id: str):
        """After the PayPal redirect: refresh state from PayPal for this server's subscription."""
        ledger = self.__dal.get_ledger(paypal_subscription_id)
        if not ledger or ledger["server_id"] != server_id:
            raise BillingError("unknown_subscription")
        return self.sync_subscription(paypal_subscription_id)

    # -- webhooks ---------------------------------------------------------
    def verify_webhook(self, headers, raw_body: bytes) -> bool:
        return self.client.verify_webhook(headers, raw_body)

    def handle_event(self, event: dict) -> str:
        """Process a verified webhook event. Returns "processed" or "duplicate"."""
        event_id = str(event.get("id") or "")
        event_type = str(event.get("event_type") or "")
        resource = event.get("resource") or {}
        if not event_id or not event_type:
            raise BillingError("bad_event")
        if self.__dal.is_event_processed(event_id):
            return "duplicate"

        if event_type.startswith(_SUBSCRIPTION_EVENT_PREFIX):
            self.sync_subscription(str(resource.get("id") or ""))
        elif event_type == "PAYMENT.SALE.COMPLETED":
            self._handle_sale(event_id, resource)
        elif event_type in ("PAYMENT.SALE.REFUNDED", "PAYMENT.SALE.REVERSED"):
            self._handle_refund(event_id, resource)
        else:
            logger.info("Ignoring PayPal event type %s", event_type)

        # Recorded after success so a failed attempt is retried by PayPal.
        self.__dal.record_event(event_id, event_type, str(resource.get("id") or "") or None)
        return "processed"

    def _handle_sale(self, event_id: str, resource: dict) -> None:
        pid = str(resource.get("billing_agreement_id") or "")
        ledger = self.__dal.get_ledger(pid) if pid else None
        if not ledger:
            logger.warning("Payment %s is not linked to a known subscription.", resource.get("id"))
            return
        amount = resource.get("amount") or {}
        self.__dal.record_transaction(
            str(resource.get("id")), pid, ledger["server_id"], "payment",
            str(amount.get("total") or ""), amount.get("currency"), None, event_id,
        )
        self.sync_subscription(pid)

    def _handle_refund(self, event_id: str, resource: dict) -> None:
        sale_id = str(resource.get("sale_id") or "")
        sale = self.__dal.get_transaction(sale_id) if sale_id else None
        if not sale or not sale.get("paypal_subscription_id"):
            logger.warning("Refund %s refers to an unknown payment.", resource.get("id"))
            return
        pid = sale["paypal_subscription_id"]
        amount = resource.get("amount") or {}
        self.__dal.record_transaction(
            str(resource.get("id")), pid, sale["server_id"], "refund",
            str(amount.get("total") or ""), amount.get("currency"), sale_id, event_id,
        )
        self.__dal.revoke(pid, "refund")
        try:
            self.client.cancel_subscription(pid, "Payment refunded")
        except PayPalError as error:
            # Entitlement is already ended; a later sync keeps it ended (revoked).
            logger.warning("Could not cancel refunded subscription %s: %s", pid, error)
