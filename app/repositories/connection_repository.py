from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models import SINGLETON_CONNECTION_ID, OAuthState, XeroConnection


class ConnectionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_state(self, state: str, created_at: datetime) -> None:
        self._session.add(OAuthState(state=state, created_at=created_at))

    def pop_state(self, state: str) -> datetime | None:
        """Delete the state and return when it was issued; None if it doesn't exist.

        One DELETE ... RETURNING, so two concurrent callbacks can't both use the same state.
        """
        return self._session.scalar(
            delete(OAuthState).where(OAuthState.state == state).returning(OAuthState.created_at)
        )

    def delete_states_before(self, moment: datetime) -> None:
        self._session.execute(delete(OAuthState).where(OAuthState.created_at < moment))

    def get(self) -> XeroConnection | None:
        return self._session.get(XeroConnection, SINGLETON_CONNECTION_ID)

    def get_for_update(self) -> XeroConnection | None:
        """Lock the row until the transaction ends and read its latest committed state."""
        return self._session.get(
            XeroConnection, SINGLETON_CONNECTION_ID, with_for_update=True, populate_existing=True
        )

    def save(self, connection: XeroConnection) -> XeroConnection:
        """Insert the connection, or overwrite the existing row."""
        return self._session.merge(connection)
