import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import BadGatewayError
from app.main import create_app
from app.modules.audit.models import AuditAction, AuditLog
from app.modules.bookings.models import Booking, BookingStatus, Sex
from app.modules.locations.models import LGA, State
from app.modules.payments import gateway as gateway_module
from app.modules.payments.gateway import (
    Checkout,
    PaystackGateway,
    TransactionResult,
    get_payment_gateway,
)
from app.modules.payments.router import router as payments_router

SECRET = "sk_test_" + "f" * 40
FEE = 1_500_000
WEBHOOK = "/payments/paystack/webhook"

# The payments router isn't mounted in the real app (payment is handled externally for now),
# so these tests run against an app that includes it.
app = create_app()
app.include_router(payments_router, prefix=settings.api_v1_prefix)


@pytest.fixture
async def client(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    async def _get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _get_db
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test/api/v1") as ac:
        yield ac
    app.dependency_overrides.clear()


class FakeGateway:
    """Stands in for Paystack. `results` decides what verify reports for each reference."""

    def __init__(self) -> None:
        self.initialized: list[dict[str, Any]] = []
        self.results: dict[str, TransactionResult] = {}

    async def initialize(
        self, *, reference: str, amount_kobo: int, email: str, metadata: dict[str, str]
    ) -> Checkout:
        self.initialized.append(
            {"reference": reference, "amount": amount_kobo, "email": email, "metadata": metadata}
        )
        return Checkout(f"https://checkout.paystack.com/{reference}", f"ac_{reference[-8:]}")

    async def verify(self, reference: str) -> TransactionResult:
        return self.results.get(reference) or TransactionResult(reference, "abandoned", FEE, "NGN")

    def valid_signature(self, body: bytes, signature: str | None) -> bool:
        return PaystackGateway(SECRET).valid_signature(body, signature)

    def succeed(self, reference: str, amount: int = FEE) -> None:
        self.results[reference] = TransactionResult(
            reference, "success", amount, "NGN", gateway_id="555", channel="card"
        )


@pytest.fixture
def gateway() -> Iterator[FakeGateway]:
    fake = FakeGateway()
    app.dependency_overrides[get_payment_gateway] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_payment_gateway, None)


@pytest.fixture
async def booking(
    session_factory: async_sessionmaker[AsyncSession], people: dict[str, Any]
) -> dict[str, Any]:
    """A Lagos booking a professional has accepted, waiting for the patient to pay."""
    async with session_factory() as db:
        lagos = State(name="Lagos")
        db.add(lagos)
        await db.flush()
        ikeja = LGA(state_id=lagos.id, name="Ikeja")
        db.add(ikeja)
        await db.flush()
        row = Booking(
            reference="CR-TEST01",
            patient_id=people["patient"].id,
            complaint="Knee pain",
            full_name="Ngozi Okafor",
            sex=Sex.FEMALE,
            age=60,
            phone_number="08031112222",
            state_id=lagos.id,
            lga_id=ikeja.id,
            status=BookingStatus.AWAITING_PAYMENT,
            fee_kobo=FEE,
        )
        db.add(row)
        await db.commit()
        return {"id": str(row.id), "state_id": lagos.id}


async def _set_status(
    session_factory: async_sessionmaker[AsyncSession], booking_id: str, status: BookingStatus
) -> None:
    async with session_factory() as db:
        row = await db.scalar(select(Booking).where(Booking.reference == "CR-TEST01"))
        assert row is not None and str(row.id) == booking_id
        row.status = status
        await db.commit()


