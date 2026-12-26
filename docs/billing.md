# Server plans and PayPal billing

A plan belongs to one Discord server (workspace) and sets that server's limits.
Plan limits and member permissions are separate: the number of roles a member
has never affects price or limits.

## Catalog (owner decision)

| Plan | Active feeds per server | Feed update speed | Price |
|---|---|---|---|
| `free` | 3 | every 24 hours | free (default) |
| `pro` | 5 | every 6 hours | 1 USD every 3 months |
| `plush` | 10 | every 15 minutes | 5 USD every 3 months |

The catalog is applied once by the migration `plan_catalog_v2` (see
`tbl_schema_migration`). Later edits in `/admin/plans` are kept. A paid plan is
**not sold** until an admin enters its PayPal Plan ID. Enter it only after the
Sandbox checks below have passed.

## Who can manage billing

Anyone who can manage the server's feeds can subscribe, change or cancel the
server's plan: the server owner, members with Administrator or Manage Server,
and configured feed-manager roles or users. Multiple roles resolve to one access
level through the existing rules in `utils/permissions.py`. The rule is in
`can_manage_billing()`.

## Subscription states

| State | Paid limits apply? | When |
|---|---|---|
| `pending` | No | Created at PayPal, waiting for the buyer's approval |
| `active` | Yes | PayPal reports the subscription ACTIVE |
| `past_due` | Yes | ACTIVE, but the last payment failed (PayPal retries) |
| `suspended` | No | PayPal suspended the subscription |
| `cancelled` | Until `current_period_end` | Renewal cancelled; the paid period still runs |
| `expired` | No | PayPal EXPIRED, an ended cancellation or legacy grant, or a refund |

- **Cancel** stops renewal. The plan stays until the end of the paid period.
  While it runs, a new subscription is refused, because it would end the paid
  period early. Cancelling a *suspended* subscription does not bring the plan back.
- **Refund** (`PAYMENT.SALE.REFUNDED` or `.REVERSED`) ends the plan immediately,
  cancels the subscription at PayPal, and is never re-granted by later syncs.
- **Over the limit** after a downgrade, an expiry or the end of a legacy grant:
  feeds and their settings are kept and keep running. Creating or reactivating
  a feed is blocked, with a message that says to upgrade or remove a feed.
  Existing feeds use the update speed of the plan in force, so after expiry they
  run at the Free speed and no paid rights continue.

## Plan changes: off until verified in Sandbox

