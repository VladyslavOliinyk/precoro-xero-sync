from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field

from app.models import AttemptAction, IntegrationAttempt, IntegrationStatus


def _refuse_float(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError('send amounts as strings, e.g. "189.90", so that they stay exact')
    return value


ExactDecimal = Annotated[Decimal, BeforeValidator(_refuse_float)]


class PrecoroCustomField(BaseModel):
    custom_field_id: int
    option_id: int | None = None


class PrecoroItem(BaseModel):
    id: int
    name: str = Field(min_length=1)
    description: str | None = None
    quantity: ExactDecimal
    price: ExactDecimal
    custom_fields: list[PrecoroCustomField] = []

    def option_id(self, custom_field_id: int) -> int | None:
        for field in self.custom_fields:
            if field.custom_field_id == custom_field_id:
                return field.option_id
        return None


class PrecoroInvoice(BaseModel):
    """An approved invoice as Precoro sends it; fields the bill doesn't use are ignored."""

    entity_type: Literal["invoice"]
    id: int
    idn: str = Field(min_length=1)
    supplier_id: int
    invoice_number: str | None = None
    currency: str
    issue_date: date
    due_date: date
    url: str | None = None
    sum: ExactDecimal
    items: list[PrecoroItem] = Field(min_length=1)


class SendInvoiceResponse(BaseModel):
    invoice_id: int
    status: IntegrationStatus
    action: AttemptAction
    xero_invoice_id: UUID | None
    precoro_total: str
    xero_total: str
    warnings: list[str]
    sent_at: datetime

    @classmethod
    def from_attempt(cls, attempt: IntegrationAttempt) -> "SendInvoiceResponse":
        return cls(
            invoice_id=attempt.precoro_invoice_id,
            status=IntegrationStatus.INTEGRATED,
            action=attempt.action,
            xero_invoice_id=attempt.xero_invoice_id,
            precoro_total=str(attempt.expected_total),
            xero_total=str(attempt.xero_total),
            warnings=attempt.messages,
            sent_at=attempt.created_at,
        )
