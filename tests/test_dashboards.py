from datetime import timedelta
from typing import Any

from httpx import AsyncClient

from app.core.clock import local_today
from tests.test_bookings import MakePro, _book, _booking, _grant, _refer, make_pro, places
from tests.test_payouts import _complete, musa

__all__ = ["make_pro", "musa", "places"]  # fixtures used by the tests below


async def _get(client: AsyncClient, path: str, headers: dict[str, str], **params: Any) -> Any:
    response = await client.get(f"/dashboards/{path}", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _clinical(client: AsyncClient, people: dict[str, Any]) -> None:
    response = await client.put(
        f"/access/admins/{people['admin'].id}/clinical-access",
        json={"enabled": True},
        headers=people["director_h"],
    )
    assert response.status_code == 200


# --------------------------------------------------------------------------- director


async def test_director_dashboard(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    musa: dict[str, Any],
) -> None:
    await _complete(client, people, places, musa)  # Lagos, completed, ₦15,000
    await _book(client, people, places)  # Lagos, pending
    kano = await client.post(
        "/bookings",
        json=_booking(places, state_id=places["kano"], lga_id=places["nassarawa"]),
        headers=people["patient_h"],
    )
    await client.post(
        f"/bookings/{kano.json()['data']['id']}/cancel", json={}, headers=people["patient_h"]
    )

    data = await _get(client, "director", people["director_h"])
    assert data["period"]["date_to"] == local_today().isoformat()
    assert data["period"]["timezone"] == "Africa/Lagos"
    bookings = data["bookings"]
    assert bookings["created"] == 3
    assert bookings["by_status"] == {"completed": 1, "pending": 1, "cancelled": 1}
    assert bookings["consultations"] == 1
    assert len(bookings["daily"]) == 30
    assert sum(d["count"] for d in bookings["daily"]) == 3

    lagos, kano_stats = data["states"]  # busiest first
    assert (lagos["state"]["name"], lagos["bookings"], lagos["completed"]) == ("Lagos", 2, 1)
    assert lagos["in_progress"] == 1
    assert (kano_stats["state"]["name"], kano_stats["cancelled"]) == ("Kano", 1)

    assert data["money"] == {
        "fees_confirmed_kobo": 1_500_000,
        "earnings_accrued_kobo": 1_500_000,
        "payouts_kobo": 0,
        "outstanding_kobo": 1_500_000,
    }
    assert data["professionals"]["by_status"] == {"approved": 1}
    assert data["people"]["patients"] == 1 and data["people"]["active_admins"] == 2
    assert {s["name"] for s in data["states_without_admin"]} == {"Lagos", "Kano"}

    await _grant(client, people, places["lagos"])
    data = await _get(client, "director", people["director_h"])
    assert [s["name"] for s in data["states_without_admin"]] == ["Kano"]


async def test_director_period_validation(client: AsyncClient, people: dict[str, Any]) -> None:
    h = people["director_h"]
    today = local_today()
    reversed_period = await client.get(
        "/dashboards/director",
        params={"date_from": today.isoformat(), "date_to": (today - timedelta(days=1)).isoformat()},
        headers=h,
    )
    assert reversed_period.status_code == 422
    too_long = await client.get(
        "/dashboards/director",
        params={"date_from": (today - timedelta(days=400)).isoformat()},
        headers=h,
    )
    assert too_long.status_code == 422
    # A past period excludes today's bookings.
    old = await _get(
        client, "director", h,
        date_from=(today - timedelta(days=60)).isoformat(),
        date_to=(today - timedelta(days=31)).isoformat(),
    )  # fmt: skip
    assert old["bookings"]["created"] == 0 and len(old["bookings"]["daily"]) == 30
    assert (await client.get("/dashboards/director", headers=people["admin_h"])).status_code == 403


# --------------------------------------------------------------------------- admin


async def test_admin_dashboard_is_scoped_to_their_states(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    make_pro: MakePro,
) -> None:
    await _grant(client, people, places["lagos"])
    pending = await _book(client, people, places)
    referred = await _book(client, people, places)
    pro = await make_pro("Musa", "08060000001")
    await _refer(client, people["admin_h"], referred["id"], pro["id"])
    await client.post(  # a Kano booking the admin can't see
        "/bookings",
        json=_booking(places, state_id=places["kano"], lga_id=places["nassarawa"]),
        headers=people["patient_h"],
    )

    data = await _get(client, "admin", people["admin_h"])
    assert [s["name"] for s in data["states"]] == ["Lagos"]
    assert data["bookings_to_refer"]["count"] == 1
    assert data["bookings_to_refer"]["oldest_at"] is not None
    assert data["referrals_awaiting_response"]["count"] == 1
    assert data["bookings_awaiting_payment"]["count"] == 0
    assert data["case_notes_to_review"] is None  # no clinical access
    assert data["unread_notifications"] == 2  # the two Lagos bookings
    assert pending["id"]

    await _clinical(client, people)
    assert (await _get(client, "admin", people["admin_h"]))["case_notes_to_review"]["count"] == 0

    director = await _get(client, "admin", people["director_h"])
    assert director["states"] is None  # all states
    assert director["bookings_to_refer"]["count"] == 2


async def test_admin_dashboard_money_and_care_queues(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    musa: dict[str, Any],
) -> None:
    await _grant(client, people, places["kano"])  # Musa's state, for payouts
    await _complete(client, people, places, musa)  # a Lagos booking, Kano professional
    data = await _get(client, "admin", people["admin_h"])
    assert (data["professionals_owed"], data["owed_kobo"]) == (1, 1_500_000)
    assert data["bookings_to_refer"]["count"] == 0  # the booking is in Lagos


# --------------------------------------------------------------------------- professional, patient


async def test_professional_dashboard(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    musa: dict[str, Any],
) -> None:
    await _complete(client, people, places, musa)
    waiting = await _book(client, people, places)
    await _refer(client, people["director_h"], waiting["id"], musa["id"])

    data = await _get(client, "professional", musa["h"])
    assert data["status"] == "approved"
    assert data["referrals_awaiting_response"] == 1
    assert data["ready_to_consult"] == 0
    assert (data["completed_this_month"], data["completed_total"]) == (1, 1)
    assert data["earnings"] == {"unpaid_count": 1, "unpaid_kobo": 1_500_000, "paid_kobo": 0}
    assert data["last_payout"] is None
    assert data["unread_notifications"] >= 1


async def test_patient_dashboard(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    await _book(client, people, places)
    data = await _get(client, "patient", people["patient_h"])
    assert data == {
        "bookings_by_status": {"pending": 1},
        "awaiting_payment": 0,
        "unread_notifications": 0,
    }
    assert (await client.get("/dashboards/patient", headers=people["admin_h"])).status_code == 403
    assert (
        await client.get("/dashboards/professional", headers=people["patient_h"])
    ).status_code == 403
