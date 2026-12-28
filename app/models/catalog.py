"""Data imported from Xero: suppliers (contacts) and options of the chart-of-accounts field.

Xero IDs only mean something inside one organisation, so every row carries `tenant_id`
and uniqueness is per tenant.
"""

from uuid import UUID

from sqlalchemy import Identity, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

# ID of the Chart of accounts custom field in Precoro.
CHART_OF_ACCOUNTS_FIELD_ID = 12


class Supplier(Base, TimestampMixin):
    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("tenant_id", "xero_contact_id"),)

    # Our own ID: the one Precoro sends as `supplier_id`.
    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    tenant_id: Mapped[UUID]
    xero_contact_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    tax_number: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(String(3))
    # False once the contact is archived or gone in Xero; kept, since invoices may refer to it.
    is_active: Mapped[bool] = mapped_column(default=True)


class CustomFieldOption(Base, TimestampMixin):
    __tablename__ = "custom_field_options"
    __table_args__ = (UniqueConstraint("tenant_id", "custom_field_id", "xero_account_id"),)

    # Our own ID: the one Precoro sends as `option_id`.
    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    custom_field_id: Mapped[int]
    tenant_id: Mapped[UUID]
    xero_account_id: Mapped[UUID]
    code: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    # False once the account is archived in Xero; a bill line with it is refused before sending.
    is_active: Mapped[bool] = mapped_column(default=True)
