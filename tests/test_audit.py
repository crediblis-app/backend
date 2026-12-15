from collections.abc import Awaitable, Callable

from httpx import AsyncClient

from app.modules.users.models import User, UserRole
from tests.conftest import user_payload

Login = Callable[..., Awaitable[dict[str, str]]]
MakeUser = Callable[..., Awaitable[User]]
MakeState = Callable[[str], Awaitable[int]]


async def test_sensitive_actions_are_audited(
    client: AsyncClient, make_user: MakeUser, login: Login, make_state: MakeState
) -> None:
    director = await make_user(
        UserRole.DIRECTOR, email="director@example.com", phone_number="08000000001"
    )
    director_h = await login("director@example.com")
    lagos = await make_state("Lagos")

    created = await client.post("/users/admins", json=user_payload(), headers=director_h)
    admin_id = created.json()["data"]["id"]
    admin_h = await login("ada@example.com")

    request = await client.post("/access/state-requests", json={"state_id": lagos}, headers=admin_h)
    request_id = request.json()["data"]["id"]
    await client.post(f"/access/state-requests/{request_id}/approve", headers=director_h)
    await client.put(
        f"/access/admins/{admin_id}/clinical-access", json={"enabled": True}, headers=director_h
    )

    logs = (await client.get("/audit-logs", headers=director_h)).json()["data"]
    actions = [log["action"] for log in logs["items"]]
    assert set(actions) == {
        "user.created",
        "state_access.requested",
        "state_access.approved",
        "clinical_access.granted",
    }

    approved = next(log for log in logs["items"] if log["action"] == "state_access.approved")
    assert approved["actor_id"] == str(director.id)
    assert approved["entity_id"] == request_id
    assert approved["details"] == {"admin_id": admin_id, "state_id": lagos}


async def test_audit_logs_filter_by_action(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    await make_user(UserRole.DIRECTOR, email="director@example.com", phone_number="08000000001")
    director_h = await login("director@example.com")
    await client.post("/users/admins", json=user_payload(), headers=director_h)

    response = await client.get(
        "/audit-logs", params={"action": "user.created"}, headers=director_h
    )
    assert response.json()["data"]["total"] == 1

    empty = await client.get(
        "/audit-logs", params={"action": "state_access.revoked"}, headers=director_h
    )
    assert empty.json()["data"]["total"] == 0


async def test_only_director_can_read_audit_logs(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")
    admin_h = await login("admin@example.com")
    assert (await client.get("/audit-logs", headers=admin_h)).status_code == 403
