"""Owner billing decisions: plan catalog, plan changes, legacy transition, discounts.

PayPal is replaced by the in-memory fake from test_paypal_billing.
"""
import asyncio
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
try:
    from tests._support import isolate_database
    from tests.test_paypal_billing import PAYPAL_ENV, BillingTestCase, FakePayPal, iso, open_plans
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database
    from test_paypal_billing import PAYPAL_ENV, BillingTestCase, FakePayPal, iso, open_plans

LIVE_ENV = {**PAYPAL_ENV, "PAYPAL_MODE": "live"}


def utc(**delta):
    return datetime.now(timezone.utc) + timedelta(**delta)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        isolate_database()

    def test_catalog_matches_owner_decision(self):
        from bll.plan_bll import PlanBLL
        plans = {p.plan_code: p for p in PlanBLL().get_all_plans()}
        got = {code: (p.max_feeds, p.update_interval_seconds, p.price, p.currency,
                      p.billing_interval, p.billing_interval_count)
               for code, p in plans.items()}
        self.assertEqual(got["free"], (3, 86400, 0, "USD", "", 1))
        self.assertEqual(got["pro"], (5, 6 * 3600, 1.0, "USD", "MONTH", 3))
        self.assertEqual(got["plush"], (10, 15 * 60, 5.0, "USD", "MONTH", 3))

    def test_no_plan_is_sold_before_admin_enters_verified_paypal_plan_id(self):
        from bll.plan_bll import PlanBLL
        self.assertFalse(any(p.is_purchasable() for p in PlanBLL().get_all_plans()))
        open_plans()
        self.assertTrue(PlanBLL().get_plan("pro").is_purchasable())
        self.assertFalse(PlanBLL().get_plan("free").is_purchasable())

    def test_catalog_migration_runs_once_and_keeps_admin_edits(self):
        from bll.plan_bll import PlanBLL
        from bll.singleton import Singleton
        from dal.plan_dal import PlanDAL
        pro = PlanBLL().get_plan("pro")
        pro.max_feeds = 42
        PlanBLL().update_plan(pro)
        Singleton._instances.clear()
        PlanDAL()  # start-up again
        self.assertEqual(PlanBLL().get_plan("pro").max_feeds, 42)

    def test_existing_database_gets_the_new_catalog(self):
        import dal.base_dal as base_dal
        conn = sqlite3.connect(base_dal.db_path)
        conn.executescript("""
            CREATE TABLE tbl_plan(plan_code TEXT PRIMARY KEY, name TEXT NOT NULL,
                description TEXT DEFAULT '', price REAL NOT NULL DEFAULT 0,
                duration_days INTEGER NOT NULL DEFAULT 30, is_active INTEGER NOT NULL DEFAULT 1,
                created_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                max_servers INTEGER NOT NULL DEFAULT 0, max_feeds INTEGER NOT NULL DEFAULT 0,
                update_interval_seconds INTEGER NOT NULL DEFAULT 0);
            INSERT INTO tbl_plan (plan_code, name, price, duration_days, max_servers, max_feeds,
                update_interval_seconds) VALUES ('free','Free',0,0,3,5,86400), ('pro','Pro',0,30,20,100,60);
        """)
        conn.commit()
        conn.close()
        from bll.plan_bll import PlanBLL
        self.assertEqual(PlanBLL().get_plan("free").max_feeds, 3)
        pro = PlanBLL().get_plan("pro")
        self.assertEqual((pro.max_feeds, pro.update_interval_seconds, pro.price), (5, 21600, 1.0))
        self.assertIsNotNone(PlanBLL().get_plan("plush"))

    def test_paypal_plan_with_other_cycle_length_is_refused(self):
        from services.paypal_client import PayPalClient, PayPalError
        client = PayPalClient()
        remote = {"status": "ACTIVE", "billing_cycles": [{
            "tenure_type": "REGULAR", "frequency": {"interval_unit": "MONTH", "interval_count": 1},
            "pricing_scheme": {"fixed_price": {"value": "1.00", "currency_code": "USD"}}}]}
        with patch.object(client, "get_plan", return_value=remote):
            with self.assertRaises(PayPalError):
                client.verify_plan("P-PRO", 1.0, "USD", "MONTH", 3)
            remote["billing_cycles"][0]["frequency"]["interval_count"] = 3
            client.verify_plan("P-PRO", 1.0, "USD", "MONTH", 3)  # matches: no error

    def test_admin_form_validates_cycle_length(self):
        from web.app import app
        from bll.plan_bll import PlanBLL
        app.config.update(TESTING=True, SECRET_KEY="catalog")
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["admin"] = "root"
            sess["csrf_token"] = "t"
        base = {"csrf_token": "t", "name": "Pro", "price": "1", "max_feeds": "5",
                "update_interval_minutes": "360", "billing_interval": "YEAR"}
        client.post("/admin/plans/pro", data={**base, "billing_interval_count": "3"})
        self.assertEqual(PlanBLL().get_plan("pro").billing_interval, "MONTH")  # refused
        client.post("/admin/plans/pro", data={**base, "billing_interval": "MONTH",
                                              "billing_interval_count": "3"})
        self.assertEqual(PlanBLL().get_plan("pro").billing_interval_count, 3)


