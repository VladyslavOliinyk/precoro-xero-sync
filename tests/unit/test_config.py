import pytest
from pydantic import ValidationError

from app.config import Settings
from tests.helpers import make_settings


def test_secrets_are_masked_in_repr() -> None:
    settings = make_settings(
        xero_client_secret="super-secret-value", token_encryption_key="key-value"
    )

    assert "super-secret-value" not in repr(settings)
    assert "key-value" not in repr(settings)
    assert settings.xero_client_secret.get_secret_value() == "super-secret-value"


def test_missing_required_setting_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XERO_CLIENT_SECRET", raising=False)

    with pytest.raises(ValidationError, match="xero_client_secret") as error:
        Settings(
            _env_file=None,
            xero_client_id="id",
            xero_redirect_uri="http://localhost:8000/auth/callback",
            database_url="postgresql+psycopg://localhost/db",
            token_encryption_key="key-value",
        )

    assert "key-value" not in str(error.value)
