from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, db_enum
from app.models.enums import ConnectionStatus

# The app works with one Xero organisation at a time, so the table holds at most one row.
SINGLETON_CONNECTION_ID = 1


class OAuthState(Base):
    """A one-time `state` issued when the OAuth flow starts; checked and deleted in the callback."""

    __tablename__ = "oauth_states"

    state: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime]  # from Clock: drives the TTL


class XeroConnection(Base, TimestampMixin):
    """The connected Xero organisation and its (encrypted) tokens.

    After a disconnect or a dead refresh token the row stays with status `disconnected`
    and the tokens erased, so the app can say which organisation was disconnected.
    """

    __tablename__ = "xero_connections"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_CONNECTION_ID}", name="single_row"),
        CheckConstraint(
            "status = 'disconnected' OR (access_token_enc IS NOT NULL"
            " AND refresh_token_enc IS NOT NULL AND access_expires_at IS NOT NULL)",
            name="connected_has_tokens",
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True, autoincrement=False, default=SINGLETON_CONNECTION_ID
    )
    tenant_id: Mapped[UUID]
    tenant_name: Mapped[str] = mapped_column(Text)
    # Connection id from GET /connections; DELETE /connections/{id} needs it (it is not tenant_id).
    connection_id: Mapped[UUID]
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None]
    status: Mapped[ConnectionStatus] = mapped_column(db_enum(ConnectionStatus, "connection_status"))

    def disconnect(self) -> None:
        self.status = ConnectionStatus.DISCONNECTED
        self.access_token_enc = None
        self.refresh_token_enc = None
        self.access_expires_at = None
