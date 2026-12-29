"""HTTP client for Xero's Accounting API: authorisation, retries and error handling."""

import json
import logging
import random
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx

from app.errors import (
    NotConnectedError,
    XeroRateLimitedError,
    XeroRejectedError,
    XeroUnavailableError,
)
from app.integrations.xero.token_store import TokenStore, XeroAccess

logger = logging.getLogger(__name__)

API_URL = "https://api.xero.com/api.xro/2.0"
BACKOFF_BASE_SECONDS = 0.5


class XeroClient:
    def __init__(
        self,
        http: httpx.Client,
        tokens: TokenStore,
        *,
        max_retries: int,
        max_retry_wait: float,
        sleep: Callable[[float], None],
    ) -> None:
        self._http = http
        self._tokens = tokens
        self._max_retries = max_retries
        self._max_retry_wait = max_retry_wait
        self._sleep = sleep

    def get_tenant_id(self) -> UUID:
        return self._tokens.get().tenant_id

    def get(self, path: str, params: Mapping[str, str | int] | None = None) -> dict[str, Any]:
        return self._request("GET", path, params=params)

    def post(
        self,
        path: str,
        body: Any,
        *,
        idempotency_key: str,
        params: Mapping[str, str | int] | None = None,
    ) -> dict[str, Any]:
        """The key is mandatory: without it a retry after a timeout could create a duplicate."""
        return self._request(
            "POST", path, params=params, body=body, idempotency_key=idempotency_key
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        body: Any = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Send the request until Xero answers it or repeating makes no sense."""
        retries = 0
        refreshed = False
        while True:
            access = self._tokens.get()
            try:
                response = self._http.request(
                    method,
                    f"{API_URL}/{path}",
                    params=params,
                    json=body,
                    headers=_headers(access, idempotency_key),
                )
            except httpx.TransportError as exc:
                # The request may have reached Xero. Repeating is still safe: a GET changes
                # nothing, and a POST carries the same Idempotency-Key.
                if retries >= self._max_retries:
                    raise XeroUnavailableError("Xero did not respond, try again later") from exc
                wait = _backoff(retries)
                reason = type(exc).__name__
            else:
                _log_response(method, path, response)
                if response.status_code < 400:
                    return _parse(response)
                if response.status_code == 401 and not refreshed:  # once, so it can't loop
                    refreshed = True
                    self._tokens.refresh(access.token)
                    continue
                if _is_access_withdrawn(response):
                    self._tokens.disconnect(access.token)
                    raise NotConnectedError()
                wait = self._wait_before_retry(method, response, retries)
                reason = f"HTTP {response.status_code}"

            retries += 1
            logger.warning(
                "Xero %s %s: %s, retry %d in %.1f s", method, path, reason, retries, wait
            )
            self._sleep(wait)

    def _wait_before_retry(self, method: str, response: httpx.Response, retries: int) -> float:
        """Seconds to wait before repeating a failed request; raises if it must not be repeated."""
        status = response.status_code
        if status == 429:
            return self._rate_limit_wait(response, retries)
        if status < 500:
            error = _error_body(response)
            raise XeroRejectedError(_error_messages(error, status), response_body=error)
        # A failed POST isn't repeated: Xero returns the cached error for the same key, and
        # a new key could create a duplicate.
        if method != "GET" or retries >= self._max_retries:
            raise XeroUnavailableError(
                f"Xero failed to process the request (HTTP {status}), try again later"
            )
        return _backoff(retries)

    def _rate_limit_wait(self, response: httpx.Response, retries: int) -> float:
        """Seconds to wait; raises if that's too long for a web request (e.g. the daily limit)."""
        header = response.headers.get("Retry-After", "")
        wait = float(header) if header.isdigit() else _backoff(retries)
        if wait > self._max_retry_wait or retries >= self._max_retries:
            raise XeroRateLimitedError(
                retry_after=wait, limit=response.headers.get("X-Rate-Limit-Problem")
            )
        return wait


def _headers(access: XeroAccess, idempotency_key: str | None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {access.token}",
        "xero-tenant-id": str(access.tenant_id),
        "Accept": "application/json",  # Xero answers in XML by default
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _is_access_withdrawn(response: httpx.Response) -> bool:
    """The user removed the app in Xero: the token is still valid, but opens nothing."""
    return (
        response.status_code == 403
        and _error_body(response).get("Detail") == "AuthenticationUnsuccessful"
    )


def _parse(response: httpx.Response) -> dict[str, Any]:
    try:
        # Decimal, not float: amounts must stay exact.
        body: dict[str, Any] = json.loads(response.text, parse_float=Decimal)
    except ValueError as exc:
        raise XeroUnavailableError("Xero sent an unreadable answer, try again later") from exc
    return body


def _backoff(retries: int) -> float:
    """0.5, 1, 2... seconds with jitter, so parallel requests don't retry in step."""
    delay: float = BACKOFF_BASE_SECONDS * 2**retries
    return delay * random.uniform(0.5, 1)  # noqa: S311  # not for security


def _log_response(method: str, path: str, response: httpx.Response) -> None:
    logger.info(
        "Xero %s %s: HTTP %d, calls left: %s this minute, %s today",
        method,
        path,
        response.status_code,
        response.headers.get("X-MinLimit-Remaining"),
        response.headers.get("X-DayLimit-Remaining"),
    )


def _error_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {"Message": response.text}


def _error_messages(body: dict[str, Any], status: int) -> list[str]:
    """Xero's own messages: every ValidationErrors entry, else the general message."""
    messages = list(dict.fromkeys(_validation_messages(body)))  # unique, in order
    if messages:
        return messages
    return [body.get("Message") or body.get("Detail") or f"HTTP {status}"]


def _validation_messages(node: Any) -> list[str]:
    # Errors sit at different depths: on the invoice itself, on its lines or its contact.
    if isinstance(node, list):
        return [message for item in node for message in _validation_messages(item)]
    if not isinstance(node, dict):
        return []
    own = [error["Message"] for error in node.get("ValidationErrors") or []]
    nested = [value for key, value in node.items() if key != "ValidationErrors"]
    return own + _validation_messages(nested)
