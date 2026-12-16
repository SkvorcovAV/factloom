"""Optional Stripe-hosted checkout. Fixed server-side pack, USD cents."""
import hmac
import json
import os
import time
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Billing:
    key: str
    secret: str
    origin: str
    cents: int
    credits: int

    @classmethod
    def load(cls):
        return cls(os.getenv("STRIPE_SECRET_KEY", ""), os.getenv("STRIPE_WEBHOOK_SECRET", ""),
                   os.getenv("PUBLIC_URL", "").rstrip("/"), int(os.getenv("PACK_CENTS", "500")),
                   int(os.getenv("PACK_CREDITS", "1000")))

    @property
    def live(self):
        return self.key.startswith("sk_live_")

    @property
    def enabled(self):
        return (self.key.startswith(("sk_test_", "sk_live_")) and self.secret.startswith("whsec_")
                and self.cents > 0 and self.credits > 0 and
                (self.origin.startswith("https://") or
                 (not self.live and self.origin.startswith(("http://localhost:", "http://127.0.0.1:")))))

    def checkout(self, store, uid):
        if not self.enabled:
            raise ValueError("Payments disabled")
        data = {"mode": "payment", "client_reference_id": str(uid),
                "success_url": self.origin + "/?checkout=return", "cancel_url": self.origin + "/",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": str(self.cents),
                "line_items[0][price_data][product_data][name]": f"Factloom · {self.credits} credits",
                "line_items[0][quantity]": "1"}
        response = httpx.post("https://api.stripe.com/v1/checkout/sessions", data=data,
                              auth=(self.key, ""), timeout=15)
        response.raise_for_status()
        obj = response.json()
        store.order(obj["id"], uid, self.cents, self.credits, self.live)
        return obj["url"]

    def receive(self, store, raw, header):
        if not self.enabled:
            raise ValueError("Payments disabled")
        parts = [p.strip().partition("=") for p in header.split(",")]
        stamp = next((v for k, _, v in parts if k == "t"), "")
        if not stamp.isascii() or not stamp.isdigit() or abs(time.time() - int(stamp)) > 300:
            raise ValueError("Expired signature")
        sig = hmac.digest(self.secret.encode(), stamp.encode() + b"." + raw, "sha256").hex()
        if not any(hmac.compare_digest(sig, v) for k, _, v in parts if k == "v1" and v.isascii()):
            raise ValueError("Invalid signature")
        event = json.loads(raw)
        if event["type"] not in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            return False
        return store.settle(event["data"]["object"], event["livemode"])
