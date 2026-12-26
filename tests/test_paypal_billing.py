"""Server plans paid with PayPal Subscriptions.

PayPal is replaced by FakePayPal: no network and no credentials are used.
"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database

PAYPAL_ENV = {"PAYPAL_CLIENT_ID": "test-client", "PAYPAL_CLIENT_SECRET": "test-secret",
              "PAYPAL_WEBHOOK_ID": "WH-TEST", "PAYPAL_MODE": "sandbox"}


def iso(delta_days=0, delta_seconds=0):
    moment = datetime.now(timezone.utc) + timedelta(days=delta_days, seconds=delta_seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakePayPal:
    """In-memory stand-in for services.paypal_client.PayPalClient."""

    def __init__(self):
        self.subscriptions = {}
        self.cancelled = []
        self.revised = []
        self.valid_signature = True
        self.counter = 0
        self.plans = {}
        self.clock = 0  # PayPal's update_time only moves forward

    def tick(self):
        self.clock += 1
        return iso(delta_seconds=self.clock)

    def verify_plan(self, plan_id, price, currency, interval, interval_count=1):
        from services.paypal_client import PayPalError
        remote = self.plans.get(plan_id)
        if not remote or remote != (float(price), currency, interval, int(interval_count)):
            raise PayPalError("plan mismatch")

    def create_subscription(self, plan_id, custom_id, return_url, cancel_url, request_id):
        self.counter += 1
        sid = f"I-SUB{self.counter}"
        self.subscriptions[sid] = {"id": sid, "plan_id": plan_id, "status": "APPROVAL_PENDING",
                                   "custom_id": custom_id, "update_time": self.tick()}
        return {"id": sid, "approve_url": f"https://www.sandbox.paypal.com/approve/{sid}"}

    def get_subscription(self, sid):
        return dict(self.subscriptions[sid])

    def cancel_subscription(self, sid, reason):
        self.cancelled.append(sid)
        if sid in self.subscriptions:
            self.subscriptions[sid].update(status="CANCELLED", update_time=self.tick())

    def revise_subscription(self, sid, plan_id, return_url, cancel_url):
        self.revised.append((sid, plan_id))
        return f"https://www.sandbox.paypal.com/revise/{sid}"

    def verify_webhook(self, headers, raw_body):
        return self.valid_signature

    # helpers to move PayPal state like a buyer / PayPal would
    def activate(self, sid, next_days=30, plan_id=None, **billing):
        sub = self.subscriptions[sid]
        sub.update(status="ACTIVE", update_time=self.tick())
        if plan_id:
            sub["plan_id"] = plan_id
        sub["billing_info"] = {"next_billing_time": iso(next_days), **billing}


def open_plans():
    from bll.plan_bll import PlanBLL
    for code, plan_id in (("pro", "P-PRO"), ("plush", "P-PLUSH")):
        plan = PlanBLL().get_plan(code)
        plan.paypal_plan_id = plan_id
        PlanBLL().update_plan(plan)


class BillingTestCase(unittest.TestCase):
    def setUp(self):
        isolate_database()
        self.env = patch.dict("os.environ", PAYPAL_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        from bll.server_subscription_bll import ServerSubscriptionBLL
        # The seeded catalog (pro 1 USD / plush 5 USD every 3 months) opens for
        # purchase once an admin enters the PayPal plan ids.
        open_plans()
        self.paypal = FakePayPal()
        self.paypal.plans = {"P-PRO": (1.0, "USD", "MONTH", 3), "P-PLUSH": (5.0, "USD", "MONTH", 3)}
        self.bll = ServerSubscriptionBLL()
        self.bll.set_client(self.paypal)

    def subscribe(self, server="g1", plan="pro"):
        self.bll.start_subscription(server, plan, "u1", "https://app/return", "https://app/cancel")
        return f"I-SUB{self.paypal.counter}"

    def event(self, event_id, event_type, resource):
        return {"id": event_id, "event_type": event_type, "resource": resource}


class SubscriptionLifecycleTests(BillingTestCase):
    def test_create_subscription_is_pending_and_grants_nothing(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        sub = self.bll.get("g1")
        self.assertEqual((sub.status, sub.paypal_subscription_id, sub.plan_code), ("pending", sid, "pro"))
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")

    def test_activation_only_after_backend_reads_paypal(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        # Buyer returns from PayPal but PayPal still says APPROVAL_PENDING: no entitlement.
        self.bll.sync_billing_return("g1", sid)
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")
        self.paypal.activate(sid)
        self.bll.sync_billing_return("g1", sid)
        self.assertEqual(self.bll.get("g1").status, "active")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "pro")
        self.assertEqual(QuotaBLL().effective_plan("g2").plan_code, "free")  # per server

    def test_return_for_another_servers_subscription_is_refused(self):
        from bll.server_subscription_bll import BillingError
        sid = self.subscribe("g1")
        with self.assertRaises(BillingError):
            self.bll.sync_billing_return("g2", sid)

    def test_unpurchasable_plan_and_price_from_catalog_only(self):
        from bll.plan_bll import PlanBLL
        from bll.server_subscription_bll import BillingError
        with self.assertRaises(BillingError) as ctx:
            self.bll.start_subscription("g1", "free", "u1", "r", "c")
        self.assertEqual(ctx.exception.code, "plan_unavailable")
        # PayPal plan no longer matches the catalog price: refuse instead of charging another price.
        pro = PlanBLL().get_plan("pro")
        pro.price = 5.0
        PlanBLL().update_plan(pro)
        with self.assertRaises(BillingError) as ctx:
            self.subscribe()
        self.assertEqual(ctx.exception.code, "paypal_error")

    def test_not_configured(self):
        from bll.server_subscription_bll import BillingError
        with patch.dict("os.environ", {"PAYPAL_CLIENT_ID": ""}):
            with self.assertRaises(BillingError) as ctx:
                self.subscribe()
        self.assertEqual(ctx.exception.code, "not_configured")

    def test_cannot_subscribe_twice(self):
        from bll.server_subscription_bll import BillingError
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        with self.assertRaises(BillingError) as ctx:
            self.subscribe()
        self.assertEqual(ctx.exception.code, "already_subscribed")

    def test_cancel_keeps_plan_until_period_end_then_expires(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        self.paypal.activate(sid, next_days=10)
        self.bll.sync_subscription(sid)
        sub = self.bll.cancel("g1")
        self.assertIn(sid, self.paypal.cancelled)
        self.assertEqual(sub.status, "cancelled")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "pro")
        later = datetime.now(timezone.utc) + timedelta(days=11)
        self.assertFalse(sub.is_entitled(later))
        self.assertEqual(sub.display_status(later), "expired")

    def test_payment_failed_marks_past_due_but_keeps_plan(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        self.paypal.activate(sid, last_payment={"time": iso(-30)},
                             last_failed_payment={"time": iso(-1)})
        self.bll.handle_event(self.event("WH-F1", "BILLING.SUBSCRIPTION.PAYMENT.FAILED", {"id": sid}))
        self.assertEqual(self.bll.get("g1").status, "past_due")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "pro")

    def test_suspended_and_expired_fall_back_to_free(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        self.paypal.subscriptions[sid].update(status="SUSPENDED", update_time=self.paypal.tick())
        self.bll.handle_event(self.event("WH-S", "BILLING.SUBSCRIPTION.SUSPENDED", {"id": sid}))
        self.assertEqual(self.bll.get("g1").status, "suspended")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")
        self.paypal.subscriptions[sid].update(status="EXPIRED", update_time=self.paypal.tick())
        self.bll.handle_event(self.event("WH-E", "BILLING.SUBSCRIPTION.EXPIRED", {"id": sid}))
        self.assertEqual(self.bll.get("g1").status, "expired")

    def test_upgrade_waits_for_paypal_then_applies_immediately(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        with patch.dict("os.environ", {"BILLING_UPGRADE_ENABLED": "1"}):
            url = self.bll.change_plan("g1", "plush", "https://app/return", "https://app/cancel")
        self.assertTrue(url.startswith("https://www.sandbox.paypal.com/"))
        self.assertEqual(self.paypal.revised, [(sid, "P-PLUSH")])
        self.assertEqual(self.bll.get("g1").pending_plan_code, "plush")
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "pro")  # not yet approved
        self.paypal.activate(sid, plan_id="P-PLUSH")
        self.bll.handle_event(self.event("WH-U", "BILLING.SUBSCRIPTION.UPDATED", {"id": sid}))
        sub = self.bll.get("g1")
        self.assertEqual((sub.plan_code, sub.pending_plan_code, sub.scheduled_plan_code),
                         ("plush", None, None))
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "plush")

    def test_downgrade_keeps_existing_feeds(self):
        from bll.channel_bll import ChannelBLL
        from bll.feed_bll import FeedBLL
        from bll.quota_bll import QuotaBLL
        from bll.server_bll import ServerBLL
        from dto.channel_dto import ChannelDTO
        from dto.feed_dto import FeedDTO
        from dto.server_dto import ServerDTO
        sid = self.subscribe(plan="plush")
        self.paypal.activate(sid, plan_id="P-PLUSH")
        self.bll.sync_subscription(sid)
        ServerBLL().insert_server(ServerDTO("g1", "G1"))
        ChannelBLL().insert_channel(ChannelDTO("c1", "g1", "news"))
        for n in range(7):
            result, _ = QuotaBLL().add_feed(FeedDTO("https://s/", f"https://s/rss{n}", "t", "", "", "", "c1"), "g1")
            self.assertEqual(result, "ok")
        self.paypal.subscriptions[sid].update(status="EXPIRED", update_time=self.paypal.tick())
        self.bll.sync_subscription(sid)
        self.assertEqual(FeedBLL().count_active_feeds_in_server("g1"), 7)
        result, denial = QuotaBLL().add_feed(FeedDTO("https://s/", "https://s/rss99", "t", "", "", "", "c1"), "g1")
        self.assertEqual((result, denial.limit, denial.plan_name), ("limit", 3, "Free"))
        # Feeds keep their settings but run at the Free cadence: no paid rights after expiry.
        self.assertEqual(QuotaBLL().update_interval_for_server("g1"), 86400)


class WebhookTests(BillingTestCase):
    def test_duplicate_event_is_processed_once_and_payment_recorded_once(self):
        import sqlite3
        import dal.base_dal as base_dal
        sid = self.subscribe()
        self.paypal.activate(sid)
        sale = {"id": "SALE-1", "billing_agreement_id": sid,
                "amount": {"total": "9.99", "currency": "USD"}}
        first = self.bll.handle_event(self.event("WH-1", "PAYMENT.SALE.COMPLETED", sale))
        again = self.bll.handle_event(self.event("WH-1", "PAYMENT.SALE.COMPLETED", sale))
        # PayPal may also resend the same sale under a new event id.
        self.bll.handle_event(self.event("WH-2", "PAYMENT.SALE.COMPLETED", sale))
        self.assertEqual((first, again), ("processed", "duplicate"))
        conn = sqlite3.connect(base_dal.db_path)
        count = conn.execute("SELECT COUNT(*) FROM tbl_payment_transaction").fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)
        self.assertEqual(self.bll.get("g1").status, "active")

    def test_out_of_order_events_use_paypal_state(self):
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        self.paypal.subscriptions[sid].update(status="CANCELLED", update_time=self.paypal.tick())
        # A late "ACTIVATED" event arrives after the cancellation: state comes from PayPal.
        self.bll.handle_event(self.event("WH-LATE", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid}))
        self.assertEqual(self.bll.get("g1").status, "cancelled")

    def test_stale_remote_state_is_ignored(self):
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        self.paypal.subscriptions[sid].update(status="SUSPENDED", update_time=iso(-5))
        self.bll.sync_subscription(sid)
        self.assertEqual(self.bll.get("g1").status, "active")

    def test_unknown_subscription_is_ignored(self):
        self.paypal.subscriptions["I-OTHER"] = {"id": "I-OTHER", "status": "ACTIVE"}
        self.bll.handle_event(self.event("WH-X", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": "I-OTHER"}))
        self.assertIsNone(self.bll.get("g1"))

    def test_refund_downgrades_immediately_and_stays_down(self):
        from bll.quota_bll import QuotaBLL
        sid = self.subscribe()
        self.paypal.activate(sid)
        sale = {"id": "SALE-9", "billing_agreement_id": sid, "amount": {"total": "9.99", "currency": "USD"}}
        self.bll.handle_event(self.event("WH-P", "PAYMENT.SALE.COMPLETED", sale))
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "pro")
        refund = {"id": "REF-1", "sale_id": "SALE-9", "amount": {"total": "9.99", "currency": "USD"}}
        self.bll.handle_event(self.event("WH-R", "PAYMENT.SALE.REFUNDED", refund))
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")
        self.assertIn(sid, self.paypal.cancelled)
        # Even if PayPal still reports ACTIVE, a refunded subscription grants nothing.
        self.paypal.subscriptions[sid].update(status="ACTIVE", update_time=self.paypal.tick())
        self.bll.sync_subscription(sid)
        self.assertEqual(QuotaBLL().effective_plan("g1").plan_code, "free")

    def test_failed_processing_is_not_recorded_so_paypal_retries(self):
        from services.paypal_client import PayPalError
        sid = self.subscribe()
        with patch.object(self.paypal, "get_subscription", side_effect=PayPalError("down")):
            with self.assertRaises(PayPalError):
                self.bll.handle_event(self.event("WH-RETRY", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid}))
        self.paypal.activate(sid)
        self.assertEqual(
            self.bll.handle_event(self.event("WH-RETRY", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid})),
            "processed")
        self.assertEqual(self.bll.get("g1").status, "active")


class WebhookEndpointTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        from web.app import app
        app.config.update(TESTING=True, SECRET_KEY="paypal-tests")
        self.client = app.test_client()

    def post(self, event):
        return self.client.post("/paypal/webhook", data=json.dumps(event),
                                content_type="application/json")

    def test_invalid_signature_is_rejected_and_changes_nothing(self):
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.paypal.valid_signature = False
        response = self.post(self.event("WH-BAD", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.bll.get("g1").status, "pending")

    def test_valid_signature_activates_and_duplicate_is_acknowledged(self):
        sid = self.subscribe()
        self.paypal.activate(sid)
        event = self.event("WH-OK", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid})
        self.assertEqual(self.post(event).get_json(), {"status": "processed"})
        self.assertEqual(self.post(event).get_json(), {"status": "duplicate"})
        self.assertEqual(self.bll.get("g1").status, "active")

    def test_malformed_body_is_rejected(self):
        response = self.client.post("/paypal/webhook", data=b"not json", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_paypal_outage_returns_5xx(self):
        from services.paypal_client import PayPalError
        sid = self.subscribe()
        with patch.object(self.paypal, "get_subscription", side_effect=PayPalError("down")):
            response = self.post(self.event("WH-DOWN", "BILLING.SUBSCRIPTION.ACTIVATED", {"id": sid}))
        self.assertEqual(response.status_code, 500)


class SignatureVerificationTests(unittest.TestCase):
    """PayPalClient.verify_webhook sends the raw event body to PayPal and fails closed."""

    def setUp(self):
        self.env = patch.dict("os.environ", PAYPAL_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _client(self, verification_status="SUCCESS"):
        from services.paypal_client import PayPalClient
        client = PayPalClient()
        client._token, client._token_expiry = "token", 1e12
        response = unittest.mock.Mock(status_code=200, content=b"x", headers={})
        response.json.return_value = {"verification_status": verification_status}
        return client, response

    def test_success_and_payload(self):
        client, response = self._client()
        raw = b'{"id":"WH-1","event_type":"X","resource":{"amount":"1.10"}}'
        with patch("services.paypal_client.requests.request", return_value=response) as call:
            self.assertTrue(client.verify_webhook({"Paypal-Transmission-Id": "t"}, raw))
        sent = call.call_args.kwargs["data"]
        self.assertTrue(sent.endswith(raw + b"}"))
        body = json.loads(sent)
        self.assertEqual((body["webhook_id"], body["transmission_id"]), ("WH-TEST", "t"))
        self.assertTrue(call.call_args.args[1].startswith("https://api-m.sandbox.paypal.com/"))

    def test_failure_status(self):
        client, response = self._client("FAILURE")
        with patch("services.paypal_client.requests.request", return_value=response):
            self.assertFalse(client.verify_webhook({}, b"{}"))

    def test_missing_webhook_id_fails_closed(self):
        client, _ = self._client()
        with patch.dict("os.environ", {"PAYPAL_WEBHOOK_ID": ""}), \
                patch("services.paypal_client.requests.request") as call:
            self.assertFalse(client.verify_webhook({}, b"{}"))
        call.assert_not_called()


class BillingPermissionTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        from bll.user_bll import UserBLL
        from dto.user_dto import UserDTO
        from web.app import app
        UserBLL().save_user(UserDTO("u1", "user1"))
        app.config.update(TESTING=True, SECRET_KEY="paypal-perm")
        self.client = app.test_client()
        with self.client.session_transaction() as sess:
            sess["user"] = {"discord_id": "u1", "username": "user1"}
            sess["auth_session_id"] = "x"
            sess["csrf_token"] = "t"

    def guilds(self, level):
        rows = [] if level is None else [{"id": "g1", "name": "Guild One", "icon": None, "level": level}]
        return patch("web.app._admin_guilds", return_value=rows)

    def request(self, level, method="get", data=None, path="/guilds/g1/billing"):
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}), \
                self.guilds(level):
            if method == "post":
                return self.client.post(path, data={"csrf_token": "t", **(data or {})})
            return self.client.get(path)

    def test_feed_managers_of_every_level_may_subscribe(self):
        for level in ("owner", "admin", "feed_manager"):
            with self.subTest(level=level):
                isolate_database()
                self.setUp()
                response = self.request(level, "post", {"action": "subscribe", "plan_code": "pro"})
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.headers["Location"].startswith("https://www.sandbox.paypal.com/"))
                self.assertEqual(self.bll.get("g1").payer_discord_id, "u1")

    def test_user_without_feed_access_cannot_see_or_change_billing(self):
        self.assertEqual(self.request(None).status_code, 403)
        self.assertEqual(self.request(None, "post", {"action": "subscribe", "plan_code": "pro"}).status_code, 403)
        self.assertIsNone(self.bll.get("g1"))

    def test_multiple_roles_resolve_to_one_access_level(self):
        # _admin_guilds merges all of a member's roles into a single level (existing RBAC);
        # billing only checks that level, never the number of roles.
        from utils.permissions import can_manage_billing
        self.assertTrue(all(can_manage_billing(l) for l in ("owner", "admin", "feed_manager")))
        self.assertFalse(can_manage_billing(None))

    def test_client_cannot_choose_price_or_paypal_plan(self):
        self.request("owner", "post", {"action": "subscribe", "plan_code": "pro",
                                       "price": "0.01", "paypal_plan_id": "P-PLUSH"})
        self.assertEqual(self.paypal.subscriptions["I-SUB1"]["plan_id"], "P-PRO")

    def test_billing_page_lists_server_plan_and_actions(self):
        html = self.request("feed_manager").get_data(as_text=True)
        self.assertIn("Guild One", html)
        self.assertIn('name="plan_code" value="pro"', html)
        self.assertIn("1.00 USD / 3 tháng", html)
        self.assertIn("5.00 USD / 3 tháng", html)
        overview = self.request("feed_manager", path="/billing").get_data(as_text=True)
        self.assertIn("/guilds/g1/billing", overview)

    def test_cancel_through_web(self):
        sid = self.subscribe()
        self.paypal.activate(sid)
        self.bll.sync_subscription(sid)
        response = self.request("admin", "post", {"action": "cancel"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.bll.get("g1").status, "cancelled")

    def test_return_page_does_not_activate_without_paypal_confirmation(self):
        sid = self.subscribe()
        self.request("owner", path=f"/guilds/g1/billing/return?subscription_id={sid}")
        self.assertEqual(self.bll.get("g1").status, "pending")
        self.paypal.activate(sid)
        self.request("owner", path=f"/guilds/g1/billing/return?subscription_id={sid}")
        self.assertEqual(self.bll.get("g1").status, "active")

    def test_csrf_required(self):
        with patch("web.app._current_oauth_session", return_value={"access_token": "t"}), self.guilds("owner"):
            response = self.client.post("/guilds/g1/billing", data={"action": "subscribe", "plan_code": "pro"})
        self.assertEqual(response.status_code, 400)


class MigrationTests(unittest.TestCase):
    def test_paid_user_plan_moves_to_owned_servers(self):
        import sqlite3
        path = isolate_database()
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE tbl_subscription(discord_id TEXT PRIMARY KEY, plan_code TEXT, status TEXT,
                created_time TIMESTAMP, previous_plan_code TEXT);
            CREATE TABLE tbl_server(server_id TEXT PRIMARY KEY, server_name TEXT, hex_color TEXT,
                is_active INTEGER, created_time TIMESTAMP, owner_discord_id TEXT);
            INSERT INTO tbl_subscription VALUES ('u1','pro','active',NULL,NULL),
                ('u2','pro','pending',NULL,'free'), ('u3','free','active',NULL,NULL);
            INSERT INTO tbl_server VALUES ('s1','a','',1,NULL,'u1'), ('s2','b','',1,NULL,'u1'),
                ('s3','c','',1,NULL,'u2'), ('s4','d','',1,NULL,'u3');
        """)
        conn.commit()
        conn.close()
        from bll.quota_bll import QuotaBLL
        quota = QuotaBLL()
        self.assertEqual([quota.effective_plan(s).plan_code for s in ("s1", "s2", "s3", "s4")],
                         ["pro", "pro", "free", "free"])
        from bll.server_subscription_bll import ServerSubscriptionBLL
        self.assertEqual(ServerSubscriptionBLL().get("s1").source, "legacy")
        conn = sqlite3.connect(path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM tbl_subscription").fetchone()[0], 3)
        conn.close()

    def test_legacy_server_can_move_to_a_paid_subscription(self):
        import sqlite3
        path = isolate_database()
        from bll.server_subscription_bll import ServerSubscriptionBLL
        bll = ServerSubscriptionBLL()  # creates the tables
        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO tbl_server_subscription (server_id, plan_code, status, source) "
                     "VALUES ('s1', 'pro', 'active', 'legacy')")
        conn.commit()
        conn.close()
        with patch.dict("os.environ", PAYPAL_ENV):
            open_plans()
            fake = FakePayPal()
            fake.plans = {"P-PRO": (1.0, "USD", "MONTH", 3)}
            bll.set_client(fake)
            bll.start_subscription("s1", "pro", "u1", "r", "c")
            sid = "I-SUB1"
            bll.sync_subscription(sid)  # still APPROVAL_PENDING: legacy grant kept
            self.assertEqual((bll.get("s1").source, bll.get("s1").status), ("legacy", "active"))
            fake.activate(sid)
            bll.sync_subscription(sid)
        sub = bll.get("s1")
        self.assertEqual((sub.source, sub.status, sub.paypal_subscription_id), ("paypal", "active", sid))
        self.assertEqual(fake.cancelled, [])


if __name__ == "__main__":
    unittest.main()
