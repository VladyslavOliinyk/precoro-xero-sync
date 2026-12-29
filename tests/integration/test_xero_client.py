"""How the Xero client copes with limits, failures and refusals."""

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import (
    NotConnectedError,
    XeroRateLimitedError,
    XeroRejectedError,
    XeroUnavailableError,
)
from app.integrations.xero.client import API_URL, XeroClient
from app.integrations.xero.oauth import TOKEN_URL
from app.integrations.xero.token_store import TokenStore
from app.models import XeroConnection

pytestmark = pytest.mark.usefixtures("connected")

OK = httpx.Response(200, json={"Status": "OK"})
NEW_TOKENS = {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 1800}


@pytest.fixture
def sleeps() -> list[float]:
    """Pauses the client asked for, instead of real sleeping."""
    return []


@pytest.fixture
def xero(app: FastAPI, tokens: TokenStore, sleeps: list[float]) -> XeroClient:
    return XeroClient(app.state.http, tokens, max_retries=3, max_retry_wait=60, sleep=sleeps.append)


def _post(xero: XeroClient) -> object:
    return xero.post("Invoices", {"Type": "ACCPAY"}, idempotency_key="attempt-1")


def test_429_waits_as_long_as_xero_asks_and_finishes(
    xero: XeroClient,
    sleeps: list[float],
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.get(f"{API_URL}/Contacts").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "24"}), OK]
    )

    assert xero.get("Contacts") == {"Status": "OK"}

    assert sleeps == [24]
    headers = route.calls.last.request.headers
    assert headers["xero-tenant-id"] == str(connected.tenant_id)
    assert headers["Accept"] == "application/json"  # else Xero answers in XML


def test_429_on_a_post_waits_and_repeats_the_same_idempotency_key(
    xero: XeroClient, sleeps: list[float], respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(f"{API_URL}/Invoices").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "5"}), OK]
    )

    assert _post(xero) == {"Status": "OK"}

    assert sleeps == [5]
    keys = [call.request.headers["Idempotency-Key"] for call in route.calls]
    assert keys == ["attempt-1", "attempt-1"]


def test_429_with_a_long_wait_fails_at_once(
    xero: XeroClient, sleeps: list[float], respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(f"{API_URL}/Contacts").respond(
        429, headers={"Retry-After": "7200", "X-Rate-Limit-Problem": "day"}
    )

    with pytest.raises(XeroRateLimitedError, match="day limit is used up, try again in 7200 s"):
        xero.get("Contacts")

    assert sleeps == []


def test_get_is_retried_on_5xx(
    xero: XeroClient, sleeps: list[float], respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(f"{API_URL}/Contacts").mock(
        side_effect=[httpx.Response(500), httpx.Response(503), OK]
    )

    assert xero.get("Contacts") == {"Status": "OK"}

    assert len(sleeps) == 2
    assert 0 < sleeps[0] <= sleeps[1]


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.Response(500), XeroUnavailableError),
        (httpx.Response(429, headers={"Retry-After": "1"}), XeroRateLimitedError),
        (httpx.ReadTimeout, XeroUnavailableError),
    ],
    ids=["500", "429", "timeout"],
)
def test_retries_are_limited(
    xero: XeroClient,
    respx_mock: respx.MockRouter,
    failure: httpx.Response | type[Exception],
    error: type[Exception],
) -> None:
    # A fifth request would succeed, so without a limit the test fails instead of hanging.
    route = respx_mock.get(f"{API_URL}/Contacts").mock(side_effect=[*[failure] * 4, OK])

    with pytest.raises(error):
        xero.get("Contacts")

    assert route.call_count == 4  # the request and 3 retries


def test_post_after_a_timeout_repeats_the_same_idempotency_key(
    xero: XeroClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(f"{API_URL}/Invoices").mock(side_effect=[httpx.ReadTimeout, OK])

    _post(xero)

    keys = [call.request.headers["Idempotency-Key"] for call in route.calls]
    assert keys == ["attempt-1", "attempt-1"]


def test_post_is_not_retried_on_500(xero: XeroClient, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(f"{API_URL}/Invoices").respond(500)

    with pytest.raises(XeroUnavailableError):
        _post(xero)

    assert route.call_count == 1


def test_401_refreshes_the_token_and_repeats_the_request(
    xero: XeroClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TOKEN_URL).respond(json=NEW_TOKENS)
    route = respx_mock.get(f"{API_URL}/Contacts").mock(side_effect=[httpx.Response(401), OK])

    assert xero.get("Contacts") == {"Status": "OK"}

    assert route.calls.last.request.headers["Authorization"] == "Bearer access-2"


def test_repeated_401_does_not_loop(xero: XeroClient, respx_mock: respx.MockRouter) -> None:
    refresh = respx_mock.post(TOKEN_URL).respond(json=NEW_TOKENS)
    respx_mock.get(f"{API_URL}/Contacts").respond(401)

    with pytest.raises(XeroRejectedError):
        xero.get("Contacts")

    assert refresh.call_count == 1


def test_app_removed_in_xero_shows_as_disconnected(
    xero: XeroClient, client: TestClient, respx_mock: respx.MockRouter
) -> None:
    # Xero's real answer for an organisation that was disconnected in its settings.
    respx_mock.get(f"{API_URL}/Contacts").respond(
        403, json={"Title": "Forbidden", "Status": 403, "Detail": "AuthenticationUnsuccessful"}
    )

    with pytest.raises(NotConnectedError):
        xero.get("Contacts")

    assert client.get("/connection").json()["status"] == "disconnected"


def test_400_reports_xeros_own_messages(xero: XeroClient, respx_mock: respx.MockRouter) -> None:
    body = {
        "ErrorNumber": 10,
        "Type": "ValidationException",
        "Message": "A validation exception occurred",
        "Elements": [
            {
                "ValidationErrors": [{"Message": "Invoice not of valid status for modification"}],
                "LineItems": [{"ValidationErrors": [{"Message": "Account code is not valid"}]}],
            }
        ],
    }
    respx_mock.post(f"{API_URL}/Invoices").respond(400, json=body)

    with pytest.raises(XeroRejectedError) as error:
        _post(xero)

    assert error.value.messages == [
        "Invoice not of valid status for modification",
        "Account code is not valid",
    ]
    assert error.value.response_body == body
