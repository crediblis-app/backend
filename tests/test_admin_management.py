from collections.abc import Awaitable, Callable

from httpx import AsyncClient

from app.modules.users.models import User, UserRole
from tests.conftest import DEFAULT_PASSWORD

Login = Callable[..., Awaitable[dict[str, str]]]
MakeUser = Callable[..., Awaitable[User]]


async def _director(make_user: MakeUser, login: Login) -> dict[str, str]:
    await make_user(UserRole.DIRECTOR, email="director@example.com", phone_number="08000000001")
    return await login("director@example.com")


async def test_deactivating_an_admin_revokes_access_immediately(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    director_h = await _director(make_user, login)
    admin = await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")
    admin_h = await login("admin@example.com")

    response = await client.patch(
        f"/users/admins/{admin.id}/status", json={"is_active": False}, headers=director_h
    )
    assert response.status_code == 200
    assert response.json()["data"]["is_active"] is False

    assert (await client.get("/users/me", headers=admin_h)).status_code == 401
    relogin = await client.post(
        "/auth/login", json={"email": "admin@example.com", "password": DEFAULT_PASSWORD}
    )
    assert relogin.status_code == 401


async def test_reactivated_admin_can_log_in_again(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    director_h = await _director(make_user, login)
    admin = await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")
    url = f"/users/admins/{admin.id}/status"

    await client.patch(url, json={"is_active": False}, headers=director_h)
    await client.patch(url, json={"is_active": True}, headers=director_h)

    relogin = await client.post(
        "/auth/login", json={"email": "admin@example.com", "password": DEFAULT_PASSWORD}
    )
    assert relogin.status_code == 200


async def test_status_endpoint_only_targets_admins(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    director_h = await _director(make_user, login)
    patient = await make_user(UserRole.PATIENT)

    response = await client.patch(
        f"/users/admins/{patient.id}/status", json={"is_active": False}, headers=director_h
    )
    assert response.status_code == 404


async def test_get_admin_detail(client: AsyncClient, make_user: MakeUser, login: Login) -> None:
    director_h = await _director(make_user, login)
    admin = await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")

    response = await client.get(f"/users/admins/{admin.id}", headers=director_h)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["email"] == "admin@example.com"
    assert data["can_view_clinical_records"] is False
