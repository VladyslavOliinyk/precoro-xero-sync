"""Domain errors and the single JSON error format of the API.

Every error response looks like:
    {"error": {"code": "...", "message": "...", "details": [...]}}
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import CONNECT_PATH

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base for errors the API reports to the client on purpose.

    Subclasses set `status_code` and `code`; the message is meant for the user,
    so it must never contain tokens, secrets or raw request headers.
    """

    status_code: int = 500
    code: str = "internal_error"

    def __init__(self, message: str, *, details: list[Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []


class DatabaseUnavailableError(AppError):
    status_code = 503
    code = "database_unavailable"


class InvalidOAuthStateError(AppError):
    status_code = 400
    code = "invalid_oauth_state"


class OAuthFailedError(AppError):
    status_code = 400
    code = "oauth_failed"


class RefreshTokenRejectedError(OAuthFailedError):
    """Xero no longer accepts the refresh token: only the user can restore access."""


class NotConnectedError(AppError):
    status_code = 409
    code = "not_connected"

    def __init__(self) -> None:
        super().__init__(
            f"The app is not connected to Xero, connect at {CONNECT_PATH}",
            details=[{"connect_url": CONNECT_PATH}],
        )


class XeroUnavailableError(AppError):
    status_code = 502
    code = "xero_unavailable"


class XeroRateLimitedError(AppError):
    status_code = 503
    code = "xero_rate_limited"

    def __init__(self, retry_after: float, limit: str | None) -> None:
        super().__init__(
            f"Xero's {limit or 'request'} limit is used up, try again in {retry_after:.0f} s",
            details=[{"limit": limit, "retry_after_seconds": round(retry_after)}],
        )


class XeroRejectedError(AppError):
    """Xero refused the data; `details` are Xero's own messages."""

    status_code = 422
    code = "xero_rejected"

    def __init__(self, messages: list[str], response_body: dict[str, Any]) -> None:
        super().__init__("Xero refused the request", details=messages)
        self.messages = messages
        self.response_body = response_body


class MissingMappingsError(AppError):
    """The invoice refers to something not imported from Xero; nothing was sent."""

    status_code = 422
    code = "missing_mappings"

    def __init__(self, problems: list[str]) -> None:
        super().__init__("Nothing was sent to Xero: some data is not imported", details=problems)


class BillConflictError(AppError):
    """It is unsafe to decide which bill in Xero belongs to the invoice."""

    status_code = 409
    code = "bill_conflict"


class SendInProgressError(AppError):
    status_code = 409
    code = "send_in_progress"


def error_response(
    status_code: int, code: str, message: str, details: list[Any] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or []}},
    )


_HTTP_ERROR_CODES = {
    404: "not_found",
    405: "method_not_allowed",
}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_ERROR_CODES.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only location and message: the raw "input" could echo back whatever the client sent.
        details = [
            {"location": list(error["loc"]), "message": error["msg"]} for error in exc.errors()
        ]
        return error_response(422, "validation_error", "Request validation failed", details)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        # The traceback goes to the log; the client gets a generic message without internals.
        logger.exception("Unhandled error", exc_info=exc)
        return error_response(500, "internal_error", "Internal server error")