async def _pay(client: AsyncClient, people: dict[str, Any], booking_id: str) -> Any:
    response = await client.post(f"/bookings/{booking_id}/pay", headers=people["patient_h"])
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _signed(event: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(event).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
    return body, {"x-paystack-signature": signature, "content-type": "application/json"}


def _charge_success(reference: str, amount: int = FEE) -> dict[str, Any]:
    return {
        "event": "charge.success",
        "data": {
            "id": 999,
            "reference": reference,
            "status": "success",
            "amount": amount,
            "currency": "NGN",
            "channel": "bank_transfer",
            "paid_at": "2026-12-17T10:00:00.000Z",
        },
    }


async def _count(session_factory: async_sessionmaker[AsyncSession], action: AuditAction) -> int:
    async with session_factory() as db:
        query = select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
        return await db.scalar(query) or 0


# --------------------------------------------------------------------------- patient flow


async def test_checkout_then_verify_marks_booking_paid(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    gateway: FakeGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    checkout = await _pay(client, people, booking["id"])
    assert checkout["amount_kobo"] == FEE
    assert checkout["authorization_url"].startswith("https://checkout.paystack.com/")
    sent = gateway.initialized[0]
    assert sent["email"] == "patient@example.com" and sent["amount"] == FEE
    assert sent["metadata"]["booking_reference"] == "CR-TEST01"

    # Clicking Pay again reuses the open checkout.
    assert (await _pay(client, people, booking["id"]))["reference"] == checkout["reference"]
    assert len(gateway.initialized) == 1

    verify_url = f"/payments/{checkout['reference']}/verify"
    pending = await client.post(verify_url, headers=people["patient_h"])
    assert pending.json()["data"]["payment"]["status"] == "pending"  # abandoned so far

    gateway.succeed(checkout["reference"])
    paid = await client.post(verify_url, headers=people["patient_h"])
    outcome = paid.json()["data"]
    assert outcome["payment"]["status"] == "success"
    assert outcome["payment"]["channel"] == "card"
    assert outcome["booking_status"] == "paid"

    # Verifying again changes nothing; paid bookings can't be cancelled or paid again.
    assert (await client.post(verify_url, headers=people["patient_h"])).status_code == 200
    assert await _count(session_factory, AuditAction.PAYMENT_SUCCEEDED) == 1
    cancel = await client.post(
        f"/bookings/{booking['id']}/cancel", json={}, headers=people["patient_h"]
    )
    assert cancel.status_code == 409
    again = await client.post(f"/bookings/{booking['id']}/pay", headers=people["patient_h"])
    assert again.status_code == 409

    history = await client.get(f"/bookings/{booking['id']}/payments", headers=people["patient_h"])
    assert [p["status"] for p in history.json()["data"]] == ["success"]


async def test_failed_payment_allows_a_new_checkout(
    client: AsyncClient, people: dict[str, Any], booking: dict[str, Any], gateway: FakeGateway
) -> None:
    first = await _pay(client, people, booking["id"])
    gateway.results[first["reference"]] = TransactionResult(
        first["reference"], "failed", FEE, "NGN", gateway_response="Declined"
    )
    failed = await client.post(
        f"/payments/{first['reference']}/verify", headers=people["patient_h"]
    )
    assert failed.json()["data"]["payment"]["status"] == "failed"
    assert failed.json()["data"]["booking_status"] == "awaiting_payment"

    second = await _pay(client, people, booking["id"])
    assert second["reference"] != first["reference"]


async def test_who_can_pay(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    gateway: FakeGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    url = f"/bookings/{booking['id']}/pay"
    assert (await client.post(url, headers=people["admin_h"])).status_code == 403
    checkout = await _pay(client, people, booking["id"])
    verify_url = f"/payments/{checkout['reference']}/verify"
    assert (await client.post(verify_url, headers=people["director_h"])).status_code == 403
    assert (
        await client.post("/payments/CRP-nope/verify", headers=people["patient_h"])
    ).status_code == 404

    await _set_status(session_factory, booking["id"], BookingStatus.REFERRED)
    assert (await client.post(url, headers=people["patient_h"])).status_code == 409


async def test_payments_not_configured(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "paystack_secret_key", None)
    gateway_module._gateway.cache_clear()
    try:
        response = await client.post(f"/bookings/{booking['id']}/pay", headers=people["patient_h"])
    finally:
        gateway_module._gateway.cache_clear()
    assert response.status_code == 503
    assert response.json()["status"] == "error"


# --------------------------------------------------------------------------- webhook


async def test_webhook_marks_paid_once_and_checks_signature(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    gateway: FakeGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    checkout = await _pay(client, people, booking["id"])
    body, headers = _signed(_charge_success(checkout["reference"]))

    forged = await client.post(
        WEBHOOK, content=body, headers=headers | {"x-paystack-signature": "0" * 128}
    )
    assert forged.status_code == 401
    unsigned = await client.post(
        WEBHOOK, content=body, headers={"content-type": "application/json"}
    )
    assert unsigned.status_code == 401

    for _ in range(2):  # Paystack may deliver the same event more than once
        response = await client.post(WEBHOOK, content=body, headers=headers)
        assert response.status_code == 200
    assert await _count(session_factory, AuditAction.PAYMENT_SUCCEEDED) == 1

    detail = await client.get(f"/bookings/{booking['id']}", headers=people["patient_h"])
    assert detail.json()["data"]["status"] == "paid"
    history = await client.get(f"/bookings/{booking['id']}/payments", headers=people["patient_h"])
    assert history.json()["data"][0]["channel"] == "bank_transfer"


async def test_webhook_ignores_other_events_and_unknown_references(
    client: AsyncClient, gateway: FakeGateway
) -> None:
    for event in (
        {"event": "transfer.success", "data": {"reference": "x"}},
        _charge_success("someone-elses-reference"),
    ):
        body, headers = _signed(event)
        assert (await client.post(WEBHOOK, content=body, headers=headers)).status_code == 200
    body, headers = _signed({"unexpected": True})
    assert (await client.post(WEBHOOK, content=body, headers=headers)).status_code == 400


async def test_unexpected_money_is_flagged_for_review(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    gateway: FakeGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    checkout = await _pay(client, people, booking["id"])
    # Underpaid: the money is recorded but the booking isn't marked paid.
    body, headers = _signed(_charge_success(checkout["reference"], amount=FEE - 100))
    await client.post(WEBHOOK, content=body, headers=headers)
    detail = await client.get(f"/bookings/{booking['id']}", headers=people["patient_h"])
    assert detail.json()["data"]["status"] == "awaiting_payment"

    flagged = await client.get(
        "/manage/payments", params={"needs_review": "true"}, headers=people["director_h"]
    )
    item = flagged.json()["data"]["items"][0]
    assert item["status"] == "success" and item["needs_review"] is True
    assert "expected 1500000" in item["review_reason"]
    assert item["booking"]["reference"] == "CR-TEST01"

    url = f"/manage/payments/{item['id']}/resolve"
    resolved = await client.post(
        url, json={"reason": "Refunded on Paystack"}, headers=people["director_h"]
    )
    assert resolved.json()["data"]["needs_review"] is False
    assert (
        await client.post(url, json={"reason": "Again"}, headers=people["director_h"])
    ).status_code == 409
    assert await _count(session_factory, AuditAction.PAYMENT_REVIEW_RESOLVED) == 1


async def test_payment_after_cancellation_is_flagged(
    client: AsyncClient,
    people: dict[str, Any],
    booking: dict[str, Any],
    gateway: FakeGateway,
) -> None:
    checkout = await _pay(client, people, booking["id"])
    await client.post(f"/bookings/{booking['id']}/cancel", json={}, headers=people["patient_h"])
    body, headers = _signed(_charge_success(checkout["reference"]))
    await client.post(WEBHOOK, content=body, headers=headers)

    detail = await client.get(f"/bookings/{booking['id']}", headers=people["patient_h"])
    assert detail.json()["data"]["status"] == "cancelled"
    payments = await client.get("/manage/payments", headers=people["director_h"])
    assert "'cancelled'" in payments.json()["data"]["items"][0]["review_reason"]


# --------------------------------------------------------------------------- staff


async def test_staff_see_payments_only_in_their_states(
    client: AsyncClient, people: dict[str, Any], booking: dict[str, Any], gateway: FakeGateway
) -> None:
    checkout = await _pay(client, people, booking["id"])
    listed = await client.get("/manage/payments", headers=people["admin_h"])
    assert listed.json()["data"]["total"] == 0
    payment_id = checkout["payment_id"]
    assert (
        await client.get(f"/manage/payments/{payment_id}", headers=people["admin_h"])
    ).status_code == 403

    grant = await client.post(
        f"/access/admins/{people['admin'].id}/states",
        json={"state_ids": [booking["state_id"]]},
        headers=people["director_h"],
    )
    assert grant.status_code == 201
    assert (await client.get("/manage/payments", headers=people["admin_h"])).json()["data"][
        "total"
    ] == 1

    # Staff can re-check a payment whose webhook never arrived.
    gateway.succeed(checkout["reference"])
    checked = await client.post(f"/manage/payments/{payment_id}/verify", headers=people["admin_h"])
    assert checked.json()["data"]["status"] == "success"
    assert checked.json()["data"]["booking"]["status"] == "paid"


# --------------------------------------------------------------------------- Paystack client


def _client_with(handler: Any) -> PaystackGateway:
    return PaystackGateway(
        SECRET, callback_url="https://crediblis.test/paid", transport=httpx.MockTransport(handler)
    )


async def test_paystack_client_initialize_and_verify() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        data: dict[str, Any]
        seen.append(request)
        if request.url.path == "/transaction/initialize":
            data = {"authorization_url": "https://checkout.paystack.com/abc", "access_code": "abc"}
        else:
            data = {
                "id": 1,
                "reference": "CRP-1",
                "status": "success",
                "amount": FEE,
                "currency": "NGN",
                "channel": "card",
                "paid_at": "2026-12-17T10:00:00Z",
            }
        return httpx.Response(200, json={"status": True, "message": "ok", "data": data})

    paystack = _client_with(handler)
    checkout = await paystack.initialize(
        reference="CRP-1", amount_kobo=FEE, email="p@example.com", metadata={"booking_id": "b"}
    )
    assert checkout.access_code == "abc"
    sent = json.loads(seen[0].content)
    assert sent["amount"] == FEE and sent["currency"] == "NGN"
    assert sent["callback_url"] == "https://crediblis.test/paid"
    assert seen[0].headers["authorization"] == f"Bearer {SECRET}"

    result = await paystack.verify("CRP-1")
    assert seen[1].url.path == "/transaction/verify/CRP-1"
    assert (result.status, result.amount_kobo, result.gateway_id) == ("success", FEE, "1")
    assert result.paid_at is not None and result.paid_at.tzinfo is not None


async def test_paystack_client_errors_become_bad_gateway() -> None:
    def rejected(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": False, "message": "Invalid key"})

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    for handler in (rejected, unreachable):
        with pytest.raises(BadGatewayError):
            await _client_with(handler).verify("CRP-1")


def test_paystack_signature() -> None:
    paystack = PaystackGateway(SECRET)
    body = b'{"event":"charge.success"}'
    good = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
    assert paystack.valid_signature(body, good)
    assert not paystack.valid_signature(body + b" ", good)
    assert not paystack.valid_signature(body, None)


def test_payments_are_not_mounted_in_the_real_app() -> None:
    from app.main import app as real_app

    paths = {getattr(route, "path", "") for route in real_app.routes}
    assert not any("/payments" in path or path.endswith("/pay") for path in paths)
