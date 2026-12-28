from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Where the user starts (or restarts) the connection to Xero.
CONNECT_PATH = "/auth/connect"


class Settings(BaseSettings):
    """Application configuration, read from environment variables or `.env`.

    Secrets are `SecretStr`: their repr is masked, so printing or logging the settings
    never reveals them. Call `.get_secret_value()` only where the raw value is needed.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    xero_client_id: str
    xero_client_secret: SecretStr
    xero_redirect_uri: str

    xero_connect_timeout_seconds: float = 5
    xero_read_timeout_seconds: float = 30

    database_url: str
    database_connect_timeout_seconds: int = 5

    token_encryption_key: SecretStr
