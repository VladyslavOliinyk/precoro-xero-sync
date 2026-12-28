"""The result of sending Precoro invoices to Xero: current state and full attempt history."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, db_enum
from app.models.enums import AttemptAction, AttemptOutcome, IntegrationStatus


class InvoiceIntegration(Base, TimestampMixin):
    """Current state of one Precoro invoice in Xero. No row means "not integrated".

    The row is also the lock (SELECT ... FOR UPDATE) that keeps two concurrent sends
    of the same invoice from creating two bills.
    """

    __tablename__ = "invoice_integrations"

    precoro_invoice_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[UUID]
    status: Mapped[IntegrationStatus] = mapped_column(
        db_enum(IntegrationStatus, "integration_status")
    )
    # Kept when a later attempt fails: the bill is still in Xero and the next send updates it.
    xero_invoice_id: Mapped[UUID | None]


class IntegrationAttempt(Base):
    """One send of an invoice: what was sent, what Xero answered, and the outcome."""

    __tablename__ = "integration_attempts"
    __table_args__ = (
        CheckConstraint(
            "(outcome = 'pending') = (finished_at IS NULL)", name="finished_unless_pending"
        ),
        Index("ix_integration_attempts_invoice_created", "precoro_invoice_id", "created_at"),
    )

    # Also sent as Xero's Idempotency-Key: unique per attempt, reused only by retries within it.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    precoro_invoice_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("invoice_integrations.precoro_invoice_id", ondelete="CASCADE")
    )
    action: Mapped[AttemptAction] = mapped_column(db_enum(AttemptAction, "attempt_action"))
    outcome: Mapped[AttemptOutcome] = mapped_column(db_enum(AttemptOutcome, "attempt_outcome"))
    xero_invoice_id: Mapped[UUID | None]
    # The bill as sent to Xero; null when pre-flight checks stopped the send.
    request_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Xero's raw answer on failure, kept for diagnosis.
    xero_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Human-readable messages: Xero's validation errors or our pre-flight findings.
    messages: Mapped[list[str]] = mapped_column(JSONB, default=list)
    expected_total: Mapped[Decimal | None] = mapped_column(Numeric)
    xero_total: Mapped[Decimal | None] = mapped_column(Numeric)
    created_at: Mapped[datetime]  # from Clock
    finished_at: Mapped[datetime | None]
