import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api import accounts, auth, connection, health, invoices, suppliers
from app.config import Settings
from app.db import create_db_engine, create_lock_engine, create_session_factory
from app.errors import AppError, error_responses, register_exception_handlers
from app.security import TokenCipher


def _configure_logging() -> None:
    """Show the app's INFO messages, e.g. Xero's remaining limits.

    Uvicorn configures only its own loggers, so without this they would be lost.
    """
    logger = logging.getLogger("app")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    A factory instead of a module-level app: tests pass their own settings (test database,
    fake credentials), and importing this module never reads the environment.
    Run with: uvicorn app.main:create_app --factory
    """
    _configure_logging()
    settings = settings or Settings()
    engine = create_db_engine(settings)
    lock_engine = create_lock_engine(settings)
    http = httpx.Client(
        timeout=httpx.Timeout(
            settings.xero_read_timeout_seconds, connect=settings.xero_connect_timeout_seconds
        )
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        http.close()
        lock_engine.dispose()
        engine.dispose()

    app = FastAPI(
        title="Precoro ↔ Xero sync",
        lifespan=lifespan,
        responses=error_responses(AppError),  # 500, possible everywhere
    )
    app.state.settings = settings
    app.state.session_factory = create_session_factory(engine)
    app.state.lock_engine = lock_engine
    app.state.http = http
    app.state.token_cipher = TokenCipher(settings.token_encryption_key.get_secret_value())

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(connection.router)
    app.include_router(suppliers.router)
    app.include_router(accounts.router)
    app.include_router(invoices.router)
    return app
