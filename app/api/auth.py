from typing import Annotated

from fastapi import APIRouter, Cookie, Response
from fastapi.responses import RedirectResponse

from app.deps import ConnectionServiceDep, SettingsDep
from app.errors import (
    InvalidOAuthStateError,
    OAuthFailedError,
    XeroUnavailableError,
    error_responses,
)
from app.schemas.connection import ConnectionResponse
from app.services.connection_service import STATE_TTL

router = APIRouter(prefix="/auth", tags=["connection"])

STATE_COOKIE = "xero_oauth_state"


@router.get("/connect", status_code=302, response_class=RedirectResponse)
def connect(service: ConnectionServiceDep, settings: SettingsDep) -> RedirectResponse:
    state, url = service.start()
    response = RedirectResponse(url, status_code=302)
    # Ties the flow to this browser: a callback link made by someone else won't work in it.
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=int(STATE_TTL.total_seconds()),
        path="/auth",
        httponly=True,
        samesite="lax",  # must survive the top-level redirect back from Xero
        secure=settings.xero_redirect_uri.startswith("https://"),
    )
    return response


@router.get(
    "/callback",
    responses=error_responses(
        InvalidOAuthStateError, OAuthFailedError, XeroUnavailableError, validates_input=True
    ),
)
def callback(
    service: ConnectionServiceDep,
    response: Response,
    state: str | None = None,
    code: str | None = None,
    browser_state: Annotated[str | None, Cookie(alias=STATE_COOKIE)] = None,
) -> ConnectionResponse:
    service.consume_state(state, browser_state)
    if not code:  # the user pressed "Cancel" on Xero's page
        raise OAuthFailedError("Access to Xero was not granted, connect again")
    connection = service.complete(code)
    response.delete_cookie(STATE_COOKIE, path="/auth")
    return ConnectionResponse.from_model(connection)
