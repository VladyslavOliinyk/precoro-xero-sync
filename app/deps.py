"""FastAPI dependencies: the only place where endpoints get settings, sessions and services.

Shared objects (settings, session factory) live on `app.state`, created in `create_app()`,
so there are no module-level globals and tests can build an app with their own settings.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.clock import Clock, SystemClock
from app.config import Settings


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    # Services own transactions (explicit commit); closing rolls back anything left open.
    with request.app.state.session_factory() as session:
        yield session


def get_clock() -> Clock:
    return SystemClock()


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[Session, Depends(get_session)]
ClockDep = Annotated[Clock, Depends(get_clock)]
