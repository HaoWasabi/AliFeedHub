"""Per-server subscriptions and the PayPal records used to reconcile them.

Tables
- tbl_server_subscription: the current plan state of each server (one row).
- tbl_paypal_subscription: every PayPal subscription we created, so webhooks
  only ever act on subscriptions that map to a server we know.
- tbl_paypal_event: processed webhook event ids (idempotency).
- tbl_payment_transaction: sales and refunds, unique by PayPal transaction id.
- tbl_billing_setting: one-time billing facts (e.g. when the legacy transition started).
- tbl_billing_audit: who changed what in billing, and why.
- tbl_legacy_reminder: reminders sent before a legacy grant ends (one per deadline/day).

Only identifiers, amounts and statuses are stored; no card or payer details.
"""
import sqlite3
from typing import List, Optional

from dto.server_subscription_dto import (
    STATUS_ACTIVE, STATUS_CANCELLED, STATUS_PAST_DUE, STATUS_PENDING,
    ServerSubscriptionDTO, format_time, parse_time, utcnow,
)
from .base_dal import BaseDAL, logger

_COLUMNS = (
    "server_id, plan_code, status, paypal_subscription_id, payer_discord_id, "
    "current_period_end, pending_plan_code, status_reason, source, "
    "remote_updated_time, created_time, updated_time, "
    "scheduled_plan_code, scheduled_time, legacy_expires_at"
)
LEGACY_MIGRATION = "legacy_user_plans_v1"


