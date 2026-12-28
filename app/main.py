from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health
from app.config import Settings
from app.db import create_db_engine, create_session_factory
from app.errors import register_exception_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    A factory instead of a module-level app: tests pass their own settings (test database,
    fake credentials), and importing this module never reads the environment.
    Run with: uvicorn app.main:create_app --factory
    """
    settings = settings or Settings()
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="Precoro ↔ Xero sync", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = create_session_factory(engine)

    register_exception_handlers(app)
    app.include_router(health.router)
    return app
