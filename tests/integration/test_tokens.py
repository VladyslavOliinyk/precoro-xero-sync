"""Life of the tokens after connecting: silent refresh, dead refresh token, disconnect."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
import respx
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import NotConnectedError, OAuthFailedError, XeroUnavailableError
from app.integrations.xero.oauth import CONNECTIONS_URL, TOKEN_URL, XeroOAuthClient
from app.integrations.xero.token_store import TokenStore
from app.main import create_app
from app.models import ConnectionStatus, XeroConnection
from app.security import TokenCipher
from tests.helpers import FakeClock, basic_auth


def _token_pair(number: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": f"access-{number}",
            "refresh_token": f"refresh-{number}",
            "expires_in": 1800,
        },
    )


def _assert_tokens_erased(session: Session) -> None:
    session.expire_all()
    stored = session.get_one(XeroConnection, 1)
    assert stored.access_token_enc is None
    assert stored.refresh_token_enc is None
    assert stored.access_expires_at is None


def test_expired_access_token_is_refreshed_with_the_latest_refresh_token(
    tokens: TokenStore, connected: XeroConnection, clock: FakeClock, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(TOKEN_URL).mock(side_effect=[_token_pair(2), _token_pair(3)])

    assert tokens.get().token == "access-1"
    clock.advance(timedelta(minutes=29, seconds=30))  # too close to expiring to be used
    assert tokens.get().token == "access-2"
    assert tokens.get().token == "access-2"  # stored, not refreshed again
    clock.advance(timedelta(minutes=31))
    assert tokens.get().token == "access-3"

    sent = [parse_qs(call.request.content.decode()) for call in route.calls]
    assert sent == [
        {"grant_type": ["refresh_token"], "refresh_token": ["refresh-1"]},
        {"grant_type": ["refresh_token"], "refresh_token": ["refresh-2"]},
    ]
    assert route.calls.last.request.headers["Authorization"] == basic_auth("id", "secret")


def test_rejected_token_that_was_already_replaced_is_not_refreshed_again(
    tokens: TokenStore, connected: XeroConnection, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(TOKEN_URL).mock(return_value=_token_pair(2))

    assert tokens.refresh("access-1").token == "access-2"
    assert tokens.refresh("access-1").token == "access-2"

    assert route.call_count == 1


def test_late_refusal_of_an_old_token_keeps_the_new_connection(
    client: TestClient, tokens: TokenStore, connected: XeroConnection
) -> None:
    tokens.disconnect("token-before-reconnecting")

    assert client.get("/connection").json()["status"] == "connected"
    assert tokens.get().token == "access-1"


def test_dead_refresh_token_disconnects_and_asks_to_connect_again(
    client: TestClient,
    session: Session,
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
    _assert_tokens_erased(session)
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


@pytest.mark.parametrize("answer", [204, 404])  # 404: already removed in Xero
def test_disconnect_removes_the_connection_in_xero(
    client: TestClient,
    session: Session,
    tokens: TokenStore,
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
    answer: int,
) -> None:
    route = respx_mock.delete(f"{CONNECTIONS_URL}/{connected.connection_id}").respond(answer)

    body = client.delete("/connection").json()

    assert body["status"] == "disconnected"
    assert body["warning"] is None
    assert route.calls.last.request.headers["Authorization"] == "Bearer access-1"
    _assert_tokens_erased(session)
    with pytest.raises(NotConnectedError):
        tokens.get()


def test_disconnect_works_with_a_warning_when_xero_is_down(
    client: TestClient,
    session: Session,
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.delete(f"{CONNECTIONS_URL}/{connected.connection_id}").respond(503)

    body = client.delete("/connection").json()

    assert body["status"] == "disconnected"
    assert "Connected apps" in body["warning"]
    _assert_tokens_erased(session)


def test_parallel_requests_with_an_expired_token_refresh_it_once(
    engine: Engine, settings: Settings, respx_mock: respx.MockRouter
) -> None:
    # Real commits on separate connections: the shared test transaction can't show a race.
    app = create_app(settings)
    cipher = app.state.token_cipher

    def slow_refresh(_: httpx.Request) -> httpx.Response:
        time.sleep(0.3)  # long enough for the other requests to arrive
        return _token_pair(2)

    route = respx_mock.post(TOKEN_URL).mock(side_effect=slow_refresh)
    oauth = XeroOAuthClient(app.state.http, "id", "secret", settings.xero_redirect_uri)
    clock = FakeClock()
    store = TokenStore(app.state.session_factory, oauth, cipher, clock)
    try:
        with app.state.session_factory() as session:
            session.add(
                XeroConnection(
                    tenant_id=uuid4(),
                    tenant_name="Demo",
                    connection_id=uuid4(),
                    access_token_enc=cipher.encrypt("access-1"),
                    refresh_token_enc=cipher.encrypt("refresh-1"),
                    access_expires_at=clock.now(),
                    status=ConnectionStatus.CONNECTED,
                )
            )
            session.commit()
        with ThreadPoolExecutor(4) as pool:
            tokens = {access.token for access in pool.map(lambda _: store.get(), range(4))}
    finally:
        with engine.begin() as cleanup:
            cleanup.execute(delete(XeroConnection))

    assert tokens == {"access-2"}
    assert route.call_count == 1


def test_changed_encryption_key_is_explained_and_does_not_block_disconnecting(
    app: FastAPI, client: TestClient, connected: XeroConnection
) -> None:
    app.state.token_cipher = TokenCipher(Fernet.generate_key().decode())

    refused = client.get("/xero/contacts")
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "tokens_unreadable"

    body = client.delete("/connection").json()
    assert body["status"] == "disconnected"
    assert "Connected apps" in body["warning"]
