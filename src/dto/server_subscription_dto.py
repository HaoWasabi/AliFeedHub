from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

# Subscription states of one server.
STATUS_PENDING = "pending"      # created, waiting for the payer to approve at PayPal
STATUS_ACTIVE = "active"
STATUS_PAST_DUE = "past_due"    # last payment failed; PayPal keeps retrying
STATUS_SUSPENDED = "suspended"
STATUS_CANCELLED = "cancelled"  # no renewal; plan stays until current_period_end
STATUS_EXPIRED = "expired"

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def parse_time(value: Optional[str]) -> Optional[datetime]:
    """Parse PayPal / stored ISO-8601 UTC timestamps into aware datetimes."""
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(ISO_FORMAT)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ServerSubscriptionDTO:
    server_id: str
    plan_code: str
    status: str
    paypal_subscription_id: Optional[str] = None
    payer_discord_id: Optional[str] = None
    current_period_end: Optional[str] = None
    pending_plan_code: Optional[str] = None  # plan change waiting for payer approval
    status_reason: Optional[str] = None
    source: str = "paypal"                   # "legacy" = migrated from a per-user plan
    remote_updated_time: Optional[str] = None
    created_time: Optional[str] = None
    updated_time: Optional[str] = None
    # Downgrade confirmed by PayPal: the lower plan applies from scheduled_time
    # (end of the paid period), the current plan stays until then.
    scheduled_plan_code: Optional[str] = None
    scheduled_time: Optional[str] = None
    # Migrated (legacy) grants: free until this time. NULL = transition not started.
    legacy_expires_at: Optional[str] = None

    @property
    def is_legacy(self) -> bool:
        return self.source == "legacy"

    def is_entitled(self, now: Optional[datetime] = None) -> bool:
        """Whether a paid plan's limits apply to the server right now."""
        now = now or utcnow()
        if self.is_legacy:
            end = parse_time(self.legacy_expires_at)
            if end and end <= now:
                return False
        if self.status in (STATUS_ACTIVE, STATUS_PAST_DUE):
            return True
        if self.status == STATUS_CANCELLED:
            end = parse_time(self.current_period_end)
            return bool(end and end > now)
        return False

    def entitled_plan_code(self, now: Optional[datetime] = None) -> Optional[str]:
        """Plan in force now, honouring a scheduled downgrade. None = Free."""
        now = now or utcnow()
        if not self.is_entitled(now):
            return None
        due = parse_time(self.scheduled_time)
        if self.scheduled_plan_code and due and due <= now:
            return self.scheduled_plan_code
        return self.plan_code

    def display_status(self, now: Optional[datetime] = None) -> str:
        """Ended cancellations and ended legacy grants show as expired."""
        if self.status == STATUS_CANCELLED and not self.is_entitled(now):
            return STATUS_EXPIRED
        if self.is_legacy and not self.is_entitled(now):
            return STATUS_EXPIRED
        return self.status
