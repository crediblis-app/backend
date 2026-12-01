"""Every response, success or error, must use the {status, message, data} envelope."""

from fastapi.responses import JSONResponse
from httpx import AsyncClient

from app.main import app

ENVELOPE_KEYS = {"status", "message", "data"}


async def test_success_envelope(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "success", "message": "Service is healthy", "data": None}


async def test_unknown_route_uses_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert set(body) == ENVELOPE_KEYS
    assert body["status"] == "error"


async def test_validation_errors_list_fields(client: AsyncClient) -> None:
    response = await client.post("/auth/register", json={"email": "not-an-email"})
    assert response.status_code == 422
    body = response.json()
    assert body["status"] == "error"
    assert body["message"] == "Validation failed"
    fields = {err["field"] for err in body["data"]}
    assert {"email", "phone_number", "first_name", "last_name", "password"} <= fields


async def test_unhandled_exception_uses_error_envelope(client: AsyncClient) -> None:
    async def boom() -> JSONResponse:
        raise RuntimeError("secret internal detail")

    app.add_api_route("/api/v1/__boom", boom)
    try:
        response = await client.get("/__boom")
    finally:
        app.router.routes.pop()

    assert response.status_code == 500
    body = response.json()
    assert body == {"status": "error", "message": "An unexpected error occurred", "data": None}
