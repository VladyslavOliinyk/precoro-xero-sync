"""Shapes of Xero's requests and responses. Nothing outside integrations/xero builds them."""

import base64
import json
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class TokenResponse(BaseModel):
    # Without hide_input_in_errors a malformed response would put the tokens in the error text.
    model_config = ConfigDict(hide_input_in_errors=True)

    access_token: SecretStr
    refresh_token: SecretStr
    expires_in: int

    @property
    def authentication_event_id(self) -> str | None:
        """ID of the authorisation that issued this token, from the JWT payload.

        The signature is not checked: the token came straight from Xero over TLS, and
        the claim only selects an organisation from Xero's own list.
        """
        try:
            payload = self.access_token.get_secret_value().split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            return str(claims["authentication_event_id"])
        except (IndexError, KeyError, TypeError, ValueError):
            return None


class XeroTenant(BaseModel):
    """One item of GET /connections."""

    connection_id: UUID = Field(alias="id")
    auth_event_id: str = Field(alias="authEventId")
    tenant_id: UUID = Field(alias="tenantId")
    tenant_type: str = Field(alias="tenantType")
    tenant_name: str | None = Field(alias="tenantName")
