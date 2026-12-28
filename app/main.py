from fastapi import FastAPI

from app.api import health


def create_app() -> FastAPI:
    """Build the application: a factory, so tests get a fresh app with their own overrides."""
    app = FastAPI(title="Precoro ↔ Xero sync")
    app.include_router(health.router)
    return app


app = create_app()
