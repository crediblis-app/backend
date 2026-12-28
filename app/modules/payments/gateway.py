"""Payment gateway client. Paystack is the only gateway; the protocol keeps it swappable in tests.

Paystack docs: https://paystack.com/docs/api/transaction/
"""

import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

import httpx

from app.core.config import Settings, settings
from app.core.exceptions import BadGatewayError, ServiceUnavailableError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Checkout:
    authorization_url: str
    access_code: str


@dataclass(frozen=True)
class TransactionResult:
    """What the gateway says happened to a transaction."""

    reference: str
    status: str
    amount_kobo: int
    currency: str
    gateway_id: str | None = None
    channel: str | None = None
    gateway_response: str | None = None
    paid_at: datetime | None = None

    @classmethod
    def from_paystack(cls, data: dict[str, Any]) -> "TransactionResult":
        paid_at = data.get("paid_at") or data.get("paidAt")
        return cls(
            reference=str(data["reference"]),
            status=str(data["status"]),
            amount_kobo=int(data["amount"]),
            currency=str(data.get("currency") or ""),
            gateway_id=str(data["id"]) if data.get("id") is not None else None,
            channel=data.get("channel"),
            gateway_response=data.get("gateway_response"),
            paid_at=datetime.fromisoformat(paid_at.replace("Z", "+00:00")) if paid_at else None,
        )


class PaymentGateway(Protocol):
    async def initialize(
        self, *, reference: str, amount_kobo: int, email: str, metadata: dict[str, str]
    ) -> Checkout: ...

    async def verify(self, reference: str) -> TransactionResult: ...

    def valid_signature(self, body: bytes, signature: str | None) -> bool: ...


class PaystackGateway:
    def __init__(
        self,
        secret_key: str,
        *,
        base_url: str = "https://api.paystack.co",
        callback_url: str | None = None,
        timeout: float = 15,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret = secret_key
        self._callback_url = callback_url
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            transport=transport,
            headers={"Authorization": f"Bearer {secret_key}"},
        )

    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            logger.warning("Paystack request failed: %s %s: %s", method, path, exc)
            raise BadGatewayError("Could not reach the payment provider, please try again") from exc
        try:
            body: dict[str, Any] = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400 or not body.get("status"):
            logger.warning(
                "Paystack %s %s -> %s: %s", method, path, response.status_code, body.get("message")
            )
            raise BadGatewayError("The payment provider rejected the request")
        data: dict[str, Any] = body.get("data") or {}
        return data

    async def initialize(
        self, *, reference: str, amount_kobo: int, email: str, metadata: dict[str, str]
    ) -> Checkout:
        payload: dict[str, Any] = {
            "reference": reference,
            "amount": amount_kobo,
            "currency": "NGN",
            "email": email,
            "metadata": metadata,
        }
        if self._callback_url:
            payload["callback_url"] = self._callback_url
        data = await self._call("POST", "/transaction/initialize", json=payload)
        return Checkout(
            authorization_url=str(data["authorization_url"]), access_code=str(data["access_code"])
        )

    async def verify(self, reference: str) -> TransactionResult:
        data = await self._call("GET", f"/transaction/verify/{reference}")
        return TransactionResult.from_paystack(data)

    def valid_signature(self, body: bytes, signature: str | None) -> bool:
        """Paystack signs webhook bodies with HMAC-SHA512 using the secret key."""
        if not signature:
            return False
        expected = hmac.new(self._secret.encode(), body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature)


def build_gateway(config: Settings) -> PaystackGateway | None:
    if config.paystack_secret_key is None:
        return None
    return PaystackGateway(
        config.paystack_secret_key.get_secret_value(),
        base_url=config.paystack_base_url,
        callback_url=config.paystack_callback_url,
        timeout=config.paystack_timeout_seconds,
    )


@lru_cache
def _gateway() -> PaystackGateway | None:
    return build_gateway(settings)


def get_payment_gateway() -> PaymentGateway:
    """FastAPI dependency. Answers 503 when Paystack isn't configured."""
    gateway = _gateway()
    if gateway is None:
        raise ServiceUnavailableError("Online payments are not configured yet")
    return gateway
