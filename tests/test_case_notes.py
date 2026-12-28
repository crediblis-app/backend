import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.audit.models import AuditLog
from app.modules.follow_ups.models import FollowUp, FollowUpStatus
from tests.test_bookings import MakePro, _book, _grant, _refer, make_pro, places

__all__ = ["make_pro", "places"]  # fixtures used by the tests below

NOTE = {
    "mode": "home_visit",
    "presenting_complaint": "Lower back pain for two weeks after a fall",
    "history": "Hypertensive, on amlodipine",
    "examination": "Tender L4-L5, no neurological deficit",
    "assessment": "Mechanical lower back pain",
    "plan": "Physiotherapy twice weekly, analgesia, review in two weeks",
    "prescriptions": "Paracetamol 1g three times daily for 5 days",
}


def _consulted() -> str:
    """Just now: a consultation can't predate the booking, which the fixture just created."""
    return datetime.now(UTC).isoformat()


@pytest.fixture
async def paid(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any], make_pro: MakePro
) -> dict[str, Any]:
    """A Lagos booking accepted by a Kano professional, with payment confirmed by staff."""
    booking = await _book(client, people, places)
    pro = await make_pro("Musa", "08060000001")
    referred = await _refer(client, people["director_h"], booking["id"], pro["id"])
    referral_id = referred.json()["data"]["referrals"][0]["id"]
    accepted = await client.post(
        f"/professionals/me/referrals/{referral_id}/accept", headers=pro["h"]
    )
    assert accepted.status_code == 200
    return {"booking": booking, "pro": pro, "referral_id": referral_id}


async def _confirm(client: AsyncClient, people: dict[str, Any], booking_id: str) -> Any:
    response = await client.post(
        f"/manage/bookings/{booking_id}/confirm-payment",
        json={"note": "Transfer ref 0042"},
        headers=people["director_h"],
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _note_url(case: dict[str, Any]) -> str:
    return f"/professionals/me/referrals/{case['referral_id']}/case-note"


async def _submit(client: AsyncClient, case: dict[str, Any], **extra: Any) -> Any:
    body = NOTE | {"consulted_at": _consulted()} | extra
    return await client.post(_note_url(case), json=body, headers=case["pro"]["h"])


async def _clinical_access(client: AsyncClient, people: dict[str, Any]) -> None:
    response = await client.put(
        f"/access/admins/{people['admin'].id}/clinical-access",
        json={"enabled": True},
        headers=people["director_h"],
    )
    assert response.status_code == 200


async def _audit(session_factory: async_sessionmaker[AsyncSession]) -> list[AuditLog]:
    async with session_factory() as db:
        return list(await db.scalars(select(AuditLog).order_by(AuditLog.created_at)))


# --------------------------------------------------------------------------- payment confirmation


async def test_staff_confirm_external_payment(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any]
) -> None:
    booking_id = paid["booking"]["id"]
    # The professional can't record the consultation before payment.
    assert (await _submit(client, paid)).status_code == 409

    data = await _confirm(client, people, booking_id)
    assert data["status"] == "paid"
    assert data["payment_note"] == "Transfer ref 0042"
    assert data["payment_confirmed_by_id"] == str(people["director"].id)

    again = await client.post(
        f"/manage/bookings/{booking_id}/confirm-payment", json={}, headers=people["director_h"]
    )
    assert again.status_code == 409
    inbox = await client.get("/professionals/me/referrals", headers=paid["pro"]["h"])
    assert inbox.json()["data"]["items"][0]["booking_status"] == "paid"
    cancel = await client.post(
        f"/bookings/{booking_id}/cancel", json={}, headers=people["patient_h"]
    )
    assert cancel.status_code == 409


async def test_payment_confirmation_needs_state_access(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any]
) -> None:
    url = f"/manage/bookings/{paid['booking']['id']}/confirm-payment"
    assert (await client.post(url, json={}, headers=people["admin_h"])).status_code == 403
    assert (await client.post(url, json={}, headers=people["patient_h"])).status_code == 403


