"""Payment providers behind one small interface, so a real one (Stripe, Paymob) can be added
later without changing the rest of the billing code:

    create_checkout(checkout) -> URL    the payment page to send the browser to
    verify_webhook(body, headers) -> Event   a provider's webhook call, checked (InvalidWebhook if not)
    cancel(subscription_ref)            stop renewing a subscription at the provider

The billing code (app/billing/service.py) only sees Checkout and Event. Event kinds:
checkout.paid, checkout.failed (a payment page's outcome), invoice.paid,
invoice.payment_failed (a monthly renewal).

"simulated": no real payment and no keys. Its payment page is our own (/checkout/<id> in the
frontend, with a "Test mode" banner), and its "Pay" and "Fail payment" buttons, and the
console's "Simulate next month", make signed events that go through the same webhook
handling as a real provider's would.

"paymob": Paymob's own payment page (Egypt: cards, wallets). Paymob takes one payment per
checkout and renews nothing by itself, so a paid month simply ends: the billing code then
gives the grace period and the university pays the next month with "Pay now"
(EFFECTIVE_STATUS in service.py).
"""
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Mapping, Protocol

import httpx

from app import config


class InvalidWebhook(Exception):
    """A webhook call that is not from the provider (bad signature) or cannot be read."""


@dataclass(frozen=True)
class Checkout:
    id: uuid.UUID
    plan_key: str
    plan_name: str
    amount_egp: int
    purpose: str          # signup | change_plan | pay_now
    university: str
    email: str = ""       # who pays (the sign-up's or the university admin's email)
    return_url: str = ""  # where the browser goes after paying (a full address)
    webhook_url: str = "" # where the provider sends the outcome (a full address)


@dataclass(frozen=True)
class Event:
    id: str               # unique per event: a repeated call is applied once
    kind: str
    data: dict = field(default_factory=dict)


class PaymentProvider(Protocol):
    name: str

    def create_checkout(self, checkout: Checkout) -> str: ...

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> Event: ...

    def cancel(self, subscription_ref: str) -> None: ...


class SimulatedProvider:
    """Test mode: our own checkout page; events signed with a key made at start-up."""
    name = "simulated"
    SIGNATURE_HEADER = "x-simulated-signature"

    def __init__(self):
        self._key = secrets.token_bytes(32)

    def create_checkout(self, checkout: Checkout) -> str:
        return f"/checkout/{checkout.id}"  # the frontend's test-mode payment page (same site)

    def subscription_ref(self, tenant_id: uuid.UUID) -> str:
        return f"sim_sub_{tenant_id.hex}"

    def signed_event(self, kind: str, **data) -> tuple[bytes, dict]:
        """An event as the provider would send it to our webhook: body and headers."""
        body = json.dumps({"id": f"evt_sim_{secrets.token_hex(12)}", "type": kind, "created": int(time.time()),
                           "data": data}).encode()
        return body, {self.SIGNATURE_HEADER: hmac.new(self._key, body, hashlib.sha256).hexdigest()}

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> Event:
        expected = hmac.new(self._key, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get(self.SIGNATURE_HEADER, "")):
            raise InvalidWebhook("Bad signature.")
        try:
            event = json.loads(body)
            return Event(str(event["id"]), str(event["type"]), dict(event.get("data") or {}))
        except (ValueError, KeyError, TypeError) as error:
            raise InvalidWebhook("Unreadable event.") from error

    def cancel(self, subscription_ref: str) -> None:
        pass  # nothing is renewed at a simulated provider


class PaymobProvider:
    """Paymob (accept.paymob.com): a payment intention per checkout, paid on Paymob's Unified
    Checkout; the outcome arrives as a "transaction processed" callback, signed with HMAC-SHA512
    over fixed fields (?hmac=... in the callback's address)."""
    name = "paymob"
    HMAC_FIELDS = ("amount_cents", "created_at", "currency", "error_occured", "has_parent_transaction", "id",
                   "integration_id", "is_3d_secure", "is_auth", "is_capture", "is_refunded", "is_standalone_payment",
                   "is_voided", "order.id", "owner", "pending", "source_data.pan", "source_data.sub_type",
                   "source_data.type", "success")
    QUERY_HMAC = "x-query-hmac"  # the router copies ?hmac= into the headers under this name

    def create_checkout(self, checkout: Checkout) -> str:
        if not (config.PAYMOB_SECRET_KEY and config.PAYMOB_PUBLIC_KEY and config.PAYMOB_INTEGRATION_ID):
            raise RuntimeError("Paymob is not configured: set PAYMOB_SECRET_KEY, PAYMOB_PUBLIC_KEY and PAYMOB_INTEGRATION_ID.")
        cents = checkout.amount_egp * 100
        name = (checkout.university or "University").strip()
        body = {
            "amount": cents, "currency": "EGP", "payment_methods": [int(config.PAYMOB_INTEGRATION_ID)],
            "items": [{"name": f"{checkout.plan_name} plan"[:50], "amount": cents, "quantity": 1,
                       "description": f"UniBots {checkout.plan_name} plan, one month, for {name}"[:255]}],
            "billing_data": {"first_name": name[:50], "last_name": "UniBots", "email": checkout.email or "NA",
                             "phone_number": "NA"},
            "special_reference": str(checkout.id),  # comes back as merchant_order_id
            "notification_url": checkout.webhook_url, "redirection_url": checkout.return_url,
        }
        response = httpx.post(f"{config.PAYMOB_BASE_URL}/v1/intention/", json=body, timeout=30,
                              headers={"Authorization": f"Token {config.PAYMOB_SECRET_KEY}"})
        if response.status_code >= 300:
            raise RuntimeError(f"Paymob refused the payment intention ({response.status_code}): {response.text[:300]}")
        secret = response.json()["client_secret"]
        return (f"{config.PAYMOB_BASE_URL}/unifiedcheckout/?publicKey={config.PAYMOB_PUBLIC_KEY}"
                f"&clientSecret={secret}")

    @staticmethod
    def _text(value) -> str:
        return "true" if value is True else "false" if value is False else "" if value is None else str(value)

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> Event:
        try:
            transaction = json.loads(body)["obj"]
        except (ValueError, KeyError, TypeError) as error:
            raise InvalidWebhook("Unreadable callback.") from error
        signed = ""
        for path in self.HMAC_FIELDS:
            value = transaction
            for key in path.split("."):
                value = value.get(key) if isinstance(value, dict) else None
            signed += self._text(value)
        expected = hmac.new(config.PAYMOB_HMAC_SECRET.encode(), signed.encode(), hashlib.sha512).hexdigest()
        if not config.PAYMOB_HMAC_SECRET or not hmac.compare_digest(expected, headers.get(self.QUERY_HMAC, "")):
            raise InvalidWebhook("Bad signature.")
        checkout = (transaction.get("order") or {}).get("merchant_order_id")
        if transaction.get("pending") or transaction.get("is_refunded") or transaction.get("is_voided"):
            kind = "transaction.other"         # not a final payment: recorded, nothing changes
        elif transaction.get("success"):
            kind = "checkout.paid"
        else:
            kind = "checkout.attempt_failed"   # the page lets the payer try again, so the checkout stays open
        return Event(f"paymob_{transaction.get('id')}_{kind}", kind, {"checkout": checkout, "subscription": None})

    def cancel(self, subscription_ref: str) -> None:
        pass  # Paymob renews nothing, so there is nothing to stop


PROVIDERS: dict[str, PaymentProvider] = {"simulated": SimulatedProvider(), "paymob": PaymobProvider()}


def get(name: str) -> PaymentProvider:
    return PROVIDERS[name]
