"""An imported supplier and accounts, and the invoice from the task that refers to them."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models import CustomFieldOption, Supplier, XeroConnection

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def supplier(session: Session, connected: XeroConnection) -> Supplier:
    supplier = Supplier(
        tenant_id=connected.tenant_id, xero_contact_id=uuid4(), name="ABC Furniture"
    )
    session.add(supplier)
    session.commit()
    return supplier


@pytest.fixture
def options(session: Session, connected: XeroConnection) -> list[CustomFieldOption]:
    options = [
        CustomFieldOption(
            custom_field_id=12,
            tenant_id=connected.tenant_id,
            xero_account_id=uuid4(),
            code=code,
            name=name,
        )
        for code, name in [("453", "Office Expenses"), ("461", "Printing")]
    ]
    session.add_all(options)
    session.commit()
    return options


@pytest.fixture
def invoice(supplier: Supplier, options: list[CustomFieldOption]) -> dict[str, Any]:
    """The invoice from the task, with the IDs of the imported supplier and accounts."""
    payload: dict[str, Any] = json.loads((FIXTURES / "precoro_invoice.json").read_text("utf-8"))
    payload["supplier_id"] = supplier.id
    for item, option in zip(payload["items"], [options[0], options[1], options[0]], strict=True):
        item["custom_fields"][0]["option_id"] = option.id
    return payload
