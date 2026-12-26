"""Thin PayPal REST client (Subscriptions API v1 and webhook verification).

Only the backend talks to PayPal. Credentials come from environment variables
and are never logged. The default environment is the PayPal Sandbox.
"""
import json
import logging
import os
import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Optional
from urllib.parse import urlparse

import requests

logger = logging.getLogger("paypal")

SANDBOX_API = "https://api-m.sandbox.paypal.com"
LIVE_API = "https://api-m.paypal.com"
REQUEST_TIMEOUT = 20


class PayPalError(Exception):
    """A PayPal call failed. `debug_id` helps PayPal support trace the request."""

    def __init__(self, message: str, status: Optional[int] = None, debug_id: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.debug_id = debug_id


def is_paypal_url(url: str) -> bool:
    """True for https URLs on paypal.com (used to validate approval links)."""
    parsed = urlparse(url or "")
    host = parsed.hostname or ""
    return parsed.scheme == "https" and (host == "paypal.com" or host.endswith(".paypal.com"))


class PayPalClient:
    def __init__(self):
        self.mode = os.getenv("PAYPAL_MODE", "sandbox").strip().lower()
        self.base_url = LIVE_API if self.mode == "live" else SANDBOX_API
        self._token: Optional[str] = None
        self._token_expiry = 0.0
        self._lock = threading.Lock()

    # -- configuration -------------------------------------------------
    @staticmethod
    def _credentials():
        return os.getenv("PAYPAL_CLIENT_ID", ""), os.getenv("PAYPAL_CLIENT_SECRET", "")

    @classmethod
    def is_configured(cls) -> bool:
        client_id, secret = cls._credentials()
        return bool(client_id and secret)

    @staticmethod
    def webhook_id() -> str:
        return os.getenv("PAYPAL_WEBHOOK_ID", "")

    # -- transport -------------------------------------------------------
    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expiry - 60:
                return self._token
            client_id, secret = self._credentials()
            if not client_id or not secret:
                raise PayPalError("PayPal credentials are not configured.")
            try:
                response = requests.post(
                    f"{self.base_url}/v1/oauth2/token",
                    data={"grant_type": "client_credentials"},
                    auth=(client_id, secret),
                    timeout=REQUEST_TIMEOUT,
                )
            except requests.RequestException as error:
                raise PayPalError(f"PayPal is unreachable: {type(error).__name__}") from error
            if response.status_code != 200:
                raise PayPalError("PayPal rejected the API credentials.", response.status_code)
            payload = response.json()
            self._token = payload["access_token"]
            self._token_expiry = time.time() + int(payload.get("expires_in", 300))
            return self._token

    def _request(self, method: str, path: str, json_body=None, headers=None, raw_body=None,
                 ok=(200, 201, 202, 204)):
        request_headers = {"Authorization": f"Bearer {self._access_token()}",
                           "Content-Type": "application/json"}
        request_headers.update(headers or {})
        try:
            response = requests.request(
                method, f"{self.base_url}{path}", json=json_body, data=raw_body,
                headers=request_headers, timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as error:
            raise PayPalError(f"PayPal is unreachable: {type(error).__name__}") from error
        if response.status_code not in ok:
            debug_id = response.headers.get("Paypal-Debug-Id")
            logger.warning("PayPal %s %s failed: status=%s debug_id=%s",
                           method, path.split("?")[0], response.status_code, debug_id)
            raise PayPalError(f"PayPal returned HTTP {response.status_code}.",
                              response.status_code, debug_id)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    # -- plans -----------------------------------------------------------
    def get_plan(self, plan_id: str) -> dict:
        return self._request("GET", f"/v1/billing/plans/{plan_id}")

    def verify_plan(self, plan_id: str, price, currency: str, interval: str,
                    interval_count: int = 1) -> None:
        """Raise PayPalError unless the PayPal plan matches our catalog entry."""
        remote = self.get_plan(plan_id)
        if remote.get("status") != "ACTIVE":
            raise PayPalError("The PayPal plan is not active.")
        cycles = [c for c in remote.get("billing_cycles", []) if c.get("tenure_type") == "REGULAR"]
        if len(cycles) != 1:
            raise PayPalError("The PayPal plan must have exactly one regular billing cycle.")
        cycle = cycles[0]
        fixed = (cycle.get("pricing_scheme") or {}).get("fixed_price") or {}
        frequency = cycle.get("frequency") or {}
        try:
            same_price = Decimal(str(fixed.get("value"))) == Decimal(str(price))
        except InvalidOperation:
            same_price = False
        if (not same_price or fixed.get("currency_code") != currency
                or frequency.get("interval_unit") != interval
                or int(frequency.get("interval_count", 1)) != int(interval_count)):
            raise PayPalError("The PayPal plan does not match the catalog price or interval.")

    # -- subscriptions -----------------------------------------------------
    @staticmethod
    def _approve_url(payload: dict) -> Optional[str]:
        for link in payload.get("links", []):
            if link.get("rel") in ("approve", "payer-action") and is_paypal_url(link.get("href", "")):
                return link["href"]
        return None

    def create_subscription(self, plan_id: str, custom_id: str, return_url: str,
                            cancel_url: str, request_id: str) -> dict:
        payload = self._request(
            "POST", "/v1/billing/subscriptions",
            json_body={
                "plan_id": plan_id,
                "custom_id": custom_id,
                "application_context": {
                    "brand_name": "AliFeedhub",
                    "user_action": "SUBSCRIBE_NOW",
                    "return_url": return_url,
                    "cancel_url": cancel_url,
                },
            },
            headers={"PayPal-Request-Id": request_id},
        )
        return {"id": payload.get("id"), "approve_url": self._approve_url(payload)}

    def get_subscription(self, subscription_id: str) -> dict:
        return self._request("GET", f"/v1/billing/subscriptions/{subscription_id}")

    def cancel_subscription(self, subscription_id: str, reason: str) -> None:
        self._request("POST", f"/v1/billing/subscriptions/{subscription_id}/cancel",
                      json_body={"reason": reason[:128]})

    def revise_subscription(self, subscription_id: str, plan_id: str,
                            return_url: str, cancel_url: str) -> Optional[str]:
        """Switch plan. PayPal asks the buyer to re-approve; returns that link."""
        payload = self._request(
            "POST", f"/v1/billing/subscriptions/{subscription_id}/revise",
            json_body={
                "plan_id": plan_id,
                "application_context": {
                    "brand_name": "AliFeedhub",
                    "return_url": return_url,
                    "cancel_url": cancel_url,
                },
            },
        )
        return self._approve_url(payload)

    # -- webhooks ------------------------------------------------------
    def verify_webhook(self, headers, raw_body: bytes) -> bool:
        """Ask PayPal to verify the webhook signature. Fails closed.

        `raw_body` is the unmodified request body: the signature covers its exact bytes.
        """
        webhook_id = self.webhook_id()
        if not webhook_id:
            logger.error("PAYPAL_WEBHOOK_ID is not set; rejecting webhook.")
            return False
        fields = {
            "auth_algo": headers.get("Paypal-Auth-Algo", ""),
            "cert_url": headers.get("Paypal-Cert-Url", ""),
            "transmission_id": headers.get("Paypal-Transmission-Id", ""),
            "transmission_sig": headers.get("Paypal-Transmission-Sig", ""),
            "transmission_time": headers.get("Paypal-Transmission-Time", ""),
            "webhook_id": webhook_id,
        }
        prefix = json.dumps(fields)[:-1]
        body = prefix.encode("utf-8") + b', "webhook_event": ' + raw_body + b"}"
        try:
            result = self._request("POST", "/v1/notifications/verify-webhook-signature",
                                   raw_body=body)
        except PayPalError:
            return False
        return result.get("verification_status") == "SUCCESS"
