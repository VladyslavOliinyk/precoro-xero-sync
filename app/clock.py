from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Source of the current time.

    Injected instead of calling `datetime.now()` directly, so tests can move time
    (e.g. "the access token is 31 minutes old") without sleeping or patching modules.
    """

    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)
