"""The standard API response envelope.

Every response leaving the API, success or error, has the shape::

    {"status": "success" | "error", "message": str, "data": Any}

Routes must return `success_response(...)`; errors are produced by raising an
`AppException` (see `app.core.exceptions`), never by building envelopes by hand.
"""

from typing import Any, Literal

from fastapi import status as http_status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

ResponseStatus = Literal["success", "error"]


class ApiResponse[T](BaseModel):
    """Envelope schema, used as `response_model` so OpenAPI documents the real shape."""

    status: ResponseStatus
    message: str
    data: T | None = None


class FieldError(BaseModel):
    field: str
    message: str


def _envelope(
    status: ResponseStatus,
    message: str,
    data: Any,
    status_code: int,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"status": status, "message": message, "data": jsonable_encoder(data)},
        headers=headers,
    )


def success_response(
    data: Any = None,
    message: str = "Request successful",
    status_code: int = http_status.HTTP_200_OK,
) -> JSONResponse:
    return _envelope("success", message, data, status_code)


def error_response(
    message: str,
    status_code: int,
    data: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return _envelope("error", message, data, status_code, headers)
