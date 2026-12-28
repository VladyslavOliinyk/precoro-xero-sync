from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import Settings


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
        "token_encryption_key": "test-encryption-key",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)
