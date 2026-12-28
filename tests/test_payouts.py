from datetime import date, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.modules.audit.models import AuditLog
from tests.test_bookings import MakePro, _book, _grant, _refer, make_pro, places
from tests.test_case_notes import NOTE, _confirm, _consulted

__all__ = ["make_pro", "places"]  # fixtures used by the tests below

ACCOUNT = {"bank_name": "GTBank", "account_number": "0123456789", "account_name": "Musa Bello"}


async def _complete(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], pro: dict[str, Any],
    fee: int = 1_500_000,
) -> str:  # fmt: skip
    """Run a booking all the way to completed for `pro`; returns the booking id."""
    booking = await _book(client, people, places)
    referred = await _refer(client, people["director_h"], booking["id"], pro["id"], fee=fee)
    referral_id = referred.json()["data"]["referrals"][0]["id"]
    await client.post(f"/professionals/me/referrals/{referral_id}/accept", headers=pro["h"])
    await _confirm(client, people, booking["id"])
    response = await client.post(
        f"/professionals/me/referrals/{referral_id}/case-note",
        json=NOTE | {"consulted_at": _consulted()},
        headers=pro["h"],
    )
    assert response.status_code == 201, response.text
    return str(booking["id"])


@pytest.fixture
async def musa(make_pro: MakePro) -> dict[str, Any]:
    return await make_pro("Musa", "08060000001")  # a Kano professional


async def _earnings(client: AsyncClient, headers: dict[str, str], **params: Any) -> list[Any]:
    response = await client.get("/manage/earnings", params=params, headers=headers)
    items: list[Any] = response.json()["data"]["items"]
    return items


async def _payout(client: AsyncClient, headers: dict[str, str], pro_id: str, ids: list[str],
                  method: str = "bank_transfer", **extra: Any) -> Any:  # fmt: skip
    body = {
        "professional_id": pro_id,
        "earning_ids": ids,
        "method": method,
        "reference": "GTB-TRF-889",
        "paid_on": date.today().isoformat(),
    } | extra
    return await client.post("/manage/payouts", json=body, headers=headers)


# --------------------------------------------------------------------------- earnings


async def test_completing_a_booking_records_an_earning(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    musa: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _complete(client, people, places, musa)
    monkeypatch.setattr(settings, "professional_share_percent", 70)
    await _complete(client, people, places, musa, fee=1_000_001)

    mine = await client.get("/professionals/me/earnings", headers=musa["h"])
    amounts = sorted(e["amount_kobo"] for e in mine.json()["data"]["items"])
    assert amounts == [700_000, 1_500_000]  # 70% rounds down
    summary = await client.get("/professionals/me/earnings/summary", headers=musa["h"])
    assert summary.json()["data"] == {
        "unpaid_count": 2,
        "unpaid_kobo": 2_200_000,
        "paid_kobo": 0,
    }


async def test_staff_adjust_unpaid_earnings(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], musa: dict[str, Any]
) -> None:
    await _complete(client, people, places, musa)
    earning = (await _earnings(client, people["director_h"]))[0]
    url = f"/manage/earnings/{earning['id']}"
    missing_note = await client.patch(url, json={"amount_kobo": 1}, headers=people["director_h"])
    assert missing_note.status_code == 422
    adjusted = await client.patch(
        url,
        json={"amount_kobo": 1_200_000, "note": "Agreed rate for this case"},
        headers=people["director_h"],
    )
    data = adjusted.json()["data"]
    assert (
        data["amount_kobo"] == 1_200_000 and data["adjustment_note"] == "Agreed rate for this case"
    )


# --------------------------------------------------------------------------- payout account