class PlanChangeTests(BillingTestCase):
    def active(self, plan="pro", plan_id="P-PRO", next_days=30):
        sid = self.subscribe(plan=plan)
        self.paypal.activate(sid, plan_id=plan_id, next_days=next_days)
        self.bll.sync_subscription(sid)
        return sid

    def test_upgrade_and_downgrade_are_off_by_default(self):
        from bll.server_subscription_bll import BillingError
        self.active()
        with self.assertRaises(BillingError) as ctx:
            self.bll.change_plan("g1", "plush", "r", "c")
        self.assertEqual(ctx.exception.code, "upgrade_unavailable")
        self.assertEqual(self.paypal.revised, [])
        isolate_database()
        self.setUp()
        self.active(plan="plush", plan_id="P-PLUSH")
        with self.assertRaises(BillingError) as ctx:
            self.bll.change_plan("g1", "pro", "r", "c")
        self.assertEqual(ctx.exception.code, "downgrade_unavailable")
        self.assertEqual(self.paypal.revised, [])

    def test_confirmed_downgrade_applies_from_next_renewal_only(self):
        from bll.quota_bll import QuotaBLL
        sid = self.active(plan="plush", plan_id="P-PLUSH", next_days=20)
        with patch.dict("os.environ", {"BILLING_DOWNGRADE_ENABLED": "1"}):
            self.bll.change_plan("g1", "pro", "r", "c")
        self.assertEqual(self.paypal.revised, [(sid, "P-PRO")])
        # PayPal confirms the revision (buyer re-approved).
        self.paypal.activate(sid, plan_id="P-PRO", next_days=20)
        self.bll.handle_event(self.event("WH-D", "BILLING.SUBSCRIPTION.UPDATED", {"id": sid}))
        sub = self.bll.get("g1")
        self.assertEqual((sub.plan_code, sub.scheduled_plan_code), ("plush", "pro"))
        # No reduction mid-cycle ...
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "plush")
        # ... the lower plan starts at the end of the paid period.
        self.assertEqual(sub.entitled_plan_code(utc(days=21)), "pro")
        # A repeated webhook keeps the same schedule.
        self.paypal.subscriptions[sid]["update_time"] = self.paypal.tick()
        self.bll.sync_subscription(sid)
        self.assertEqual(self.bll.get("g1").scheduled_time, sub.scheduled_time)

    def test_cancel_and_resubscribe_cannot_bypass_the_schedule(self):
        from bll.server_subscription_bll import BillingError
        self.active(plan="plush", plan_id="P-PLUSH")
        self.bll.cancel("g1")
        with self.assertRaises(BillingError) as ctx:
            self.subscribe(plan="pro")
        self.assertEqual(ctx.exception.code, "current_plan_running")

    def test_cancelling_a_suspended_subscription_does_not_restore_the_plan(self):
        from bll.quota_bll import QuotaBLL
        from bll.server_subscription_bll import BillingError
        sid = self.active()
        self.paypal.subscriptions[sid].update(status="SUSPENDED", update_time=self.paypal.tick())
        self.bll.sync_subscription(sid)
        with self.assertRaises(BillingError) as ctx:
            self.subscribe(plan="plush")
        self.assertEqual(ctx.exception.code, "subscription_suspended")
        self.bll.cancel("g1")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")

    def test_billing_page_explains_why_change_is_closed(self):
        from bll.user_bll import UserBLL
        from dto.user_dto import UserDTO
        from web.app import app
        self.active()
        UserBLL().save_user(UserDTO("u1", "user1"))
        app.config.update(TESTING=True, SECRET_KEY="policy")
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["user"] = {"discord_id": "u1", "username": "user1"}
            sess["auth_session_id"] = "x"
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}), \
                patch("web.app._admin_guilds", return_value=[{"id": "g1", "name": "G", "icon": None, "level": "owner"}]):
            html = client.get("/guilds/g1/billing").get_data(as_text=True)
            self.assertIn("Nâng gói chưa mở", html)
            self.assertNotIn('value="change"', html)
            with patch.dict("os.environ", {"BILLING_UPGRADE_ENABLED": "1"}):
                html = client.get("/guilds/g1/billing").get_data(as_text=True)
            self.assertIn('value="change"', html)


