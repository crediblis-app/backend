from collections.abc import Awaitable, Callable

from httpx import AsyncClient

from app.modules.users.models import User, UserRole
from tests.conftest import DEFAULT_PASSWORD, user_payload

Login = Callable[..., Awaitable[dict[str, str]]]
MakeUser = Callable[..., Awaitable[User]]


async def test_register_creates_patient_and_returns_tokens(client: AsyncClient) -> None:
    response = await client.post("/auth/register", json=user_payload(email="Ada@Example.com"))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "success"
    user = body["data"]["user"]
    assert user["role"] == "patient"
    assert user["email"] == "ada@example.com"
    assert "password" not in user and "password_hash" not in user
    assert body["data"]["tokens"]["access_token"]


async def test_register_rejects_duplicate_email(client: AsyncClient) -> None:
    await client.post("/auth/register", json=user_payload())
    response = await client.post("/auth/register", json=user_payload(phone_number="08099999999"))

    assert response.status_code == 409
    assert response.json()["status"] == "error"
    assert response.json()["data"][0]["field"] == "email"


async def test_register_rejects_duplicate_phone(client: AsyncClient) -> None:
    await client.post("/auth/register", json=user_payload())
    response = await client.post("/auth/register", json=user_payload(email="other@example.com"))

    assert response.status_code == 409
    assert response.json()["data"][0]["field"] == "phone_number"


async def test_login_success_and_me(client: AsyncClient, make_user: MakeUser, login: Login) -> None:
    await make_user(UserRole.PATIENT)
    headers = await login("ada@example.com")

    response = await client.get("/users/me", headers=headers)
    assert response.status_code == 200
    assert response.json()["data"]["email"] == "ada@example.com"


async def test_login_wrong_password_and_unknown_email_look_identical(
    client: AsyncClient, make_user: MakeUser
) -> None:
    await make_user(UserRole.PATIENT)
    wrong_pw = await client.post(
        "/auth/login", json={"email": "ada@example.com", "password": "nope-nope"}
    )
    unknown = await client.post(
        "/auth/login", json={"email": "ghost@example.com", "password": DEFAULT_PASSWORD}
    )

    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()


async def test_me_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/users/me")
    assert response.status_code == 401
    assert response.json()["status"] == "error"


async def test_refresh_issues_new_tokens(client: AsyncClient) -> None:
    registered = await client.post("/auth/register", json=user_payload())
    tokens = registered.json()["data"]["tokens"]

    response = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    assert response.json()["data"]["access_token"]


async def test_access_token_cannot_be_used_as_refresh_token(client: AsyncClient) -> None:
    registered = await client.post("/auth/register", json=user_payload())
    access = registered.json()["data"]["tokens"]["access_token"]

    response = await client.post("/auth/refresh", json={"refresh_token": access})
    assert response.status_code == 401


async def test_logout_revokes_existing_tokens(client: AsyncClient) -> None:
    registered = await client.post("/auth/register", json=user_payload())
    tokens = registered.json()["data"]["tokens"]
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    assert (await client.post("/auth/logout", headers=headers)).status_code == 200
    assert (await client.get("/users/me", headers=headers)).status_code == 401
    refresh = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401


async def test_director_can_create_admin(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    await make_user(UserRole.DIRECTOR, email="director@example.com", phone_number="08000000001")
    headers = await login("director@example.com")

    response = await client.post("/users/admins", json=user_payload(), headers=headers)
    assert response.status_code == 201
    assert response.json()["data"]["role"] == "admin"

    listed = await client.get("/users/admins", headers=headers)
    assert [a["email"] for a in listed.json()["data"]] == ["ada@example.com"]


async def test_non_director_cannot_create_admin(
    client: AsyncClient, make_user: MakeUser, login: Login
) -> None:
    await make_user(UserRole.ADMIN, email="admin@example.com", phone_number="08000000002")
    headers = await login("admin@example.com")

    response = await client.post("/users/admins", json=user_payload(), headers=headers)
    assert response.status_code == 403
    assert response.json()["status"] == "error"
