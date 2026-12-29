from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.clock import Clock
from app.errors import NotConnectedError, RefreshTokenRejectedError
from app.integrations.xero.oauth import XeroOAuthClient
from app.integrations.xero.schemas import TokenResponse
from app.models import ConnectionStatus, XeroConnection
from app.repositories.connection_repository import ConnectionRepository
from app.security import TokenCipher

# Refresh a little early, so a token doesn't expire on its way to Xero.
EXPIRY_MARGIN = timedelta(seconds=60)


@dataclass(frozen=True)
class XeroAccess:
    """What a call to Xero's API needs: the token and the organisation it is for."""

    tenant_id: UUID
    token: str = field(repr=False)


class TokenStore:
    """Hands out a valid access token and refreshes it when needed.

    Works in its own short sessions: new tokens must be committed at once, without
    committing (or releasing the locks of) whatever the calling service is doing.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        oauth: XeroOAuthClient,
        cipher: TokenCipher,
        clock: Clock,
    ) -> None:
        self._session_factory = session_factory
        self._oauth = oauth
        self._cipher = cipher
        self._clock = clock

    def get(self) -> XeroAccess:
        with self._session_factory() as session:
            connection = ConnectionRepository(session).get()
            access = self._usable_access(connection)
        return access or self._refresh(rejected_token=None)

    def refresh(self, rejected_token: str) -> XeroAccess:
        """Replace a token Xero answered 401 to, although it looked valid."""
        return self._refresh(rejected_token)

    def disconnect(self, rejected_token: str) -> None:
        """Forget the tokens after Xero has withdrawn access to the organisation."""
        with self._session_factory() as session:
            connection = ConnectionRepository(session).get_for_update()
            # Skip if the user has reconnected meanwhile: the new token is not the rejected one.
            if (
                connection is not None
                and connection.access_token_enc is not None
                and self._cipher.decrypt(connection.access_token_enc) == rejected_token
            ):
                connection.disconnect()
                session.commit()

    def _refresh(self, rejected_token: str | None) -> XeroAccess:
        with self._session_factory() as session:
            # The lock lets one request refresh; the others wait here and find the new token.
            connection = ConnectionRepository(session).get_for_update()
            access = self._usable_access(connection)
            if access and access.token != rejected_token:
                return access  # another request has refreshed it while this one waited
            # Can't happen after _usable_access (a CHECK guarantees the tokens); for mypy.
            if connection is None or connection.refresh_token_enc is None:
                raise NotConnectedError()
            # Taken before the call, so the token is never believed to live longer than it does.
            requested_at = self._clock.now()
            try:
                tokens = self._oauth.refresh(self._cipher.decrypt(connection.refresh_token_enc))
            except RefreshTokenRejectedError as exc:
                connection.disconnect()
                session.commit()
                raise NotConnectedError() from exc
            self._set_tokens(connection, tokens, requested_at)
            session.commit()  # also releases the lock: the waiting requests see the new token
            return XeroAccess(
                tenant_id=connection.tenant_id, token=tokens.access_token.get_secret_value()
            )

    def _set_tokens(
        self, connection: XeroConnection, tokens: TokenResponse, requested_at: datetime
    ) -> None:
        """Both tokens at once: Xero replaces the refresh token on every refresh."""
        connection.access_token_enc = self._cipher.encrypt(tokens.access_token.get_secret_value())
        connection.refresh_token_enc = self._cipher.encrypt(tokens.refresh_token.get_secret_value())
        connection.access_expires_at = requested_at + timedelta(seconds=tokens.expires_in)

    def _usable_access(self, connection: XeroConnection | None) -> XeroAccess | None:
        """The stored token, or None if it is about to expire; raises NotConnectedError."""
        if (
            connection is None
            or connection.status is not ConnectionStatus.CONNECTED
            or connection.access_token_enc is None
            or connection.access_expires_at is None
        ):
            raise NotConnectedError()
        if connection.access_expires_at - self._clock.now() < EXPIRY_MARGIN:
            return None
        return XeroAccess(
            tenant_id=connection.tenant_id,
            token=self._cipher.decrypt(connection.access_token_enc),
        )
