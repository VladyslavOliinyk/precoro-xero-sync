from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Where the user starts (or restarts) the connection to Xero.
CONNECT_PATH = "/auth/connect"


class Settings(BaseSettings):
    """Application configuration, read from environment variables or `.env`.

    Secrets are `SecretStr`: their repr is masked, so printing or logging the settings
    never reveals them. Call `.get_secret_value()` only where the raw value is needed.
    """

    # hide_input_in_errors: otherwise the error about one missing setting prints the others.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    xero_client_id: str
    xero_client_secret: SecretStr
    xero_redirect_uri: str

    xero_connect_timeout_seconds: float = 5
    xero_read_timeout_seconds: float = 30
    xero_max_retries: int = 3
    # Longest pause Xero may ask for (429) before the request fails instead of waiting.
    # Retries of a create must also fit into the 6 minutes Xero remembers an Idempotency-Key.
    xero_max_retry_wait_seconds: float = 60

    # Xero allows 5 calls at a time per organisation; more sends would only collect 429s.
    max_concurrent_sends: int = 5

    database_url: str
    database_connect_timeout_seconds: int = 5

    token_encryption_key: SecretStr
