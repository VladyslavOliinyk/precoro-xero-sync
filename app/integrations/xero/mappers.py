"""Precoro's documents in the form Xero expects."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.schemas.invoices import PrecoroInvoice, PrecoroItem


def bill_number(invoice: PrecoroInvoice) -> str:
    return invoice.invoice_number or invoice.idn


def to_bill(
    invoice: PrecoroInvoice, contact_id: UUID, account_ids: Sequence[UUID]
) -> dict[str, Any]:
    """Build an approved, untaxed bill; `account_ids` go in the order of the items."""
    bill = {
        "Type": "ACCPAY",
        "Status": "AUTHORISED",
        "LineAmountTypes": "NoTax",
        # Only the ID: any other contact field would overwrite the contact in Xero.
        "Contact": {"ContactID": str(contact_id)},
        "InvoiceNumber": bill_number(invoice),
        "CurrencyCode": invoice.currency,
        "Date": invoice.issue_date.isoformat(),
        "DueDate": invoice.due_date.isoformat(),
        "LineItems": [
            _to_line(item, account_id)
            for item, account_id in zip(invoice.items, account_ids, strict=True)
        ],
    }
    if invoice.url:
        bill["Url"] = invoice.url
    return bill


def with_bill_id(payload: dict[str, Any], bill_id: UUID) -> dict[str, Any]:
    """The same payload, but updating an existing bill instead of creating one."""
    return {"InvoiceID": str(bill_id), **payload}


def bill_key(payload: dict[str, Any]) -> tuple[str, UUID]:
    """The number and contact to search for the bill by."""
    return payload["InvoiceNumber"], UUID(payload["Contact"]["ContactID"])


def bill_url(payload: dict[str, Any]) -> str | None:
    return payload.get("Url")


def _to_line(item: PrecoroItem, account_id: UUID) -> dict[str, str]:
    return {
        "Description": f"{item.name}\n{item.description}" if item.description else item.name,
        "Quantity": _exact(item.quantity),
        "UnitAmount": _exact(item.price),
        # The ID rather than the code: a code can be changed or reused in Xero.
        "AccountID": str(account_id),
    }


def _exact(value: Decimal) -> str:
    """A string, which Xero accepts, instead of a JSON float; "f" avoids forms like 1E+3."""
    return format(value, "f")
