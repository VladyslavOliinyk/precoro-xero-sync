from cryptography.fernet import Fernet, InvalidToken

from app.errors import TokensUnreadableError


class TokenCipher:
    """Encrypts OAuth tokens before they reach the database (Fernet: AES + HMAC)."""

    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key)  # raises on a malformed key, so a bad key fails at startup

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken as exc:
            raise TokensUnreadableError() from exc