PayPal's revise API (`POST /v1/billing/subscriptions/{id}/revise`) requires the
buyer to re-approve. If the buyer does not re-approve, billing continues on the
old plan
([PayPal docs](https://developer.paypal.com/platforms/subscriptions/customize/revise-subscriptions)).
PayPal does not document proration for revise. So both directions are behind
flags that default to **off**:

| Flag | Behaviour when on |
|---|---|
| `BILLING_UPGRADE_ENABLED` | The higher plan applies as soon as PayPal reports the new plan on the subscription. |
| `BILLING_DOWNGRADE_ENABLED` | After PayPal confirms the lower plan, the server keeps the current plan until `current_period_end`, then the lower plan applies (`scheduled_plan_code` / `scheduled_time`). There is no proration and no mid-cycle reduction. |

When a flag is off, the billing page shows that the change is not open yet, and
the backend refuses the request (`upgrade_unavailable` / `downgrade_unavailable`).

Sandbox checklist before turning a flag on:

1. Subscribe a Sandbox buyer to Pro, then upgrade to Plush and re-approve. In the
   Sandbox merchant account, record whether and when PayPal charges a difference.
   Turn on `BILLING_UPGRADE_ENABLED` only if that charge is acceptable.
2. Subscribe to Plush, then downgrade to Pro. Check that the next charge is the Pro
   price and that nothing is refunded or prorated mid-cycle. Turn on
   `BILLING_DOWNGRADE_ENABLED` only if that is what you see.
3. Without the flags, the only change path is: cancel, wait for the period end,
   then subscribe again.

## Legacy (migrated) plans

Paid per-user plans from before this change were moved onto the servers their
owner had (`source='legacy'`).

- They stay free with no deadline until an admin presses **Start transition** in
  `/admin/billing`. This is allowed only when production payments are ready:
  `PAYPAL_MODE=live`, credentials and webhook id set, and at least one plan on sale.
- From the start time, every legacy grant ends after **60 days**. The start time
  is stored once in `tbl_billing_setting`. Pressing the button again, or
  re-running the migration, never resets a deadline.
- The bot sends the payer a DM **30, 7 and 1 day(s)** before the end. Each
  reminder is sent once. If the bot was offline, only the nearest reminder is sent.
- After the end, the server uses Free. Nothing is charged automatically, and
  no feed or data is deleted.
- An admin can extend one server (1–365 days) with a required reason. Every
  start and extension is written to `tbl_billing_audit` and shown on the page.
- Subscribing to a paid plan replaces the legacy grant once PayPal reports the
  subscription active.

## Promotions

`discount_percent` is disabled. The admin form ignores it, the stored value is
not changed, and no price uses it. Before it is turned on, the discount flow needs
a PayPal-verified design that covers: which plans a code applies to, its validity
period, the number of discounted cycles, the expiry date, usage limits, and
whether discounts stack. The backend must compute and confirm the discount; the
UI must not just change the displayed price.

## Trust and safety

- The browser only sends a plan *code*. The price, currency, cycle (unit and
  count) and PayPal plan id come from `tbl_plan`. Before creating or revising a
  subscription, the backend checks that the PayPal plan matches the catalog.
- An entitlement changes only after the backend reads the subscription from
  PayPal. The return page and webhook payloads only trigger that read.
- Webhooks are verified with `verify-webhook-signature`, using the raw body and
  `PAYPAL_WEBHOOK_ID`. A missing id rejects every webhook.
- Event ids are stored in `tbl_paypal_event`, and payments and refunds are unique
  by transaction id. An event is recorded only after it was processed
  successfully, so PayPal's retries run it again. States older than the stored
  `remote_updated_time` are ignored.
- The feed quota is checked and the feed is written in one `BEGIN IMMEDIATE`
  transaction. DAL connections are per thread, which matters because gunicorn
  runs with `--threads 8`.
- Only ids, amounts and statuses are stored or logged.

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `PAYPAL_MODE` | no | `sandbox` (default) or `live` |
| `PAYPAL_CLIENT_ID` | yes | REST app client id |
| `PAYPAL_CLIENT_SECRET` | yes | REST app secret. Keep it in `.env` or a secret manager. |
| `PAYPAL_WEBHOOK_ID` | yes | Id of the webhook registered for `/paypal/webhook` |
| `BILLING_UPGRADE_ENABLED` | no | `1` after the upgrade Sandbox check passed |
| `BILLING_DOWNGRADE_ENABLED` | no | `1` after the downgrade Sandbox check passed |

PayPal return URLs are built from the request host. Serve the app on its public
https origin (with `TRUST_PROXY=true` behind a reverse proxy).

## PayPal Sandbox setup

1. In <https://developer.paypal.com/dashboard/> (Sandbox), go to **Apps &
   Credentials** and create a REST app. Copy the client id and secret into
   `PAYPAL_CLIENT_ID` and `PAYPAL_CLIENT_SECRET`.
2. Create a product, then one plan per paid tier, each with one REGULAR cycle of
   **3 months** in USD (Pro `1.00`, Plush `5.00`):

   ```bash
   TOKEN=$(curl -s -u "$PAYPAL_CLIENT_ID:$PAYPAL_CLIENT_SECRET" \
     -d grant_type=client_credentials https://api-m.sandbox.paypal.com/v1/oauth2/token | jq -r .access_token)
   curl -s https://api-m.sandbox.paypal.com/v1/catalogs/products -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" -d '{"name":"AliFeedhub","type":"SERVICE"}'
   curl -s https://api-m.sandbox.paypal.com/v1/billing/plans -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" -d '{
       "product_id": "<PRODUCT_ID>", "name": "<PLAN_NAME>",
       "billing_cycles": [{"frequency": {"interval_unit": "MONTH", "interval_count": 3},
         "tenure_type": "REGULAR", "sequence": 1, "total_cycles": 0,
         "pricing_scheme": {"fixed_price": {"value": "<PRICE>", "currency_code": "USD"}}}],
       "payment_preferences": {"auto_bill_outstanding": true, "payment_failure_threshold": 3}}'
   ```

3. Under **Webhooks → Add webhook**, use the URL `https://<public-host>/paypal/webhook`
   and subscribe to `BILLING.SUBSCRIPTION.ACTIVATED`, `.UPDATED`, `.CANCELLED`,
   `.SUSPENDED`, `.EXPIRED`, `.PAYMENT.FAILED`, `.RE-ACTIVATED`,
   `PAYMENT.SALE.COMPLETED`, `PAYMENT.SALE.REFUNDED` and `PAYMENT.SALE.REVERSED`.
   Copy the webhook id into `PAYPAL_WEBHOOK_ID`.
4. Test with a Sandbox personal account: subscribe, confirm the plan applies only
   after PayPal confirms, cancel, check a failed payment, and refund. Then run the
   plan-change checklist above.
5. Only then enter each PayPal Plan ID in `/admin/plans/<code>` (price, cycle unit
   and month count must match). Registration for that plan opens at that point.

For production, repeat steps 1–3 in the live dashboard, set `PAYPAL_MODE=live`,
then start the legacy transition in `/admin/billing`.

## Migration and rollback

Schema changes run at start-up through `create_table()`. One-time data steps
are recorded in `tbl_schema_migration`:

- `tbl_plan` gains `currency`, `billing_interval`, `billing_interval_count` and
  `paypal_plan_id`. `plan_catalog_v2` sets the catalog above once and adds `plush`.
- `tbl_server_subscription` (with `scheduled_plan_code`, `scheduled_time`,
  `legacy_expires_at`), `tbl_paypal_subscription`, `tbl_paypal_event`,
  `tbl_payment_transaction`, `tbl_billing_setting`, `tbl_billing_audit` and
  `tbl_legacy_reminder`.
- `legacy_user_plans_v1` copies active paid per-user plans to the servers the
  user owns. It uses `INSERT OR IGNORE` and never touches deadlines.
  `tbl_subscription` is left untouched.

Back up first: `python src/db_backup.py backup` (see `docs/backup-restore.md`).

Rollback:

1. Cancel live PayPal subscriptions in the PayPal dashboard, because the old
   release cannot receive their webhooks.
2. Deploy the previous release, or restore the pre-upgrade backup.
3. Optional cleanup (SQLite 3.35+): drop the new tables listed above and the new
   `tbl_plan` columns with `ALTER TABLE tbl_plan DROP COLUMN ...`. Restore the
   old Free/Pro limits in `tbl_plan` if the previous release should keep them.

## Tests

```bash
python -m unittest discover -s tests -t . -v
python -m unittest tests.test_paypal_billing tests.test_billing_policy tests.test_plan_limits -v
```

PayPal is replaced by a fake client. No credentials or network are needed.
