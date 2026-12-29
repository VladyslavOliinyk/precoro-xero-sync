"""Shapes of Xero's requests and responses. Nothing outside integrations/xero builds them."""

import base64
import json
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, SecretStr

# Xero sends missing text both as null and as "".
OptionalText = Annotated[str | None, BeforeValidator(lambda value: value or None)]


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


class XeroContact(BaseModel):
    contact_id: UUID = Field(alias="ContactID")
    name: str = Field(alias="Name")
    email: OptionalText = Field(alias="EmailAddress", default=None)
    tax_number: OptionalText = Field(alias="TaxNumber", default=None)
    currency: OptionalText = Field(alias="DefaultCurrency", default=None)
    status: str = Field(alias="ContactStatus")
    is_supplier: bool = Field(alias="IsSupplier", default=False)

    @property
    def is_active(self) -> bool:
        return self.status == "ACTIVE"


class Pagination(BaseModel):
    page: int
    page_count: int = Field(alias="pageCount")
    item_count: int = Field(alias="itemCount")


class ContactsPage(BaseModel):
    contacts: list[XeroContact] = Field(alias="Contacts")
    pagination: Pagination


class XeroAccount(BaseModel):
    account_id: UUID = Field(alias="AccountID")
    code: OptionalText = Field(alias="Code", default=None)
    name: str = Field(alias="Name")
    account_class: str = Field(alias="Class")
    status: str = Field(alias="Status")

    @property
    def is_active_expense(self) -> bool:
        return self.account_class == "EXPENSE" and self.status == "ACTIVE"


class AccountsResponse(BaseModel):
    accounts: list[XeroAccount] = Field(alias="Accounts")


class XeroInvoice(BaseModel):
    invoice_id: UUID = Field(alias="InvoiceID")
    status: str = Field(alias="Status")
    total: Decimal = Field(alias="Total")
    url: OptionalText = Field(alias="Url", default=None)
    amount_paid: Decimal = Field(alias="AmountPaid", default=Decimal(0))
    amount_credited: Decimal = Field(alias="AmountCredited", default=Decimal(0))

    @property
    def is_cancelled(self) -> bool:
        """Voided (an approved bill) or deleted (a draft); Xero refuses to update either."""
        return self.status in ("VOIDED", "DELETED")

    @property
    def has_payments(self) -> bool:
        return bool(self.amount_paid or self.amount_credited)


class InvoicesResponse(BaseModel):
    invoices: list[XeroInvoice] = Field(alias="Invoices")
