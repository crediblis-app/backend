from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.audit.models import AuditLog
from app.modules.catalog.models import Service
from app.modules.locations.models import LGA, State
from app.modules.professionals.models import ProfessionalProfile, ProfessionalStatus
from app.modules.users.models import User, UserRole

MANAGE = "/manage/bookings"
MakePro = Callable[..., Awaitable[dict[str, Any]]]


@pytest.fixture
async def places(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    async with session_factory() as db:
        lagos, kano = State(name="Lagos"), State(name="Kano")
        db.add_all([lagos, kano])
        await db.flush()
        ikeja, nassarawa = (
            LGA(state_id=lagos.id, name="Ikeja"),
            LGA(state_id=kano.id, name="Nassarawa"),
        )
        physio = Service(name="Physiotherapy", slug="physiotherapy", summary="Home physio")
        retired = Service(name="Old", slug="old", summary="Gone", is_active=False)
        db.add_all([ikeja, nassarawa, physio, retired])
        await db.commit()
        return {
            "lagos": lagos.id,
            "kano": kano.id,
            "ikeja": ikeja.id,
            "nassarawa": nassarawa.id,
            "physio": str(physio.id),
            "retired": str(retired.id),
        }


@pytest.fixture
async def make_pro(
    session_factory: async_sessionmaker[AsyncSession],
    make_user: Callable[..., Awaitable[User]],
    login: Callable[..., Awaitable[dict[str, str]]],
    places: dict[str, Any],
) -> MakePro:
    """An approved professional (by default in Kano) with an auth header."""

    async def _make(
        name: str,
        phone: str,
        *,
        state: str = "kano",
        status: ProfessionalStatus = ProfessionalStatus.APPROVED,
    ) -> dict[str, Any]:
        email = f"{name.lower()}@example.com"
        user = await make_user(
            UserRole.PROFESSIONAL, email=email, phone_number=phone, first_name=name
        )
        async with session_factory() as db:
            profile = ProfessionalProfile(
                user_id=user.id,
                profession="nurse",
                license_number=f"LIC-{phone}",
                years_of_experience=5,
                state_id=places[state],
                address="1 Hospital Road",
                status=status,
            )
            db.add(profile)
            await db.commit()
            return {"id": str(profile.id), "h": await login(email)}

    return _make


def _booking(places: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    body = {
        "service_id": places["physio"],
        "complaint": "Lower back pain after a fall",
        "full_name": "Mama Ngozi Okafor",
        "sex": "female",
        "age": 67,
        "phone_number": "08031112222",
        "state_id": places["lagos"],
        "lga_id": places["ikeja"],
        "address": "5 Allen Avenue, Ikeja",
    }
    return body | overrides


async def _book(client: AsyncClient, people: dict[str, Any], places: dict[str, Any]) -> Any:
    response = await client.post("/bookings", json=_booking(places), headers=people["patient_h"])
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def _grant(client: AsyncClient, people: dict[str, Any], state_id: int) -> None:
    response = await client.post(
        f"/access/admins/{people['admin'].id}/states",
        json={"state_ids": [state_id]},
        headers=people["director_h"],
    )
    assert response.status_code == 201


async def _refer(client: AsyncClient, headers: dict[str, str], booking_id: str, pro_id: str,
                 fee: int = 1_500_000) -> Any:  # fmt: skip
    return await client.post(
        f"{MANAGE}/{booking_id}/refer",
        json={"professional_id": pro_id, "fee_kobo": fee, "note": "Elderly patient"},
        headers=headers,
    )


async def _actions(session_factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with session_factory() as db:
        rows = await db.scalars(select(AuditLog.action).order_by(AuditLog.created_at))
        return list(rows)


# --------------------------------------------------------------------------- patients


async def test_patient_books_and_tracks(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    booking = await _book(client, people, places)
    assert booking["status"] == "pending"
    assert booking["reference"].startswith("CR-") and len(booking["reference"]) == 9
    assert booking["service"]["name"] == "Physiotherapy"
    assert (booking["state"]["name"], booking["lga"]["name"]) == ("Lagos", "Ikeja")
    assert booking["professional"] is None and booking["fee_kobo"] is None

    mine = await client.get("/bookings", headers=people["patient_h"])
    assert mine.json()["data"]["total"] == 1
    one = await client.get(f"/bookings/{booking['id']}", headers=people["patient_h"])
    assert one.json()["data"]["id"] == booking["id"]


async def test_booking_validation(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    h = people["patient_h"]
    cases = [
        (_booking(places, service_id=None, complaint=None), 422),
        (_booking(places, lga_id=places["nassarawa"]), 400),
        (_booking(places, service_id=places["retired"]), 400),
        (_booking(places, age=150), 422),
        (_booking(places, phone_number="12"), 422),
    ]
    for body, expected in cases:
        response = await client.post("/bookings", json=body, headers=h)
        assert response.status_code == expected, (body, response.text)
    # Complaint alone is fine.
    response = await client.post("/bookings", json=_booking(places, service_id=None), headers=h)
    assert response.status_code == 201


async def test_only_patients_book_and_see_only_their_own(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    make_user: Callable[..., Awaitable[User]],
    login: Callable[..., Awaitable[dict[str, str]]],
) -> None:
    staff = await client.post("/bookings", json=_booking(places), headers=people["admin_h"])
    assert staff.status_code == 403
    booking = await _book(client, people, places)

    await make_user(UserRole.PATIENT, email="other@example.com", phone_number="08000000999")
    other = await login("other@example.com")
    assert (await client.get(f"/bookings/{booking['id']}", headers=other)).status_code == 404
    assert (await client.get("/bookings", headers=other)).json()["data"]["total"] == 0


# --------------------------------------------------------------------------- staff


async def test_admins_only_see_bookings_in_their_states(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    booking = await _book(client, people, places)
    url = f"{MANAGE}/{booking['id']}"

    assert (await client.get(MANAGE, headers=people["admin_h"])).json()["data"]["total"] == 0
    assert (await client.get(url, headers=people["admin_h"])).status_code == 403

    await _grant(client, people, places["lagos"])
    listed = await client.get(MANAGE, headers=people["admin_h"])
    assert listed.json()["data"]["items"][0]["patient"]["email"] == "patient@example.com"
    assert (await client.get(url, headers=people["admin_h"])).status_code == 200
    # The director sees everything.
    assert (await client.get(MANAGE, headers=people["director_h"])).json()["data"]["total"] == 1
    assert (await client.get(MANAGE, headers=people["patient_h"])).status_code == 403

    search = await client.get(
        MANAGE, params={"q": booking["reference"].lower()}, headers=people["director_h"]
    )
    assert search.json()["data"]["total"] == 1


async def test_full_referral_flow_with_cross_state_professional(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    make_pro: MakePro,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _grant(client, people, places["lagos"])
    booking = await _book(client, people, places)  # Lagos patient
    pro = await make_pro("Musa", "08060000001")  # Kano professional

    candidates = await client.get(f"{MANAGE}/{booking['id']}/candidates", headers=people["admin_h"])
    assert [c["id"] for c in candidates.json()["data"]["items"]] == [pro["id"]]

    referred = await _refer(client, people["admin_h"], booking["id"], pro["id"])
    assert referred.status_code == 200, referred.text
    data = referred.json()["data"]
    assert data["status"] == "referred" and data["fee_kobo"] == 1_500_000
    assert data["referrals"][0]["professional"]["first_name"] == "Musa"

    # The professional sees the case but not the contact details yet.
    inbox = await client.get("/professionals/me/referrals", headers=pro["h"])
    referral = inbox.json()["data"]["items"][0]
    assert referral["booking_reference"] == booking["reference"]
    assert referral["note"] == "Elderly patient"
    assert referral["phone_number"] is None and referral["address"] is None

    accepted = await client.post(
        f"/professionals/me/referrals/{referral['id']}/accept", headers=pro["h"]
    )
    assert accepted.status_code == 200
    assert accepted.json()["data"]["phone_number"] == "08031112222"
    again = await client.post(
        f"/professionals/me/referrals/{referral['id']}/accept", headers=pro["h"]
    )
    assert again.status_code == 409

    patient_view = await client.get(f"/bookings/{booking['id']}", headers=people["patient_h"])
    view = patient_view.json()["data"]
    assert view["status"] == "awaiting_payment"
    assert view["professional"]["first_name"] == "Musa"
    assert view["professional"]["state"]["name"] == "Kano"

    actions = await _actions(session_factory)
    assert actions[-3:] == ["booking.created", "booking.referred", "referral.accepted"]


async def test_decline_returns_booking_to_queue_and_blocks_re_referral(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], make_pro: MakePro
) -> None:
    booking = await _book(client, people, places)
    musa = await make_pro("Musa", "08060000001")
    amina = await make_pro("Amina", "08060000002", state="lagos")
    h = people["director_h"]
    await _refer(client, h, booking["id"], musa["id"])

    # Only one active referral at a time.
    assert (await _refer(client, h, booking["id"], amina["id"])).status_code == 409

    referral = (await client.get("/professionals/me/referrals", headers=musa["h"])).json()
    referral_id = referral["data"]["items"][0]["id"]
    url = f"/professionals/me/referrals/{referral_id}/decline"
    assert (await client.post(url, json={}, headers=musa["h"])).status_code == 422
    declined = await client.post(url, json={"reason": "Travelling"}, headers=musa["h"])
    assert declined.json()["data"]["status"] == "declined"

    detail = (await client.get(f"{MANAGE}/{booking['id']}", headers=h)).json()["data"]
    assert detail["status"] == "pending"
    assert detail["referrals"][0]["response_reason"] == "Travelling"

    candidates = await client.get(f"{MANAGE}/{booking['id']}/candidates", headers=h)
    assert [c["id"] for c in candidates.json()["data"]["items"]] == [amina["id"]]
    assert (await _refer(client, h, booking["id"], musa["id"])).status_code == 409
    second = await _refer(client, h, booking["id"], amina["id"], fee=2_000_000)
    assert second.status_code == 200
    assert len(second.json()["data"]["referrals"]) == 2


async def test_only_approved_professionals_can_be_referred(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], make_pro: MakePro
) -> None:
    booking = await _book(client, people, places)
    pending = await make_pro("Pending", "08060000003", status=ProfessionalStatus.VERIFIED)
    response = await _refer(client, people["director_h"], booking["id"], pending["id"])
    assert response.status_code == 400
    candidates = await client.get(
        f"{MANAGE}/{booking['id']}/candidates", headers=people["director_h"]
    )
    assert candidates.json()["data"]["total"] == 0

    bad_fee = await client.post(
        f"{MANAGE}/{booking['id']}/refer",
        json={"professional_id": pending["id"], "fee_kobo": 0},
        headers=people["director_h"],
    )
    assert bad_fee.status_code == 422


async def test_admin_outside_state_cannot_refer(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], make_pro: MakePro
) -> None:
    await _grant(client, people, places["kano"])  # but the booking is in Lagos
    booking = await _book(client, people, places)
    pro = await make_pro("Musa", "08060000001")
    assert (await _refer(client, people["admin_h"], booking["id"], pro["id"])).status_code == 403


async def test_withdraw_and_cancel(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    make_pro: MakePro,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    booking = await _book(client, people, places)
    pro = await make_pro("Musa", "08060000001")
    h = people["director_h"]
    url = f"{MANAGE}/{booking['id']}"

    assert (
        await client.post(f"{url}/withdraw-referral", json={"reason": "None yet"}, headers=h)
    ).status_code == 409
    await _refer(client, h, booking["id"], pro["id"])
    withdrawn = await client.post(
        f"{url}/withdraw-referral", json={"reason": "Patient asked for a female nurse"}, headers=h
    )
    assert withdrawn.json()["data"]["status"] == "pending"
    assert withdrawn.json()["data"]["referrals"][0]["status"] == "withdrawn"

    # A withdrawn referral can no longer be answered.
    referral_id = withdrawn.json()["data"]["referrals"][0]["id"]
    late = await client.post(f"/professionals/me/referrals/{referral_id}/accept", headers=pro["h"])
    assert late.status_code == 409

    # Re-refer, then the patient cancels: the active referral is withdrawn with it.
    await _refer(client, h, booking["id"], pro["id"])
    cancelled = await client.post(
        f"/bookings/{booking['id']}/cancel",
        json={"reason": "Feeling better"},
        headers=people["patient_h"],
    )
    assert cancelled.json()["data"]["status"] == "cancelled"
    detail = (await client.get(url, headers=h)).json()["data"]
    assert [r["status"] for r in detail["referrals"]] == ["withdrawn", "withdrawn"]
    assert detail["cancelled_by_id"] == str(people["patient"].id)

    again = await client.post(f"{url}/cancel", json={"reason": "Duplicate"}, headers=h)
    assert again.status_code == 409
    assert "booking.cancelled" in await _actions(session_factory)


async def test_professionals_only_see_their_own_referrals(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], make_pro: MakePro
) -> None:
    booking = await _book(client, people, places)
    musa = await make_pro("Musa", "08060000001")
    amina = await make_pro("Amina", "08060000002")
    referred = await _refer(client, people["director_h"], booking["id"], musa["id"])
    referral_id = referred.json()["data"]["referrals"][0]["id"]

    url = f"/professionals/me/referrals/{referral_id}"
    assert (await client.get(url, headers=amina["h"])).status_code == 404
    assert (await client.post(f"{url}/accept", headers=amina["h"])).status_code == 404
    assert (await client.get(url, headers=people["patient_h"])).status_code == 403
