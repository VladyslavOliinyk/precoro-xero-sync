"""Xero's OAuth 2.0 endpoints: authorisation link, code exchange and connected organisations."""

from urllib.parse import urlencode

import httpx
from pydantic import TypeAdapter

from app.errors import OAuthFailedError, XeroUnavailableError
from app.integrations.xero.schemas import TokenResponse, XeroTenant

AUTHORIZE_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"  # noqa: S105  # a URL, not a secret
CONNECTIONS_URL = "https://api.xero.com/connections"

# Least privilege: read contacts and accounts, write invoices, refresh without the user.
SCOPES = "offline_access accounting.contacts.read accounting.settings.read accounting.invoices"

_TENANTS = TypeAdapter(list[XeroTenant])


class XeroOAuthClient:
    def __init__(
        self, http: httpx.Client, client_id: str, client_secret: str, redirect_uri: str
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._redirect_uri = redirect_uri
        self._basic_auth = httpx.BasicAuth(client_id, client_secret)

    def authorize_url(self, state: str) -> str:
        params = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": SCOPES,
            "state": state,
        }
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    def exchange_code(self, code: str) -> TokenResponse:
        request = self._http.build_request(
            "POST",
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._redirect_uri,
            },
        )
        response = self._send(request, auth=self._basic_auth)
        if response.status_code != 200:
            raise OAuthFailedError("Xero did not accept the authorisation code, connect again")
        return TokenResponse.model_validate_json(response.content)

    def list_tenants(self, tokens: TokenResponse) -> list[XeroTenant]:
        bearer = f"Bearer {tokens.access_token.get_secret_value()}"
        request = self._http.build_request(
            "GET", CONNECTIONS_URL, headers={"Authorization": bearer, "Accept": "application/json"}
        )
        response = self._send(request)
        if response.status_code != 200:
            raise OAuthFailedError("Xero did not return the connected organisations, connect again")
        return _TENANTS.validate_json(response.content)

    def _send(self, request: httpx.Request, auth: httpx.Auth | None = None) -> httpx.Response:
        """Send once; an unreachable or failing Xero becomes XeroUnavailableError."""
        try:
            response = self._http.send(request, auth=auth)
        except httpx.TransportError as exc:
            raise XeroUnavailableError("Xero is not reachable, try again later") from exc
        if response.status_code >= 500 or response.status_code == 429:
            raise XeroUnavailableError(
                f"Xero is temporarily unavailable (HTTP {response.status_code}), try again later"
            )
        return response
