import secrets
from datetime import timedelta

from sqlalchemy.orm import Session

from app.clock import Clock
from app.errors import (
    AppError,
    InvalidOAuthStateError,
    NotConnectedError,
    OAuthFailedError,
)
from app.integrations.xero.oauth import XeroOAuthClient
from app.integrations.xero.schemas import TokenResponse, XeroTenant
from app.integrations.xero.token_store import TokenStore
from app.models import SINGLETON_CONNECTION_ID, ConnectionStatus, XeroConnection
from app.repositories.connection_repository import ConnectionRepository
from app.security import TokenCipher

STATE_TTL = timedelta(minutes=10)


class ConnectionService:
    """Connects the app to one Xero organisation and disconnects it."""

    def __init__(
        self,
        session: Session,
        oauth: XeroOAuthClient,
        tokens: TokenStore,
        cipher: TokenCipher,
        clock: Clock,
    ) -> None:
        self._session = session
        self._connections = ConnectionRepository(session)
        self._oauth = oauth
        self._tokens = tokens
        self._cipher = cipher
        self._clock = clock

    def get(self) -> XeroConnection | None:
        return self._connections.get()

    def start(self) -> tuple[str, str]:
        """Issue a one-time state; return it with the Xero link to send the user to."""
        now = self._clock.now()
        state = secrets.token_urlsafe(32)
        self._connections.delete_states_before(now - STATE_TTL)
        self._connections.add_state(state, created_at=now)
        self._session.commit()
        return state, self._oauth.authorize_url(state)

    def consume_state(self, state: str | None, browser_state: str | None) -> None:
        """Accept a callback only from the browser that started the flow, once, within the TTL."""
        if (
            not state
            or not browser_state
            or not secrets.compare_digest(state.encode(), browser_state.encode())
        ):
            raise InvalidOAuthStateError("Authorisation state does not match, connect again")
        issued_at = self._connections.pop_state(state)
        # Committed before calling Xero: the state stays used even if the rest fails.
        self._session.commit()
        if issued_at is None or self._clock.now() - issued_at > STATE_TTL:
            raise InvalidOAuthStateError("Authorisation link is used or expired, connect again")

    def complete(self, code: str) -> XeroConnection:
        """Exchange the code for tokens and store the organisation the user has chosen."""
        requested_at = self._clock.now()
        tokens = self._oauth.exchange_code(code)
        tenant = _choose_tenant(self._oauth.list_tenants(tokens), tokens)
        connection = self._connections.save(
            XeroConnection(
                id=SINGLETON_CONNECTION_ID,
                tenant_id=tenant.tenant_id,
                tenant_name=tenant.tenant_name or str(tenant.tenant_id),
                connection_id=tenant.connection_id,
                access_token_enc=self._cipher.encrypt(tokens.access_token.get_secret_value()),
                refresh_token_enc=self._cipher.encrypt(tokens.refresh_token.get_secret_value()),
                access_expires_at=requested_at + timedelta(seconds=tokens.expires_in),
                status=ConnectionStatus.CONNECTED,
            )
        )
        self._session.commit()
        return connection

    def disconnect(self) -> str | None:
        """Remove the connection in Xero, then erase the tokens here.

        The user's wish wins: if Xero can't be reached, the app still forgets the tokens,
        and the returned warning says what is left to do in Xero.
        """
        connection = self._connections.get()
        if connection is None:
            return None
        warning = None
        try:
            access = self._tokens.get()
            self._oauth.delete_connection(connection.connection_id, access.token)
        except NotConnectedError:
            return None  # disconnected already, or Xero has just rejected the tokens
        except AppError as exc:
            warning = (
                f"Disconnected here, but not in Xero: {exc.message}. "
                "Remove the app in Xero: Settings > Connected apps"
            )
        connection = self._connections.get_for_update()
        if connection is not None:
            connection.disconnect()
        self._session.commit()
        return warning


def _choose_tenant(tenants: list[XeroTenant], tokens: TokenResponse) -> XeroTenant:
    """Pick the organisation the user has just authorised.

    Xero lists every organisation connected to this app, and marks none as current when the
    user continues without adding a new one. Then the choice is clear only if there is one:
    guessing could send bills to the wrong organisation's books.
    """
    organisations = [t for t in tenants if t.tenant_type == "ORGANISATION"]
    if not organisations:
        raise OAuthFailedError("No Xero organisation was connected, connect again and choose one")
    event_id = tokens.authentication_event_id
    current = [t for t in organisations if t.auth_event_id == event_id]
    candidates = current or organisations
    if len(candidates) > 1:
        raise OAuthFailedError(
            "Several Xero organisations are connected and it is unclear which one to use. "
            "Disconnect the extra ones in Xero (Settings > Connected apps) and connect again",
            details=[t.tenant_name or str(t.tenant_id) for t in candidates],
        )
    return candidates[0]
