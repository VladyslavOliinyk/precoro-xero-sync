"""Importing Xero's expense accounts as options of the Chart of accounts field."""

from typing import Any
from uuid import uuid4

import pytest
import respx
from fastapi.testclient import TestClient

from app.integrations.xero.client import API_URL

ACCOUNTS_URL = f"{API_URL}/Accounts"
OPTIONS_URL = "/custom-fields/12/options"


def _account(code: str, name: str, **overrides: Any) -> dict[str, Any]:
    return {
        "AccountID": str(uuid4()),
        "Code": code,
        "Name": name,
        "Class": "EXPENSE",
        "Status": "ACTIVE",
        **overrides,
    }


@pytest.mark.usefixtures("connected")
def test_only_active_expense_accounts_are_imported(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    office = _account("453", "Office Expenses")
    respx_mock.get(ACCOUNTS_URL).respond(
        json={
            "Accounts": [
                office,
                _account("200", "Sales", Class="REVENUE"),
                _account("999", "Old costs", Status="ARCHIVED"),
            ]
        }
    )

    result = client.post(f"{OPTIONS_URL}/import").json()

    (option,) = result["created"]
    assert option == {
        "id": option["id"],
        "custom_field_id": 12,
        "xero_account_id": office["AccountID"],
        "code": "453",
        "name": "Office Expenses",
        "is_active": True,
    }
    assert client.get(OPTIONS_URL).json() == [option]


@pytest.mark.usefixtures("connected")
def test_importing_again_adds_new_updates_known_and_follows_archiving(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    same, renamed, archived = (
        _account("400", "Advertising"),
        _account("453", "Office"),
        _account("461", "Printing"),
    )
    route = respx_mock.get(ACCOUNTS_URL)
    route.respond(json={"Accounts": [same, renamed, archived]})
    first = client.post(f"{OPTIONS_URL}/import").json()["created"]
    ids = {option["code"]: option["id"] for option in first}
    route.respond(
        json={
            "Accounts": [
                same,
                {**renamed, "Name": "Office Expenses"},
                {**archived, "Status": "ARCHIVED"},
                _account("310", "Cost of Goods Sold"),
            ]
        }
    )

    result = client.post(f"{OPTIONS_URL}/import").json()

    assert [option["code"] for option in result["created"]] == ["310"]
    assert [(o["id"], o["name"], o["is_active"]) for o in result["updated"]] == [
        (ids["453"], "Office Expenses", True),
        (ids["461"], "Printing", False),
    ]
    assert result["unchanged"] == 1
    assert len(client.get(OPTIONS_URL).json()) == 4

    route.respond(json={"Accounts": [archived]})  # active again
    restored = client.post(f"{OPTIONS_URL}/import").json()["updated"]
    assert (ids["461"], True) in [(o["id"], o["is_active"]) for o in restored]
