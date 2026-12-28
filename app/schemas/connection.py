from uuid import UUID

from pydantic import BaseModel

from app.config import CONNECT_PATH
from app.models import ConnectionStatus, XeroConnection


class Organisation(BaseModel):
    tenant_id: UUID
    name: str


class ConnectionResponse(BaseModel):
    status: ConnectionStatus
    # Kept after a disconnect, so the user sees which organisation to connect again.
    organisation: Organisation | None = None
    connect_url: str | None = None
    warning: str | None = None

    @classmethod
    def from_model(cls, connection: XeroConnection | None) -> "ConnectionResponse":
        if connection is None:
            return cls(status=ConnectionStatus.DISCONNECTED, connect_url=CONNECT_PATH)
        connected = connection.status is ConnectionStatus.CONNECTED
        return cls(
            status=connection.status,
            organisation=Organisation(tenant_id=connection.tenant_id, name=connection.tenant_name),
            connect_url=None if connected else CONNECT_PATH,
        )
