from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings


def create_db_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url,
        # Check a pooled connection before use: a restarted Postgres then fails no request.
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
    )


def create_lock_engine(settings: Settings) -> Engine:
    """Connections that hold invoice locks, one for the whole time an invoice is being sent.

    A pool of their own: in the main one, slow answers from Xero would leave no connections
    for other requests. Its size also limits the sends: when it is empty, connecting fails
    at once with sqlalchemy.exc.TimeoutError.
    """
    return create_engine(
        settings.database_url,
        pool_size=settings.max_concurrent_sends,
        max_overflow=0,
        pool_timeout=0,
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    # expire_on_commit=False: objects stay readable after commit, e.g. to build a response.
    return sessionmaker(bind=engine, expire_on_commit=False)
