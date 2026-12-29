"""Precoro invoice → Xero bill: the number fallback and exact amounts."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.integrations.xero.mappers import to_bill
from app.schemas.invoices import PrecoroInvoice

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "precoro_invoice.json"


@pytest.fixture
def payload() -> dict[str, Any]:
    result: dict[str, Any] = json.loads(FIXTURE.read_text("utf-8"))
    return result


def _to_bill(payload: dict[str, Any]) -> dict[str, Any]:
    invoice = PrecoroInvoice.model_validate(payload)
    return to_bill(invoice, uuid4(), [uuid4() for _ in invoice.items])


def test_internal_number_is_used_when_the_supplier_gave_none(payload: dict[str, Any]) -> None:
    payload["invoice_number"] = None

    assert _to_bill(payload)["InvoiceNumber"] == "INV-2026-0042"


def test_bill_keeps_the_currency_of_the_invoice(payload: dict[str, Any]) -> None:
    payload["currency"] = "EUR"

    assert _to_bill(payload)["CurrencyCode"] == "EUR"


def test_amounts_reach_xero_digit_for_digit(payload: dict[str, Any]) -> None:
    payload["items"][0] |= {"quantity": "12345678901234567.89", "price": "0.1005"}

    line = _to_bill(payload)["LineItems"][0]

    assert (line["Quantity"], line["UnitAmount"]) == ("12345678901234567.89", "0.1005")


def test_float_amounts_are_refused(payload: dict[str, Any]) -> None:
    payload["items"][0]["price"] = 189.9

    with pytest.raises(ValidationError, match="send amounts as strings"):
        PrecoroInvoice.model_validate(payload)