# --------------------------------------------------------------------------- case notes


async def test_case_note_completes_booking_and_schedules_follow_up(
    client: AsyncClient,
    people: dict[str, Any],
    paid: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    response = await _submit(client, paid, follow_up_in_days=14, follow_up_reason="Pain review")
    assert response.status_code == 201, response.text
    note = response.json()["data"]
    assert note["status"] == "submitted"
    assert note["booking"]["status"] == "completed"
    assert note["professional"]["first_name"] == "Musa"

    assert (await _submit(client, paid)).status_code == 409  # one per booking
    mine = await client.get(_note_url(paid), headers=paid["pro"]["h"])
    assert mine.json()["data"]["assessment"] == NOTE["assessment"]

    follow_ups = await client.get("/manage/follow-ups", headers=people["director_h"])
    item = follow_ups.json()["data"]["items"][0]
    assert item["purpose"] == "Pain review" and item["status"] == "pending"
    expected = (datetime.now(UTC) + timedelta(days=14)).date()
    assert item["due_on"] == expected.isoformat()

    patient_view = await client.get(
        f"/bookings/{paid['booking']['id']}", headers=people["patient_h"]
    )
    assert patient_view.json()["data"]["status"] == "completed"
    assert "assessment" not in patient_view.text  # patients never see clinical content

    actions = [row.action for row in await _audit(session_factory)]
    assert "case_note.submitted" in actions and "follow_up.created" in actions


async def test_case_note_validation(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any]
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert (await _submit(client, paid, consulted_at=future)).status_code == 400
    before_booking = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    assert (await _submit(client, paid, consulted_at=before_booking)).status_code == 400
    naive = datetime.now().replace(tzinfo=None).isoformat()
    assert (await _submit(client, paid, consulted_at=naive)).status_code == 422
    assert (await _submit(client, paid, assessment="")).status_code == 422
    assert (await _submit(client, paid, mode="carrier_pigeon")).status_code == 422


async def test_only_the_accepting_professional_writes_the_note(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any], make_pro: MakePro
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    other = await make_pro("Amina", "08060000002")
    url = _note_url(paid)
    body = NOTE | {"consulted_at": _consulted()}
    assert (await client.post(url, json=body, headers=other["h"])).status_code == 404
    assert (await client.post(url, json=body, headers=people["admin_h"])).status_code == 403
    assert (await client.get(url, headers=paid["pro"]["h"])).status_code == 404  # none yet


async def test_clinical_access_is_required_and_views_are_audited(
    client: AsyncClient,
    people: dict[str, Any],
    paid: dict[str, Any],
    places: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    note_id = (await _submit(client, paid)).json()["data"]["id"]
    url = f"/manage/case-notes/{note_id}"

    # State access alone is not enough.
    await _grant(client, people, places["lagos"])
    assert (await client.get(url, headers=people["admin_h"])).status_code == 403
    assert (await client.get("/manage/case-notes", headers=people["admin_h"])).status_code == 403

    await _clinical_access(client, people)
    listed = await client.get("/manage/case-notes", headers=people["admin_h"])
    summary = listed.json()["data"]["items"][0]
    assert summary["id"] == note_id and "assessment" not in summary

    opened = await client.get(url, headers=people["admin_h"])
    assert opened.json()["data"]["plan"] == NOTE["plan"]
    views = [r for r in await _audit(session_factory) if r.action == "case_note.viewed"]
    assert len(views) == 1 and views[0].actor_id == people["admin"].id
    assert "Mechanical" not in str(views[0].details)  # no clinical content in the audit log

    # Clinical access without the state isn't enough either.
    await client.put(
        f"/access/admins/{people['admin2'].id}/clinical-access",
        json={"enabled": True},
        headers=people["director_h"],
    )
    assert (await client.get(url, headers=people["admin2_h"])).status_code == 403
    # The director sees everything.
    assert (await client.get(url, headers=people["director_h"])).status_code == 200


async def test_review_and_return_cycle(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any]
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    note_id = (await _submit(client, paid)).json()["data"]["id"]
    h = people["director_h"]
    base = f"/manage/case-notes/{note_id}"

    # The professional can't edit a note that hasn't been returned.
    patch = await client.patch(
        _note_url(paid), json={"plan": "Updated plan"}, headers=paid["pro"]["h"]
    )
    assert patch.status_code == 409

    returned = await client.post(f"{base}/return", json={"comment": "Add vital signs"}, headers=h)
    assert returned.json()["data"]["status"] == "returned"
    assert (await client.post(f"{base}/review", json={}, headers=h)).status_code == 409

    fixed = await client.patch(
        _note_url(paid),
        json={"examination": "BP 130/85. Tender L4-L5, no neurological deficit"},
        headers=paid["pro"]["h"],
    )
    assert fixed.json()["data"]["status"] == "submitted"
    assert fixed.json()["data"]["examination"].startswith("BP 130/85")

    reviewed = await client.post(f"{base}/review", json={"comment": "Thorough"}, headers=h)
    data = reviewed.json()["data"]
    assert data["status"] == "reviewed" and data["reviewed_by_id"] == str(people["director"].id)
    locked = await client.patch(_note_url(paid), json={"plan": "x" * 5}, headers=paid["pro"]["h"])
    assert locked.status_code == 409


# --------------------------------------------------------------------------- follow-ups


async def test_follow_up_lifecycle(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any], places: dict[str, Any]
) -> None:
    booking_id = paid["booking"]["id"]
    create_url = f"/manage/bookings/{booking_id}/follow-ups"
    due = (date.today() + timedelta(days=7)).isoformat()
    body = {"due_on": due, "purpose": "Check pain levels"}
    h = people["director_h"]

    # Not before the consultation is done.
    await _confirm(client, people, booking_id)
    assert (await client.post(create_url, json=body, headers=h)).status_code == 409
    await _submit(client, paid)

    past = {"due_on": "2020-01-01", "purpose": "Too late"}
    assert (await client.post(create_url, json=past, headers=h)).status_code == 400
    created = await client.post(create_url, json=body, headers=h)
    assert created.status_code == 201
    follow_up = created.json()["data"]
    assert follow_up["booking"]["phone_number"] == "08031112222"

    url = f"/manage/follow-ups/{follow_up['id']}"
    later = (date.today() + timedelta(days=10)).isoformat()
    moved = await client.patch(url, json={"due_on": later}, headers=h)
    assert moved.json()["data"]["due_on"] == later

    # Admins only see follow-ups in their states.
    assert (await client.get(url, headers=people["admin_h"])).status_code == 403
    await _grant(client, people, places["lagos"])
    done = await client.post(
        f"{url}/complete", json={"outcome": "Pain much better"}, headers=people["admin_h"]
    )
    assert done.json()["data"]["status"] == "completed"
    assert done.json()["data"]["closed_by_id"] == str(people["admin"].id)
    assert (
        await client.post(f"{url}/cancel", json={"reason": "Oops"}, headers=h)
    ).status_code == 409

    pending = await client.get("/manage/follow-ups", params={"status": "pending"}, headers=h)
    assert pending.json()["data"]["total"] == 0


async def test_follow_up_overdue_filter(
    client: AsyncClient,
    people: dict[str, Any],
    paid: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    await _submit(client, paid, follow_up_in_days=7)
    async with session_factory() as db:  # one more, already past due
        db.add(
            FollowUp(
                booking_id=uuid.UUID(paid["booking"]["id"]),
                due_on=date.today() - timedelta(days=2),
                purpose="Missed call",
                status=FollowUpStatus.PENDING,
            )
        )
        await db.commit()
    h = people["director_h"]
    overdue = await client.get("/manage/follow-ups", params={"overdue": "true"}, headers=h)
    assert overdue.json()["data"]["total"] == 1
    assert overdue.json()["data"]["items"][0]["purpose"] == "Missed call"
    upcoming = await client.get("/manage/follow-ups", params={"overdue": "false"}, headers=h)
    assert upcoming.json()["data"]["total"] == 1
