"""Application exceptions and the handlers that render them in the standard envelope."""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.responses import FieldError, error_response

logger = logging.getLogger(__name__)


class AppException(Exception):  # noqa: N818 - project-wide base name
    """Base for all expected, client-facing errors raised from the service layer."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    default_message: str = "Bad request"

    def __init__(
        self,
        message: str | None = None,
        data: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.data = data
        self.headers = headers
        super().__init__(self.message)


class BadRequestError(AppException):
    pass


class UnauthorizedError(AppException):
    status_code = status.HTTP_401_UNAUTHORIZED
    default_message = "Authentication required"

    def __init__(self, message: str | None = None, data: Any = None) -> None:
        super().__init__(message, data, headers={"WWW-Authenticate": "Bearer"})


class ForbiddenError(AppException):
    status_code = status.HTTP_403_FORBIDDEN
    default_message = "You do not have permission to perform this action"


class NotFoundError(AppException):
    status_code = status.HTTP_404_NOT_FOUND
    default_message = "Resource not found"


class ConflictError(AppException):
    status_code = status.HTTP_409_CONFLICT
    default_message = "Resource already exists"


class TooManyRequestsError(AppException):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_message = "Too many requests. Please try again later."

    def __init__(self, message: str | None = None, *, retry_after: int | None = None) -> None:
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        data = {"retry_after_seconds": retry_after} if retry_after else None
        super().__init__(message, data, headers=headers)


class ContentTooLargeError(AppException):
    status_code = status.HTTP_413_CONTENT_TOO_LARGE
    default_message = "The uploaded file is too large"


class UnsupportedMediaTypeError(AppException):
    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    default_message = "Unsupported file type"


class BadGatewayError(AppException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_message = "An upstream service failed"


class ServiceUnavailableError(AppException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_message = "This service is temporarily unavailable"


def _field_name(loc: tuple[int | str, ...]) -> str:
    parts = loc[1:] if len(loc) > 1 else loc
    return ".".join(str(p) for p in parts)


async def _app_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppException)  # noqa: S101
    return error_response(exc.message, exc.status_code, exc.data, exc.headers)


async def _http_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return error_response(message, exc.status_code, headers=getattr(exc, "headers", None))


async def _validation_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    errors = [
        FieldError(field=_field_name(tuple(err["loc"])), message=err["msg"]) for err in exc.errors()
    ]
    return error_response("Validation failed", status.HTTP_422_UNPROCESSABLE_CONTENT, data=errors)


async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return error_response("An unexpected error occurred", status.HTTP_500_INTERNAL_SERVER_ERROR)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppException, _app_exception_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
