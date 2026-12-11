"""Payment gateway abstraction. Razorpay (India) is implemented against its public REST API + webhook signature scheme;
'mock' is a development gateway that uses the SAME signed-webhook path so the full flow can be tested without real money."""
import json
from abc import ABC, abstractmethod

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.security import hmac_sha256_hex, safe_equal

TRANSPORT: httpx.BaseTransport | None = None


class PaymentGateway(ABC):
    name = ""
    signature_header = ""

    @abstractmethod
    def create_order(self, invoice) -> dict: ...

    @abstractmethod
    def webhook_secret(self) -> str: ...

    def verify_webhook(self, body: bytes, signature: str) -> bool:
        secret = self.webhook_secret()
        return bool(secret and signature and safe_equal(signature, hmac_sha256_hex(secret, body)))


class MockGateway(PaymentGateway):
    name, signature_header = "mock", "x-mock-signature"

    def create_order(self, invoice):
        return {"order_id": f"mock_order_{invoice.id[:12]}", "amount": invoice.amount, "currency": invoice.currency, "gateway": "mock",
                "note": "Development gateway: use POST /billing/mock/simulate/{invoice_id} to simulate payment."}

    def webhook_secret(self):
        return settings.mock_webhook_secret


class RazorpayGateway(PaymentGateway):
    name, signature_header = "razorpay", "x-razorpay-signature"

    def create_order(self, invoice):
        if not (settings.razorpay_key_id and settings.razorpay_key_secret):
            raise HTTPException(503, "Razorpay credentials are not configured")
        try:
            with httpx.Client(timeout=20, transport=TRANSPORT, auth=(settings.razorpay_key_id, settings.razorpay_key_secret)) as c:
                r = c.post("https://api.razorpay.com/v1/orders", json={"amount": int(round(invoice.amount * 100)), "currency": invoice.currency, "receipt": invoice.number})
            r.raise_for_status()
            d = r.json()
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Payment gateway error: {type(e).__name__}")
        return {"order_id": d["id"], "amount": invoice.amount, "currency": invoice.currency, "gateway": "razorpay", "key_id": settings.razorpay_key_id}

    def webhook_secret(self):
        return settings.razorpay_webhook_secret


def get_gateway(name: str | None = None) -> PaymentGateway:
    n = name or settings.payment_gateway
    if n == "razorpay":
        return RazorpayGateway()
    if n == "mock":
        if settings.is_production:
            raise HTTPException(503, "Mock gateway is disabled in production")
        return MockGateway()
    raise HTTPException(400, "Unknown gateway")
