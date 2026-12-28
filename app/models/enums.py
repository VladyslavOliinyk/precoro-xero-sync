from enum import StrEnum


class ConnectionStatus(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class IntegrationStatus(StrEnum):
    # Between "attempt started" and "result recorded"; stays if the app crashed in between.
    PENDING = "pending"
    INTEGRATED = "integrated"
    FAILED = "failed"


class AttemptAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"


class AttemptOutcome(StrEnum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
