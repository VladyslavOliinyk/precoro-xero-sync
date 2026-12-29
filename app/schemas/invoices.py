from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field

from app.models import (
    AttemptAction,
    AttemptOutcome,
    IntegrationAttempt,
    IntegrationStatus,
    InvoiceIntegration,
)


def _refuse_float(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError('send amounts as strings, e.g. "189.90", so that they stay exact')
    return value


ExactDecimal = Annotated[Decimal, BeforeValidator(_refuse_float)]

# Bounded by the database columns: a larger number is a clear 422 instead of a database error.
InvoiceId = Annotated[int, Field(ge=1, le=2**63 - 1)]
SupplierId = Annotated[int, Field(ge=1, le=2**31 - 1)]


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
    id: InvoiceId
    idn: str = Field(min_length=1)
    supplier_id: SupplierId
    invoice_number: str | None = None
    currency: str
    issue_date: date
    due_date: date
    url: str | None = None
    tax_sum: ExactDecimal = Decimal(0)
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


class AttemptResponse(BaseModel):
    id: UUID
    action: AttemptAction
    # "pending" means the attempt is in progress, or was interrupted by a crash.
    outcome: AttemptOutcome
    xero_invoice_id: UUID | None
    messages: list[str]
    precoro_total: str | None
    xero_total: str | None
    created_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_attempt(cls, attempt: IntegrationAttempt) -> "AttemptResponse":
        return cls(
            id=attempt.id,
            action=attempt.action,
            outcome=attempt.outcome,
            xero_invoice_id=attempt.xero_invoice_id,
            messages=attempt.messages,
            precoro_total=_text(attempt.expected_total),
            xero_total=_text(attempt.xero_total),
            created_at=attempt.created_at,
            finished_at=attempt.finished_at,
        )


class InvoiceIntegrationResponse(BaseModel):
    invoice_id: int
    status: IntegrationStatus | Literal["not_integrated"]
    xero_invoice_id: UUID | None
    attempts: list[AttemptResponse]

    @classmethod
    def build(
        cls,
        invoice_id: int,
        integration: InvoiceIntegration | None,
        attempts: Sequence[IntegrationAttempt],
    ) -> "InvoiceIntegrationResponse":
        return cls(
            invoice_id=invoice_id,
            status=integration.status if integration else "not_integrated",
            xero_invoice_id=integration.xero_invoice_id if integration else None,
            attempts=[AttemptResponse.from_attempt(attempt) for attempt in attempts],
        )


def _text(amount: Decimal | None) -> str | None:
    return None if amount is None else str(amount)
