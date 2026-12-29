"""Connecting to Xero: the OAuth flow from the link to the stored connection."""

import base64
import json
import logging
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.auth import STATE_COOKIE
from app.config import Settings
from app.integrations.xero.client import API_URL
from app.integrations.xero.oauth import CONNECTIONS_URL, SCOPES, TOKEN_URL
from app.models import XeroConnection
from tests.helpers import FakeClock, basic_auth

DISCONNECTED = {
    "status": "disconnected",
    "organisation": None,
    "connect_url": "/auth/connect",
    "warning": None,
}


def _access_token(auth_event_id: str) -> str:
    claims = json.dumps({"authentication_event_id": auth_event_id}).encode()
    return f"header.{base64.urlsafe_b64encode(claims).decode().rstrip('=')}.signature"


def _tenant(name: str, auth_event_id: str) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "authEventId": auth_event_id,
        "tenantId": str(uuid4()),
        "tenantType": "ORGANISATION",
        "tenantName": name,
    }


def _start(client: TestClient) -> str:
    """Open the connect link and return the state Xero would send back."""
    response = client.get("/auth/connect")
    assert response.status_code == 302
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


def test_first_connect_shows_organisation_and_encrypts_tokens(
    client: TestClient, session: Session, settings: Settings, respx_mock: respx.MockRouter
) -> None:
    access_token = _access_token("current-event")
    token_route = respx_mock.post(TOKEN_URL).respond(
        json={"access_token": access_token, "refresh_token": "refresh-1", "expires_in": 1800}
    )
    respx_mock.get(CONNECTIONS_URL).respond(
        json=[
            _tenant("Old Org", "old-event"),  # connected in an earlier authorisation
            _tenant("Demo Company (US)", "current-event"),
        ]
    )
    assert client.get("/connection").json() == DISCONNECTED

    started = client.get("/auth/connect")
    assert "HttpOnly" in started.headers["set-cookie"]
    query = parse_qs(urlparse(started.headers["location"]).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [settings.xero_client_id]
    assert query["redirect_uri"] == [settings.xero_redirect_uri]
    assert query["scope"] == [SCOPES]
    response = client.get(
        "/auth/callback", params={"code": "auth-code", "state": query["state"][0]}
    )

    assert response.status_code == 200
    status = client.get("/connection").json()
    assert status["status"] == "connected"
    assert status["organisation"]["name"] == "Demo Company (US)"

    request = token_route.calls.last.request
    secret = settings.xero_client_secret.get_secret_value()
    assert request.headers["Authorization"] == basic_auth(settings.xero_client_id, secret)
    sent = parse_qs(request.content.decode())
    assert sent["grant_type"] == ["authorization_code"]
    assert sent["code"] == ["auth-code"]
    assert sent["redirect_uri"] == [settings.xero_redirect_uri]

    stored = session.get_one(XeroConnection, 1)
    assert stored.access_token_enc and access_token not in stored.access_token_enc
    assert stored.refresh_token_enc and "refresh-1" not in stored.refresh_token_enc
    assert access_token not in response.text and "refresh-1" not in response.text


def _assert_refused(client: TestClient, state: str) -> None:
    # No Xero route is mocked in these tests, so any call to Xero would fail them.
    response = client.get("/auth/callback", params={"code": "auth-code", "state": state})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_oauth_state"
    assert client.get("/connection").json() == DISCONNECTED


def test_callback_with_unknown_state_is_refused(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    _start(client)  # another state exists, but it isn't the one that comes back
    client.cookies.clear()
    client.cookies.set(STATE_COOKIE, "forged-state")

    _assert_refused(client, "forged-state")


def test_callback_with_the_state_of_another_flow_is_refused(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    # Both states are real, but the browser's cookie holds the second one.
    state_of_another_flow = _start(client)
    _start(client)

    _assert_refused(client, state_of_another_flow)


def test_callback_in_another_browser_is_refused(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    state = _start(client)
    client.cookies.clear()  # the victim's browser never started the flow

    _assert_refused(client, state)


def test_callback_with_expired_state_is_refused(
    client: TestClient, clock: FakeClock, respx_mock: respx.MockRouter
) -> None:
    state = _start(client)
    clock.advance(timedelta(minutes=11))

    _assert_refused(client, state)


def test_rejected_code_stores_nothing_and_state_cannot_be_reused(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    token_route = respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    state = _start(client)

    response = client.get("/auth/callback", params={"code": "bad-code", "state": state})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "oauth_failed"
    _assert_refused(client, state)
    assert token_route.call_count == 1


def test_unclear_organisation_is_refused_unless_it_is_the_only_one(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    # The user continued on Xero's page without adding an organisation: none is "current".
    respx_mock.post(TOKEN_URL).respond(
        json={
            "access_token": _access_token("current-event"),
            "refresh_token": "refresh-1",
            "expires_in": 1800,
        }
    )
    demo = _tenant("Demo Company (US)", "old-event")
    tenants = respx_mock.get(CONNECTIONS_URL)

    tenants.respond(json=[_tenant("Other Org", "older-event"), demo])
    refused = client.get("/auth/callback", params={"code": "c1", "state": _start(client)})
    assert refused.status_code == 400
    assert refused.json()["error"]["details"] == ["Other Org", "Demo Company (US)"]
    assert client.get("/connection").json() == DISCONNECTED

    tenants.respond(json=[demo])
    accepted = client.get("/auth/callback", params={"code": "c2", "state": _start(client)})
    assert accepted.json()["organisation"]["name"] == "Demo Company (US)"


def test_tokens_and_secrets_never_reach_the_logs(
    client: TestClient,
    settings: Settings,
    clock: FakeClock,
    respx_mock: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="app")  # the app sets its own level
    pairs = [(_access_token("event"), "refresh-1"), ("access-2", "refresh-2")]
    respx_mock.post(TOKEN_URL).mock(
        side_effect=[
            httpx.Response(
                200, json={"access_token": access, "refresh_token": refresh, "expires_in": 1800}
            )
            for access, refresh in pairs
        ]
    )
    respx_mock.get(CONNECTIONS_URL).respond(json=[_tenant("Demo Company (US)", "event")])
    respx_mock.get(f"{API_URL}/Accounts").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"Accounts": []}),
        ]
    )

    client.get("/auth/callback", params={"code": "c", "state": _start(client)})
    clock.advance(timedelta(minutes=31))
    assert client.post("/custom-fields/12/options/import").status_code == 200

    assert "Xero GET Accounts: HTTP 429, retry 1" in caplog.text  # the log was captured
    secret = settings.xero_client_secret.get_secret_value()
    basic = basic_auth(settings.xero_client_id, secret).removeprefix("Basic ")
    for value in [secret, basic, *(token for pair in pairs for token in pair)]:
        assert value not in caplog.text
