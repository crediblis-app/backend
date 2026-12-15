from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ForbiddenError
from app.modules.access import service as access_service
from app.modules.users.models import User, UserRole

Login = Callable[..., Awaitable[dict[str, str]]]
MakeUser = Callable[..., Awaitable[User]]
MakeState = Callable[[str], Awaitable[int]]


@pytest_asyncio.fixture
async def actors(make_user: MakeUser, login: Login) -> dict[str, Any]:
    """A director and an admin, each with an auth header."""
    director = await make_user(
        UserRole.DIRECTOR, email="director@example.com", phone_number="08000000001"
    )
    admin = await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")
    return {
        "director": director,
        "admin": admin,
        "director_h": await login("director@example.com"),
        "admin_h": await login("admin@example.com"),
    }


async def _request(client: AsyncClient, headers: dict[str, str], state_id: int) -> Any:
    response = await client.post(
        "/access/state-requests", json={"state_id": state_id, "note": "Covering Lagos"},
        headers=headers,
    )  # fmt: skip
    return response


async def test_full_request_and_approval_flow(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    lagos = await make_state("Lagos")

    created = await _request(client, actors["admin_h"], lagos)
    assert created.status_code == 201
    request = created.json()["data"]
    assert request["status"] == "pending"
    assert request["state"]["name"] == "Lagos"

    me = (await client.get("/access/me", headers=actors["admin_h"])).json()["data"]
    assert me["approved_states"] == []
    assert len(me["pending_requests"]) == 1

    approved = await client.post(
        f"/access/state-requests/{request['id']}/approve", headers=actors["director_h"]
    )
    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == "approved"
    assert approved.json()["data"]["decided_by_id"] == str(actors["director"].id)

    me = (await client.get("/access/me", headers=actors["admin_h"])).json()["data"]
    assert [s["name"] for s in me["approved_states"]] == ["Lagos"]
    assert me["pending_requests"] == []


async def test_duplicate_requests_are_rejected(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    lagos = await make_state("Lagos")
    first = (await _request(client, actors["admin_h"], lagos)).json()["data"]

    pending_again = await _request(client, actors["admin_h"], lagos)
    assert pending_again.status_code == 409
    assert "pending" in pending_again.json()["message"]

    await client.post(f"/access/state-requests/{first['id']}/approve", headers=actors["director_h"])
    approved_again = await _request(client, actors["admin_h"], lagos)
    assert approved_again.status_code == 409
    assert "already have access" in approved_again.json()["message"]


async def test_rejected_request_can_be_resubmitted(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    kano = await make_state("Kano")
    request = (await _request(client, actors["admin_h"], kano)).json()["data"]

    rejected = await client.post(
        f"/access/state-requests/{request['id']}/reject",
        json={"reason": "Kano is already covered"},
        headers=actors["director_h"],
    )
    assert rejected.json()["data"]["status"] == "rejected"
    assert rejected.json()["data"]["decision_note"] == "Kano is already covered"

    assert (await _request(client, actors["admin_h"], kano)).status_code == 201


async def test_reject_requires_a_reason(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    request = (await _request(client, actors["admin_h"], await make_state("Kano"))).json()["data"]
    response = await client.post(
        f"/access/state-requests/{request['id']}/reject", json={}, headers=actors["director_h"]
    )
    assert response.status_code == 422


async def test_only_pending_requests_can_be_decided(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    request = (await _request(client, actors["admin_h"], await make_state("Oyo"))).json()["data"]
    url = f"/access/state-requests/{request['id']}"
    await client.post(f"{url}/approve", headers=actors["director_h"])

    again = await client.post(f"{url}/approve", headers=actors["director_h"])
    assert again.status_code == 400
    reject = await client.post(f"{url}/reject", json={"reason": "x"}, headers=actors["director_h"])
    assert reject.status_code == 400


async def test_revoke_removes_access(
    client: AsyncClient,
    actors: dict[str, Any],
    make_state: MakeState,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lagos = await make_state("Lagos")
    request = (await _request(client, actors["admin_h"], lagos)).json()["data"]
    url = f"/access/state-requests/{request['id']}"
    await client.post(f"{url}/approve", headers=actors["director_h"])

    async with session_factory() as db:
        await access_service.ensure_state_access(db, actors["admin"], lagos)  # no error

    revoked = await client.post(
        f"{url}/revoke", json={"reason": "Reassigned"}, headers=actors["director_h"]
    )
    assert revoked.json()["data"]["status"] == "revoked"

    async with session_factory() as db:
        with pytest.raises(ForbiddenError):
            await access_service.ensure_state_access(db, actors["admin"], lagos)


async def test_director_can_grant_directly(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    abuja = await make_state("Federal Capital Territory")
    url = f"/access/admins/{actors['admin'].id}/states"

    granted = await client.post(url, json={"state_ids": [abuja]}, headers=actors["director_h"])
    assert granted.status_code == 201
    data = granted.json()["data"]
    assert [a["status"] for a in data["granted"]] == ["approved"]
    assert data["already_granted"] == []

    again = await client.post(url, json={"state_ids": [abuja]}, headers=actors["director_h"])
    assert again.status_code == 200
    assert again.json()["data"]["granted"] == []
    assert [s["name"] for s in again.json()["data"]["already_granted"]] == [
        "Federal Capital Territory"
    ]


async def test_director_can_grant_many_states_at_once(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    lagos, ogun, oyo, kano = [await make_state(n) for n in ("Lagos", "Ogun", "Oyo", "Kano")]
    url = f"/access/admins/{actors['admin'].id}/states"
    await client.post(url, json={"state_ids": [kano]}, headers=actors["director_h"])
    pending = (await _request(client, actors["admin_h"], lagos)).json()["data"]

    # Duplicates are ignored; Kano is already held; Lagos's pending request gets approved.
    response = await client.post(
        url,
        json={"state_ids": [oyo, lagos, ogun, kano, oyo], "note": "South-west cover"},
        headers=actors["director_h"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["message"] == "Access granted to 3 states"
    granted = body["data"]["granted"]
    assert [a["state"]["name"] for a in granted] == ["Lagos", "Ogun", "Oyo"]
    assert {a["status"] for a in granted} == {"approved"}
    assert {a["decision_note"] for a in granted} == {"South-west cover"}
    assert granted[0]["id"] == pending["id"]
    assert [s["name"] for s in body["data"]["already_granted"]] == ["Kano"]

    me = (await client.get("/access/me", headers=actors["admin_h"])).json()["data"]
    assert [s["name"] for s in me["approved_states"]] == ["Kano", "Lagos", "Ogun", "Oyo"]
    assert me["pending_requests"] == []


async def test_bulk_grant_is_all_or_nothing_on_unknown_states(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    lagos = await make_state("Lagos")
    url = f"/access/admins/{actors['admin'].id}/states"

    response = await client.post(
        url, json={"state_ids": [lagos, 9999]}, headers=actors["director_h"]
    )
    assert response.status_code == 404
    assert response.json()["message"] == "State not found: 9999"
    me = (await client.get("/access/me", headers=actors["admin_h"])).json()["data"]
    assert me["approved_states"] == []

    empty = await client.post(url, json={"state_ids": []}, headers=actors["director_h"])
    assert empty.status_code == 422


async def test_role_restrictions(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState, make_user: MakeUser,
    login: Login,
) -> None:  # fmt: skip
    lagos = await make_state("Lagos")
    request = (await _request(client, actors["admin_h"], lagos)).json()["data"]

    # Admins cannot decide requests or list everyone's requests.
    approve = await client.post(
        f"/access/state-requests/{request['id']}/approve", headers=actors["admin_h"]
    )
    assert approve.status_code == 403
    assert (
        await client.get("/access/state-requests", headers=actors["admin_h"])
    ).status_code == 403

    # Patients cannot request state access; the Director doesn't need to.
    await make_user(UserRole.PATIENT, email="pat@example.com", phone_number="08000000003")
    patient_h = await login("pat@example.com")
    assert (await _request(client, patient_h, lagos)).status_code == 403
    assert (await _request(client, actors["director_h"], lagos)).status_code == 403


async def test_list_requests_filters_and_paginates(
    client: AsyncClient, actors: dict[str, Any], make_state: MakeState
) -> None:
    ids = [await make_state(name) for name in ("Lagos", "Kano", "Oyo")]
    for state_id in ids:
        await _request(client, actors["admin_h"], state_id)

    response = await client.get(
        "/access/state-requests",
        params={"status": "pending", "page": 1, "page_size": 2},
        headers=actors["director_h"],
    )
    page = response.json()["data"]
    assert page["total"] == 3
    assert page["pages"] == 2
    assert len(page["items"]) == 2


async def test_one_admin_can_cover_many_states(
    client: AsyncClient,
    actors: dict[str, Any],
    make_state: MakeState,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin, director_h = actors["admin"], actors["director_h"]
    lagos, ogun, oyo, kano = [await make_state(n) for n in ("Lagos", "Ogun", "Oyo", "Kano")]

    for state_id in (lagos, ogun):
        request_id = (await _request(client, actors["admin_h"], state_id)).json()["data"]["id"]
        approved = await client.post(
            f"/access/state-requests/{request_id}/approve", headers=director_h
        )
        assert approved.status_code == 200
    grant_url = f"/access/admins/{admin.id}/states"
    granted = await client.post(grant_url, json={"state_ids": [oyo]}, headers=director_h)
    assert granted.status_code == 201

    me = (await client.get("/access/me", headers=actors["admin_h"])).json()["data"]
    assert [s["name"] for s in me["approved_states"]] == ["Lagos", "Ogun", "Oyo"]

    async with session_factory() as db:
        assert await access_service.accessible_state_ids(db, admin) == {lagos, ogun, oyo}
        for state_id in (lagos, ogun, oyo):
            await access_service.ensure_state_access(db, admin, state_id)
        with pytest.raises(ForbiddenError):
            await access_service.ensure_state_access(db, admin, kano)


async def test_unknown_state_returns_404(client: AsyncClient, actors: dict[str, Any]) -> None:
    response = await _request(client, actors["admin_h"], 9999)
    assert response.status_code == 404


async def test_accessible_state_ids_by_role(
    actors: dict[str, Any],
    make_user: MakeUser,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    patient = await make_user(UserRole.PATIENT, email="p@example.com", phone_number="08000000004")
    async with session_factory() as db:
        assert await access_service.accessible_state_ids(db, actors["director"]) is None
        assert await access_service.accessible_state_ids(db, actors["admin"]) == set()
        assert await access_service.accessible_state_ids(db, patient) == set()


async def test_clinical_access_toggle(client: AsyncClient, actors: dict[str, Any]) -> None:
    admin, url = actors["admin"], f"/access/admins/{actors['admin'].id}/clinical-access"
    assert access_service.has_clinical_access(actors["director"])
    assert not access_service.has_clinical_access(admin)

    granted = await client.put(url, json={"enabled": True}, headers=actors["director_h"])
    assert granted.status_code == 200
    assert granted.json()["data"]["can_view_clinical_records"] is True

    summary = await client.get(f"/access/admins/{admin.id}", headers=actors["director_h"])
    assert summary.json()["data"]["admin"]["can_view_clinical_records"] is True

    revoked = await client.put(url, json={"enabled": False}, headers=actors["director_h"])
    assert revoked.json()["data"]["can_view_clinical_records"] is False

    forbidden = await client.put(url, json={"enabled": True}, headers=actors["admin_h"])
    assert forbidden.status_code == 403
