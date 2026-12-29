import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from alembic.config import Config
from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import Settings

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"


class _TestDatabase(BaseSettings):
    """Only the test database address is taken from the environment (or `.env`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    test_database_url: str


def make_settings(**overrides: Any) -> Settings:
    """Settings for tests: fake Xero credentials, the test database, and no `.env` lookup."""
    values: dict[str, Any] = {
        "xero_client_id": "test-client-id",
        "xero_client_secret": "test-client-secret",
        "xero_redirect_uri": "http://localhost:8000/auth/callback",
        "database_url": _TestDatabase().test_database_url,
        "token_encryption_key": Fernet.generate_key().decode(),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def basic_auth(client_id: str, client_secret: str) -> str:
    """The Authorization header Xero's token endpoint requires."""
    return "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.current = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, delta: timedelta) -> None:
        self.current += delta


def alembic_config(database_url: str) -> Config:
    """Alembic config for a given database, without alembic.ini (whose logging setup
    would override pytest's log capture)."""
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    # ConfigParser treats "%" as interpolation, so escape it in URLs with encoded characters.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config