async def test_payout_account(
    client: AsyncClient,
    people: dict[str, Any],
    musa: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    url = "/professionals/me/payout-account"
    assert (await client.get(url, headers=musa["h"])).status_code == 404
    bad = await client.put(url, json=ACCOUNT | {"account_number": "12345"}, headers=musa["h"])
    assert bad.status_code == 422
    assert (await client.put(url, json=ACCOUNT, headers=musa["h"])).status_code == 200
    changed = await client.put(
        url, json=ACCOUNT | {"account_number": "9876543210"}, headers=musa["h"]
    )
    assert changed.json()["data"]["account_number"] == "9876543210"

    staff_view = await client.get(
        f"/manage/professionals/{musa['id']}/payout-account", headers=people["director_h"]
    )
    assert staff_view.json()["data"]["bank_name"] == "GTBank"
    blocked = await client.get(
        f"/manage/professionals/{musa['id']}/payout-account", headers=people["admin_h"]
    )
    assert blocked.status_code == 403  # admin has no access to Kano

    async with session_factory() as db:
        rows = await db.scalars(select(AuditLog).where(AuditLog.action == "payout_account.updated"))
        details = [row.details for row in rows]
    assert len(details) == 2
    assert details[1] == {
        "bank_name": "GTBank",
        "account": "******3210",
        "previous_account": "******6789",
    }  # only masked numbers on record


# --------------------------------------------------------------------------- payouts


async def test_record_and_void_payout(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], musa: dict[str, Any]
) -> None:
    for _ in range(2):
        await _complete(client, people, places, musa)
    await client.put("/professionals/me/payout-account", json=ACCOUNT, headers=musa["h"])
    h = people["director_h"]

    balances = await client.get("/manage/payouts/balances", headers=h)
    balance = balances.json()["data"]["items"][0]
    assert balance["professional"]["id"] == musa["id"]
    assert (balance["unpaid_count"], balance["unpaid_kobo"]) == (2, 3_000_000)
    assert balance["has_payout_account"] is True

    ids = [e["id"] for e in await _earnings(client, h)]
    recorded = await _payout(client, h, musa["id"], ids)
    assert recorded.status_code == 201, recorded.text
    payout = recorded.json()["data"]
    assert payout["amount_kobo"] == 3_000_000
    assert payout["account_number"] == "0123456789"  # snapshot of the account used
    assert len(payout["earnings"]) == 2

    # Paying the same earnings twice is refused, and paid earnings are locked.
    again = await _payout(client, h, musa["id"], ids[:1])
    assert again.status_code == 409
    assert again.json()["data"]["invalid_earning_ids"] == ids[:1]
    locked = await client.patch(
        f"/manage/earnings/{ids[0]}", json={"amount_kobo": 1, "note": "Too late"}, headers=h
    )
    assert locked.status_code == 409
    assert (await client.get("/manage/payouts/balances", headers=h)).json()["data"]["total"] == 0

    seen = await client.get("/professionals/me/payouts", headers=musa["h"])
    assert seen.json()["data"]["items"][0]["reference"] == "GTB-TRF-889"
    summary = await client.get("/professionals/me/earnings/summary", headers=musa["h"])
    assert summary.json()["data"]["paid_kobo"] == 3_000_000

    void_url = f"/manage/payouts/{payout['id']}/void"
    voided = await client.post(void_url, json={"reason": "Wrong professional"}, headers=h)
    assert voided.json()["data"]["status"] == "voided"
    assert voided.json()["data"]["earnings"] == []
    assert (await client.post(void_url, json={"reason": "Again"}, headers=h)).status_code == 409
    assert {e["status"] for e in await _earnings(client, h)} == {"unpaid"}
    # The earnings can be paid again after voiding.
    assert (await _payout(client, h, musa["id"], ids, method="cash")).status_code == 201


async def test_payout_validation(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    musa: dict[str, Any],
    make_pro: MakePro,
) -> None:
    await _complete(client, people, places, musa)
    h = people["director_h"]
    ids = [e["id"] for e in await _earnings(client, h)]

    no_account = await _payout(client, h, musa["id"], ids)
    assert no_account.status_code == 400  # bank transfer needs an account on file
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert (
        await _payout(client, h, musa["id"], ids, method="cash", paid_on=tomorrow)
    ).status_code == 400
    assert (await _payout(client, h, musa["id"], [], method="cash")).status_code == 422

    other = await make_pro("Amina", "08060000002")
    wrong_owner = await _payout(client, h, other["id"], ids, method="cash")
    assert wrong_owner.status_code == 409
    cash = await _payout(client, h, musa["id"], ids, method="cash")
    assert cash.status_code == 201 and cash.json()["data"]["account_number"] is None


async def test_payouts_are_state_scoped(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], musa: dict[str, Any]
) -> None:
    """Staff handle payouts for professionals in their states (Musa is in Kano)."""
    await _complete(client, people, places, musa)
    ids = [e["id"] for e in await _earnings(client, people["director_h"])]
    h = people["admin_h"]
    assert await _earnings(client, h) == []
    assert (await client.get("/manage/payouts/balances", headers=h)).json()["data"]["total"] == 0
    assert (await _payout(client, h, musa["id"], ids, method="cash")).status_code == 403

    await _grant(client, people, places["kano"])
    assert len(await _earnings(client, h)) == 1
    assert (await _payout(client, h, musa["id"], ids, method="cash")).status_code == 201
    listed = await client.get("/manage/payouts", headers=h)
    assert listed.json()["data"]["items"][0]["recorded_by_id"] == str(people["admin"].id)
    assert (await client.get("/manage/payouts", headers=people["patient_h"])).status_code == 403
    assert (await client.get("/professionals/me/earnings", headers=h)).status_code == 403
