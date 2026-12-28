"""Life of the tokens after connecting: silent refresh, dead refresh token, disconnect."""

from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import NotConnectedError, OAuthFailedError, XeroUnavailableError
from app.integrations.xero.oauth import CONNECTIONS_URL, TOKEN_URL, XeroOAuthClient
from app.models import XeroConnection
from app.services.token_store import TokenStore
from tests.helpers import FakeClock


@pytest.fixture
def tokens(app: FastAPI, client: TestClient, settings: Settings, clock: FakeClock) -> TokenStore:
    oauth = XeroOAuthClient(app.state.http, "id", "secret", settings.xero_redirect_uri)
    return TokenStore(app.state.session_factory, oauth, app.state.token_cipher, clock)


def _token_pair(number: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": f"access-{number}",
            "refresh_token": f"refresh-{number}",
            "expires_in": 1800,
        },
    )


def test_expired_access_token_is_refreshed_with_the_latest_refresh_token(
    tokens: TokenStore, connected: XeroConnection, clock: FakeClock, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(TOKEN_URL).mock(side_effect=[_token_pair(2), _token_pair(3)])

    assert tokens.get().token == "access-1"
    clock.advance(timedelta(minutes=31))
    assert tokens.get().token == "access-2"
    assert tokens.get().token == "access-2"  # stored, not refreshed again
    clock.advance(timedelta(minutes=31))
    assert tokens.get().token == "access-3"

    sent = [parse_qs(call.request.content.decode())["refresh_token"] for call in route.calls]
    assert sent == [["refresh-1"], ["refresh-2"]]


def test_two_requests_with_the_same_rejected_token_refresh_it_once(
    tokens: TokenStore, connected: XeroConnection, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(TOKEN_URL).mock(return_value=_token_pair(2))

    assert tokens.refresh("access-1").token == "access-2"
    assert tokens.refresh("access-1").token == "access-2"

    assert route.call_count == 1


def test_dead_refresh_token_disconnects_and_asks_to_connect_again(
    client: TestClient,
    tokens: TokenStore,
    connected: XeroConnection,
    clock: FakeClock,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.post(TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    clock.advance(timedelta(minutes=31))

    with pytest.raises(NotConnectedError):
        tokens.get()

    status = client.get("/connection").json()
    assert status["status"] == "disconnected"
    assert status["connect_url"] == "/auth/connect"
    with pytest.raises(NotConnectedError):  # remembered: Xero isn't asked again
        tokens.get()


@pytest.mark.parametrize("answer", [(500, "server_error"), (401, "invalid_client")])
def test_other_refresh_failures_keep_the_connection(
    client: TestClient,
    tokens: TokenStore,
    connected: XeroConnection,
    clock: FakeClock,
    respx_mock: respx.MockRouter,
    answer: tuple[int, str],
) -> None:
    respx_mock.post(TOKEN_URL).mock(
        side_effect=[httpx.Response(answer[0], json={"error": answer[1]}), _token_pair(2)]
    )
    clock.advance(timedelta(minutes=31))

    with pytest.raises((XeroUnavailableError, OAuthFailedError)):
        tokens.get()

    assert client.get("/connection").json()["status"] == "connected"
    assert tokens.get().token == "access-2"


def test_disconnect_removes_the_connection_in_xero(
    client: TestClient,
    tokens: TokenStore,
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.delete(f"{CONNECTIONS_URL}/{connected.connection_id}").respond(204)

    body = client.delete("/connection").json()

    assert body["status"] == "disconnected"
    assert body["warning"] is None
    assert route.calls.last.request.headers["Authorization"] == "Bearer access-1"
    with pytest.raises(NotConnectedError):
        tokens.get()


def test_disconnect_works_with_a_warning_when_xero_is_down(
    client: TestClient, connected: XeroConnection, respx_mock: respx.MockRouter
) -> None:
    respx_mock.delete(f"{CONNECTIONS_URL}/{connected.connection_id}").respond(503)

    body = client.delete("/connection").json()

    assert body["status"] == "disconnected"
    assert "Connected apps" in body["warning"]