class LegacyTransitionTests(unittest.TestCase):
    def setUp(self):
        self.path = isolate_database()
        from bll.legacy_plan_bll import LegacyPlanBLL
        from dal.server_subscription_dal import ServerSubscriptionDAL
        ServerSubscriptionDAL()
        conn = sqlite3.connect(self.path)
        conn.executemany(
            "INSERT INTO tbl_server_subscription (server_id, plan_code, status, payer_discord_id, source) "
            "VALUES (?, 'pro', 'active', ?, 'legacy')", [("s1", "111"), ("s2", "222")])
        conn.commit()
        conn.close()
        open_plans()
        self.legacy = LegacyPlanBLL()

    def sub(self, server="s1"):
        from bll.server_subscription_bll import ServerSubscriptionBLL
        return ServerSubscriptionBLL().get(server)

    def start(self, now=None):
        with patch.dict("os.environ", LIVE_ENV):
            return self.legacy.start_transition("admin:root", now=now)

    def test_free_without_deadline_until_production_is_ready(self):
        from bll.quota_bll import QuotaBLL
        from bll.server_subscription_bll import BillingError
        self.assertEqual(QuotaBLL().effective_plan("s1").plan_code, "pro")
        self.assertIsNone(self.sub().legacy_expires_at)
        self.assertEqual(self.legacy.due_reminders(), [])
        with patch.dict("os.environ", PAYPAL_ENV):  # sandbox
            with self.assertRaises(BillingError) as ctx:
                self.legacy.start_transition("admin:root")
        self.assertEqual(ctx.exception.code, "production_not_ready")
        self.assertIsNone(self.legacy.transition_started_at())

    def test_deadline_is_60_days_from_start_and_never_reset(self):
        from dal.server_subscription_dal import ServerSubscriptionDAL
        from dto.server_subscription_dto import parse_time
        start = utc(days=-3)
        stored = self.start(now=start)
        deadline = self.sub().legacy_expires_at
        self.assertEqual(parse_time(deadline) - parse_time(stored), timedelta(days=60))
        # Starting again and re-running the migration keep the first deadline.
        self.assertEqual(self.start(), stored)
        ServerSubscriptionDAL().rerun_legacy_migration()
        from bll.singleton import Singleton
        Singleton._instances.clear()
        ServerSubscriptionDAL()
        self.assertEqual(self.sub().legacy_expires_at, deadline)

    def test_after_deadline_server_is_free_and_nothing_is_charged(self):
        from bll.quota_bll import QuotaBLL
        self.start(now=utc(days=-61))
        self.assertEqual(QuotaBLL().effective_plan("s1").plan_code, "free")
        self.assertEqual(self.sub().display_status(), "expired")
        conn = sqlite3.connect(self.path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM tbl_paypal_subscription").fetchone()[0], 0)
        conn.close()

    def test_reminders_at_30_7_1_days_once_each(self):
        self.start(now=utc(days=-31))  # 29 days left
        due = self.legacy.due_reminders()
        self.assertEqual(sorted((r["server_id"], r["days_before"]) for r in due),
                         [("s1", 30), ("s2", 30)])
        for reminder in due:
            self.assertTrue(self.legacy.claim_reminder(reminder))
            self.legacy.finish_reminder(reminder, "sent")
        self.assertEqual(self.legacy.due_reminders(), [])
        due = self.legacy.due_reminders(now=utc(days=24))  # 5 days left
        self.assertEqual({r["days_before"] for r in due}, {7})
        due = self.legacy.due_reminders(now=utc(days=28, hours=12))  # under 1 day left
        self.assertEqual({r["days_before"] for r in due}, {1})

    def test_missed_reminders_send_only_the_nearest_one(self):
        self.start(now=utc(days=-55))  # 5 days left, nothing sent yet
        reminder = next(r for r in self.legacy.due_reminders() if r["server_id"] == "s1")
        self.assertEqual((reminder["days_before"], reminder["skipped"]), (7, [30]))
        self.assertTrue(self.legacy.claim_reminder(reminder))
        self.assertFalse(self.legacy.claim_reminder(reminder))  # never twice

    def test_admin_extension_requires_reason_and_is_audited(self):
        from bll.server_subscription_bll import BillingError
        from dto.server_subscription_dto import parse_time
        with self.assertRaises(BillingError) as ctx:
            self.legacy.extend("s1", 10, "x", "admin:root")
        self.assertEqual(ctx.exception.code, "transition_not_started")
        self.start()
        old = parse_time(self.sub().legacy_expires_at)
        for days, reason, code in ((10, "  ", "reason_required"), (0, "ok", "invalid_days"),
                                   (366, "ok", "invalid_days")):
            with self.assertRaises(BillingError) as ctx:
                self.legacy.extend("s1", days, reason, "admin:root")
            self.assertEqual(ctx.exception.code, code)
        new = self.legacy.extend("s1", 14, "Customer asked for more time", "admin:root")
        self.assertEqual(parse_time(new) - old, timedelta(days=14))
        entry = self.legacy.audit_log()[0]
        self.assertEqual((entry["action"], entry["server_id"], entry["actor"]),
                         ("legacy_extended", "s1", "admin:root"))
        self.assertIn("Customer asked for more time", entry["detail"])

    def test_admin_page_start_and_extend(self):
        from web.app import app
        app.config.update(TESTING=True, SECRET_KEY="legacy-admin")
        client = app.test_client()
        self.assertEqual(client.get("/admin/billing").status_code, 302)  # admins only
        with client.session_transaction() as sess:
            sess["admin"] = "root"
            sess["csrf_token"] = "t"
        html = client.get("/admin/billing").get_data(as_text=True)
        self.assertIn("PAYPAL_MODE", html)  # sandbox: start is blocked and explained
        self.assertEqual(client.post("/admin/billing", data={"action": "start_transition"}).status_code, 400)
        with patch.dict("os.environ", LIVE_ENV):
            client.post("/admin/billing", data={"csrf_token": "t", "action": "start_transition"})
        self.assertIsNotNone(self.sub().legacy_expires_at)
        client.post("/admin/billing", data={"csrf_token": "t", "action": "extend", "server_id": "s1",
                                            "days": "7", "reason": "Support ticket 12"})
        html = client.get("/admin/billing").get_data(as_text=True)
        self.assertIn("Support ticket 12", html)

    def test_bot_sends_each_reminder_once(self):
        from cogs.events import Events
        self.start(now=utc(days=-31))
        user = Mock(send=AsyncMock())
        bot = Mock(get_guild=Mock(return_value=Mock(name="guild")), get_user=Mock(return_value=user))
        cog = Events.__new__(Events)
        cog.bot = bot
        cog._last_reminder_check = 0.0
        asyncio.run(cog.send_legacy_reminders())
        self.assertEqual(user.send.await_count, 2)  # s1 and s2
        self.assertIn("will not be charged automatically", user.send.await_args.args[0])
        cog._last_reminder_check = 0.0
        asyncio.run(cog.send_legacy_reminders())
        self.assertEqual(user.send.await_count, 2)


if __name__ == "__main__":
    unittest.main()