class ServerSubscriptionDAL(BaseDAL):
    def create_table(self):
        self.open_connection()
        try:
            cur = self.cursor
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_server_subscription(
                    server_id TEXT PRIMARY KEY,
                    plan_code TEXT NOT NULL,
                    status TEXT NOT NULL,
                    paypal_subscription_id TEXT,
                    payer_discord_id TEXT,
                    current_period_end TEXT,
                    pending_plan_code TEXT,
                    status_reason TEXT,
                    source TEXT NOT NULL DEFAULT 'paypal',
                    remote_updated_time TEXT,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("PRAGMA table_info(tbl_server_subscription)")
            columns = {c[1] for c in cur.fetchall()}
            for name in ("scheduled_plan_code", "scheduled_time", "legacy_expires_at"):
                if name not in columns:
                    cur.execute(f"ALTER TABLE tbl_server_subscription ADD COLUMN {name} TEXT")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_paypal_subscription(
                    paypal_subscription_id TEXT PRIMARY KEY,
                    server_id TEXT NOT NULL,
                    plan_code TEXT NOT NULL,
                    payer_discord_id TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_paypal_event(
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    resource_id TEXT,
                    received_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_payment_transaction(
                    transaction_id TEXT PRIMARY KEY,
                    paypal_subscription_id TEXT,
                    server_id TEXT,
                    kind TEXT NOT NULL,
                    amount TEXT,
                    currency TEXT,
                    parent_transaction_id TEXT,
                    event_id TEXT,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_billing_setting(
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_billing_audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    server_id TEXT,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail TEXT,
                    created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_legacy_reminder(
                    server_id TEXT NOT NULL,
                    deadline TEXT NOT NULL,
                    days_before INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    sent_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (server_id, deadline, days_before)
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tbl_schema_migration(
                    name TEXT PRIMARY KEY,
                    applied_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("INSERT OR IGNORE INTO tbl_schema_migration (name) VALUES (?)",
                        (LEGACY_MIGRATION,))
            if cur.rowcount == 1:
                self._migrate_user_plans()
            self.connection.commit()
        except sqlite3.Error as e:
            logger.error(f"Error creating billing tables: {e}")
            raise
        finally:
            self.close_connection()

    def _migrate_user_plans(self):
        """One-time: move paid per-user plans onto the servers the user owns.

        Guarded by tbl_schema_migration and INSERT OR IGNORE, so it never
        overwrites a row and never touches legacy_expires_at: running it again
        cannot reset a transition deadline. tbl_subscription is left untouched.
        """
        self.cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('tbl_subscription', 'tbl_server')"
        )
        if len(self.cursor.fetchall()) < 2:
            return
        self.cursor.execute("PRAGMA table_info(tbl_server)")
        if "owner_discord_id" not in {c[1] for c in self.cursor.fetchall()}:
            return
        self.cursor.execute("""
            INSERT OR IGNORE INTO tbl_server_subscription
                (server_id, plan_code, status, payer_discord_id, source)
            SELECT s.server_id, u.plan_code, 'active', u.discord_id, 'legacy'
            FROM tbl_server s
            JOIN tbl_subscription u ON u.discord_id = s.owner_discord_id
            WHERE u.status = 'active' AND u.plan_code <> 'free' AND s.is_active = 1
        """)
        logger.info("Migrated %s per-user plans to servers.", self.cursor.rowcount)

    def rerun_legacy_migration(self) -> None:
        """For tests/ops: run the user-plan move again (it must be a no-op for existing rows)."""
        self.open_connection()
        try:
            self._migrate_user_plans()
            self.connection.commit()
        finally:
            self.close_connection()

    # -- reads -----------------------------------------------------------
    def get(self, server_id: str) -> Optional[ServerSubscriptionDTO]:
        self.open_connection()
        try:
            self.cursor.execute(
                f"SELECT {_COLUMNS} FROM tbl_server_subscription WHERE server_id = ?", (server_id,)
            )
            row = self.cursor.fetchone()
            return ServerSubscriptionDTO(*row) if row else None
        except sqlite3.Error as e:
            logger.error(f"Error reading subscription of server {server_id}: {e}")
            return None
        finally:
            self.close_connection()

    def list_legacy(self) -> List[ServerSubscriptionDTO]:
        self.open_connection()
        try:
            self.cursor.execute(
                f"SELECT {_COLUMNS} FROM tbl_server_subscription WHERE source = 'legacy' "
                "ORDER BY legacy_expires_at, server_id"
            )
            return [ServerSubscriptionDTO(*row) for row in self.cursor.fetchall()]
        finally:
            self.close_connection()

    def get_ledger(self, paypal_subscription_id: str) -> Optional[dict]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT paypal_subscription_id, server_id, plan_code, payer_discord_id, revoked "
                "FROM tbl_paypal_subscription WHERE paypal_subscription_id = ?",
                (paypal_subscription_id,),
            )
            row = self.cursor.fetchone()
            if not row:
                return None
            keys = ("paypal_subscription_id", "server_id", "plan_code", "payer_discord_id", "revoked")
            return dict(zip(keys, row))
        except sqlite3.Error as e:
            logger.error(f"Error reading PayPal ledger: {e}")
            return None
        finally:
            self.close_connection()

    def count_by_plan(self, plan_code: str) -> int:
        """Servers currently entitled to `plan_code` (used by the admin plan page)."""
        self.open_connection()
        try:
            self.cursor.execute(f"SELECT {_COLUMNS} FROM tbl_server_subscription")
            now = utcnow()
            return sum(1 for row in self.cursor.fetchall()
                       if ServerSubscriptionDTO(*row).entitled_plan_code(now) == plan_code)
        except sqlite3.Error as e:
            logger.error(f"Error counting subscriptions of {plan_code}: {e}")
            return 0
        finally:
            self.close_connection()

    def status_counts(self) -> list:
        """[(plan_code, status, count)] for the admin dashboard."""
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT plan_code, status, COUNT(*) FROM tbl_server_subscription "
                "GROUP BY plan_code, status ORDER BY COUNT(*) DESC"
            )
            return self.cursor.fetchall()
        except sqlite3.Error as e:
            logger.error(f"Error counting subscription statuses: {e}")
            return []
        finally:
            self.close_connection()

    # -- writes (each one is a single atomic transaction) -----------------
    def _transaction(self):
        self.open_connection()
        self.connection.isolation_level = None  # manual BEGIN/COMMIT
        self.cursor.execute("BEGIN IMMEDIATE")

    def _finish(self, ok: bool):
        try:
            self.cursor.execute("COMMIT" if ok else "ROLLBACK")
        except sqlite3.Error:
            pass
        self.close_connection()

    def begin_pending(self, paypal_subscription_id: str, server_id: str, plan_code: str,
                      payer_discord_id: str) -> bool:
        """Record a new PayPal subscription waiting for approval.

        The server row only switches to it when the server has no entitled plan.
        """
        ok = False
        try:
            self._transaction()
            self.cursor.execute(
                "INSERT OR IGNORE INTO tbl_paypal_subscription "
                "(paypal_subscription_id, server_id, plan_code, payer_discord_id) VALUES (?, ?, ?, ?)",
                (paypal_subscription_id, server_id, plan_code, payer_discord_id),
            )
            self.cursor.execute(
                f"SELECT {_COLUMNS} FROM tbl_server_subscription WHERE server_id = ?", (server_id,)
            )
            row = self.cursor.fetchone()
            if not row or not ServerSubscriptionDTO(*row).is_entitled():
                self.cursor.execute(
                    "INSERT OR REPLACE INTO tbl_server_subscription "
                    "(server_id, plan_code, status, paypal_subscription_id, payer_discord_id, source) "
                    "VALUES (?, ?, ?, ?, ?, 'paypal')",
                    (server_id, plan_code, STATUS_PENDING, paypal_subscription_id, payer_discord_id),
                )
            ok = True
            return True
        except sqlite3.Error as e:
            logger.error(f"Error recording pending subscription: {e}")
            return False
        finally:
            self._finish(ok)

    def set_pending_plan(self, server_id: str, plan_code: Optional[str]) -> bool:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_server_subscription SET pending_plan_code = ?, "
                "updated_time = CURRENT_TIMESTAMP WHERE server_id = ?",
                (plan_code, server_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error saving plan change for {server_id}: {e}")
            return False
        finally:
            self.close_connection()

    def apply_remote(self, paypal_subscription_id: str, status: str, plan_code: Optional[str],
                     period_end: Optional[str], remote_time: Optional[str],
                     reason: Optional[str] = None, scheduled_plan_code: Optional[str] = None,
                     scheduled_time: Optional[str] = None) -> str:
        """Store the state PayPal reported for a subscription.

        `plan_code` is the plan in force now; `scheduled_plan_code` (with
        `scheduled_time`) is a confirmed downgrade that starts later.

        Returns "applied", "stale" (older than what is stored), "unknown" (not one
        of our subscriptions), "duplicate" (another subscription already serves the
        server and this one just became active) or "ignored".
        """
        ok = False
        try:
            self._transaction()
            result = self._apply_remote(paypal_subscription_id, status, plan_code, period_end,
                                        remote_time, reason, scheduled_plan_code, scheduled_time)
            ok = True
            return result
        finally:
            self._finish(ok)

    def _apply_remote(self, pid, status, plan_code, period_end, remote_time, reason,
                      scheduled_plan_code, scheduled_time) -> str:
        cur = self.cursor
        cur.execute("SELECT server_id, plan_code, revoked FROM tbl_paypal_subscription "
                    "WHERE paypal_subscription_id = ?", (pid,))
        ledger = cur.fetchone()
        if not ledger:
            return "unknown"
        server_id, ledger_plan, revoked = ledger
        now = utcnow()
        if revoked and status in (STATUS_ACTIVE, STATUS_PAST_DUE, STATUS_PENDING):
            status, period_end, reason = STATUS_CANCELLED, format_time(now), reason or "refund"
            scheduled_plan_code = scheduled_time = None
        plan_code = plan_code or ledger_plan
        remote_plan = scheduled_plan_code or plan_code
        if remote_plan != ledger_plan:
            cur.execute("UPDATE tbl_paypal_subscription SET plan_code = ? "
                        "WHERE paypal_subscription_id = ?", (remote_plan, pid))
        cur.execute(f"SELECT {_COLUMNS} FROM tbl_server_subscription WHERE server_id = ?",
                    (server_id,))
        row = cur.fetchone()
        current = ServerSubscriptionDTO(*row) if row else None

        if current and current.paypal_subscription_id == pid:
            stored, incoming = parse_time(current.remote_updated_time), parse_time(remote_time)
            if stored and incoming and incoming < stored:
                return "stale"
            cur.execute(
                "UPDATE tbl_server_subscription SET plan_code = ?, status = ?, "
                "current_period_end = COALESCE(?, current_period_end), "
                "pending_plan_code = CASE WHEN pending_plan_code = ? OR ? <> 'active' "
                "THEN NULL ELSE pending_plan_code END, "
                "scheduled_plan_code = ?, scheduled_time = ?, "
                "status_reason = ?, remote_updated_time = COALESCE(?, remote_updated_time), "
                "updated_time = CURRENT_TIMESTAMP WHERE server_id = ?",
                (plan_code, status, period_end, remote_plan, status, scheduled_plan_code,
                 scheduled_time, reason, remote_time, server_id),
            )
            return "applied"
        if current and current.is_legacy and current.is_entitled(now):
            # A migrated grant (no PayPal subscription) is replaced only once a paid one is active.
            if status not in (STATUS_ACTIVE, STATUS_PAST_DUE):
                return "ignored"
        elif current and current.status != STATUS_CANCELLED and current.is_entitled(now):
            return "duplicate" if status == STATUS_ACTIVE else "ignored"
        payer = (current.payer_discord_id if current else None)
        cur.execute(
            "INSERT OR REPLACE INTO tbl_server_subscription "
            "(server_id, plan_code, status, paypal_subscription_id, payer_discord_id, "
            "current_period_end, status_reason, source, remote_updated_time) "
            "VALUES (?, ?, ?, ?, COALESCE((SELECT payer_discord_id FROM tbl_paypal_subscription "
            "WHERE paypal_subscription_id = ?), ?), ?, ?, 'paypal', ?)",
            (server_id, plan_code, status, pid, pid, payer, period_end, reason, remote_time),
        )
        return "applied"

    def revoke(self, paypal_subscription_id: str, reason: str) -> Optional[str]:
        """Mark a subscription as never entitled again (refund). Returns its server id."""
        ok = False
        try:
            self._transaction()
            self.cursor.execute(
                "UPDATE tbl_paypal_subscription SET revoked = 1 WHERE paypal_subscription_id = ?",
                (paypal_subscription_id,),
            )
            if self.cursor.rowcount == 0:
                ok = True
                return None
            self.cursor.execute(
                "SELECT server_id FROM tbl_paypal_subscription WHERE paypal_subscription_id = ?",
                (paypal_subscription_id,),
            )
            server_id = self.cursor.fetchone()[0]
            self.cursor.execute(
                "UPDATE tbl_server_subscription SET status = ?, current_period_end = ?, "
                "status_reason = ?, pending_plan_code = NULL, scheduled_plan_code = NULL, "
                "scheduled_time = NULL, updated_time = CURRENT_TIMESTAMP "
                "WHERE server_id = ? AND paypal_subscription_id = ?",
                (STATUS_CANCELLED, format_time(utcnow()), reason, server_id, paypal_subscription_id),
            )
            ok = True
            return server_id
        except sqlite3.Error as e:
            logger.error(f"Error revoking subscription: {e}")
            return None
        finally:
            self._finish(ok)

    # -- legacy transition --------------------------------------------------
    def get_setting(self, key: str) -> Optional[str]:
        self.open_connection()
        try:
            self.cursor.execute("SELECT value FROM tbl_billing_setting WHERE key = ?", (key,))
            row = self.cursor.fetchone()
            return row[0] if row else None
        finally:
            self.close_connection()

    def start_legacy_transition(self, key: str, started_at: str, deadline: str,
                                actor: str) -> str:
        """Store the start time once and give every legacy grant without a deadline one.

        Returns the stored start time; an earlier start is never replaced, and
        existing deadlines are never changed.
        """
        ok = False
        try:
            self._transaction()
            cur = self.cursor
            cur.execute("INSERT OR IGNORE INTO tbl_billing_setting (key, value) VALUES (?, ?)",
                        (key, started_at))
            created = cur.rowcount == 1
            cur.execute("SELECT value FROM tbl_billing_setting WHERE key = ?", (key,))
            stored = cur.fetchone()[0]
            cur.execute(
                "UPDATE tbl_server_subscription SET legacy_expires_at = ?, "
                "updated_time = CURRENT_TIMESTAMP "
                "WHERE source = 'legacy' AND legacy_expires_at IS NULL",
                (deadline if created else _deadline_from(stored, deadline, started_at),),
            )
            if created or cur.rowcount:
                cur.execute(
                    "INSERT INTO tbl_billing_audit (server_id, actor, action, detail) "
                    "VALUES (NULL, ?, 'legacy_transition_started', ?)",
                    (actor, f"start={stored}; servers_given_deadline={cur.rowcount}"),
                )
            ok = True
            return stored
        finally:
            self._finish(ok)

    def extend_legacy(self, server_id: str, old_deadline: str, new_deadline: str,
                      actor: str, reason: str) -> bool:
        """Move one legacy deadline (only if it is still `old_deadline`) and audit it."""
        ok = False
        try:
            self._transaction()
            self.cursor.execute(
                "UPDATE tbl_server_subscription SET legacy_expires_at = ?, "
                "updated_time = CURRENT_TIMESTAMP "
                "WHERE server_id = ? AND source = 'legacy' AND legacy_expires_at = ?",
                (new_deadline, server_id, old_deadline),
            )
            if self.cursor.rowcount != 1:
                return False
            self.cursor.execute(
                "INSERT INTO tbl_billing_audit (server_id, actor, action, detail) "
                "VALUES (?, ?, 'legacy_extended', ?)",
                (server_id, actor, f"{old_deadline} -> {new_deadline}; reason: {reason}"),
            )
            ok = True
            return True
        finally:
            self._finish(ok)

    def list_audit(self, limit: int = 100) -> list:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT id, server_id, actor, action, detail, created_time FROM tbl_billing_audit "
                "ORDER BY id DESC LIMIT ?", (limit,),
            )
            keys = ("id", "server_id", "actor", "action", "detail", "created_time")
            return [dict(zip(keys, row)) for row in self.cursor.fetchall()]
        finally:
            self.close_connection()

    def reminders_for(self, server_id: str, deadline: str) -> set:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT days_before FROM tbl_legacy_reminder WHERE server_id = ? AND deadline = ?",
                (server_id, deadline),
            )
            return {row[0] for row in self.cursor.fetchall()}
        finally:
            self.close_connection()

    def record_reminder(self, server_id: str, deadline: str, days_before: int, status: str) -> bool:
        """True when this call stored the reminder (so it is sent at most once)."""
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO tbl_legacy_reminder (server_id, deadline, days_before, status) "
                "VALUES (?, ?, ?, ?)", (server_id, deadline, days_before, status),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        finally:
            self.close_connection()

    def update_reminder_status(self, server_id: str, deadline: str, days_before: int,
                               status: str) -> None:
        self.open_connection()
        try:
            self.cursor.execute(
                "UPDATE tbl_legacy_reminder SET status = ? "
                "WHERE server_id = ? AND deadline = ? AND days_before = ?",
                (status, server_id, deadline, days_before),
            )
            self.connection.commit()
        finally:
            self.close_connection()

    # -- webhook bookkeeping --------------------------------------------
    def is_event_processed(self, event_id: str) -> bool:
        self.open_connection()
        try:
            self.cursor.execute("SELECT 1 FROM tbl_paypal_event WHERE event_id = ?", (event_id,))
            return self.cursor.fetchone() is not None
        finally:
            self.close_connection()

    def record_event(self, event_id: str, event_type: str, resource_id: Optional[str]) -> bool:
        """True when this call stored the event (False: it was already stored)."""
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO tbl_paypal_event (event_id, event_type, resource_id) "
                "VALUES (?, ?, ?)", (event_id, event_type, resource_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error recording webhook event: {e}")
            return False
        finally:
            self.close_connection()

    def record_transaction(self, transaction_id: str, paypal_subscription_id: Optional[str],
                           server_id: Optional[str], kind: str, amount: Optional[str],
                           currency: Optional[str], parent_transaction_id: Optional[str],
                           event_id: Optional[str]) -> bool:
        """True when the transaction is new. A repeated id is never recorded twice."""
        self.open_connection()
        try:
            self.cursor.execute(
                "INSERT OR IGNORE INTO tbl_payment_transaction (transaction_id, "
                "paypal_subscription_id, server_id, kind, amount, currency, "
                "parent_transaction_id, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (transaction_id, paypal_subscription_id, server_id, kind, amount, currency,
                 parent_transaction_id, event_id),
            )
            self.connection.commit()
            return self.cursor.rowcount > 0
        except sqlite3.Error as e:
            logger.error(f"Error recording transaction: {e}")
            return False
        finally:
            self.close_connection()

    def get_transaction(self, transaction_id: str) -> Optional[dict]:
        self.open_connection()
        try:
            self.cursor.execute(
                "SELECT transaction_id, paypal_subscription_id, server_id, kind "
                "FROM tbl_payment_transaction WHERE transaction_id = ?", (transaction_id,),
            )
            row = self.cursor.fetchone()
            keys = ("transaction_id", "paypal_subscription_id", "server_id", "kind")
            return dict(zip(keys, row)) if row else None
        finally:
            self.close_connection()


def _deadline_from(stored_start: str, fallback: str, requested_start: str) -> str:
    """Deadline for a legacy grant that had none when the transition already started:
    the same 60-day window measured from the stored start, never from a later call."""
    start, requested = parse_time(stored_start), parse_time(requested_start)
    end = parse_time(fallback)
    if not (start and requested and end):
        return fallback
    return format_time(start + (end - requested))
