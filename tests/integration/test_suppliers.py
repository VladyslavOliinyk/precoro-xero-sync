"""Listing Xero's contacts, importing them as suppliers and refreshing the copies."""

from typing import Any
from uuid import uuid4

import pytest
import respx
from fastapi.testclient import TestClient

from app.integrations.xero.client import API_URL
from app.models import XeroConnection

CONTACTS_URL = f"{API_URL}/Contacts"


def _contact(name: str, **overrides: Any) -> dict[str, Any]:
    return {
        "ContactID": str(uuid4()),
        "ContactStatus": "ACTIVE",
        "Name": name,
        "EmailAddress": "",
        "IsSupplier": False,
        **overrides,
    }


def _page(*contacts: dict[str, Any], page: int = 1, page_count: int = 1) -> dict[str, Any]:
    pagination = {"page": page, "pageSize": 100, "pageCount": page_count, "itemCount": 101}
    return {"Contacts": list(contacts), "pagination": pagination}


def _import(client: TestClient, *contacts: dict[str, Any]) -> Any:
    ids = [contact["ContactID"] for contact in contacts]
    response = client.post("/suppliers/import", json={"contact_ids": ids})
    assert response.status_code == 200
    return response.json()


@pytest.mark.usefixtures("connected")
def test_every_page_can_be_listed_and_imported_contacts_are_marked(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    first, last = _contact("ABC Furniture"), _contact("Young Bros")
    by_id = respx_mock.get(CONTACTS_URL, params={"IDs": last["ContactID"]})
    by_id.respond(json=_page(last))
    active = {"where": 'ContactStatus=="ACTIVE"', "order": "Name"}
    respx_mock.get(CONTACTS_URL, params={"page": 1, **active}).respond(
        json=_page(first, page_count=2)
    )
    respx_mock.get(CONTACTS_URL, params={"page": 2, **active}).respond(
        json=_page(last, page=2, page_count=2)
    )
    _import(client, last)

    pages = [client.get("/xero/contacts", params={"page": n}).json() for n in (1, 2)]

    assert [page["page_count"] for page in pages] == [2, 2]
    marks = [(i["name"], i["already_imported"]) for page in pages for i in page["items"]]
    assert marks == [("ABC Furniture", False), ("Young Bros", True)]


@pytest.mark.usefixtures("connected")
def test_import_copies_the_fields_and_never_imports_twice(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    contact = _contact(
        "ABC Furniture",
        EmailAddress="info@abc.example",
        TaxNumber="12-3456789",
        DefaultCurrency="USD",
    )
    archived = _contact("Old Supplier", ContactStatus="ARCHIVED")
    unknown = _contact("Never existed")
    respx_mock.get(CONTACTS_URL).respond(json=_page(contact, archived))

    result = _import(client, contact, contact, archived, unknown)

    assert len(result["imported"]) == 1
    supplier = result["imported"][0]
    assert supplier == {
        "id": supplier["id"],
        "xero_contact_id": contact["ContactID"],
        "name": "ABC Furniture",
        "email": "info@abc.example",
        "tax_number": "12-3456789",
        "currency": "USD",
        "is_active": True,
    }
    assert result["not_found"] == [archived["ContactID"], unknown["ContactID"]]

    again = _import(client, contact)

    assert again == {"imported": [], "already_imported": [supplier], "not_found": []}
    assert client.get("/suppliers").json() == [supplier]


@pytest.mark.usefixtures("connected")
def test_refresh_follows_renames_and_archiving_but_keeps_ids(
    client: TestClient, respx_mock: respx.MockRouter
) -> None:
    renamed, archived, same = _contact("Old name"), _contact("Closing"), _contact("Same")
    route = respx_mock.get(CONTACTS_URL)
    route.respond(json=_page(renamed, archived, same))
    before = {s["name"]: s["id"] for s in _import(client, renamed, archived, same)["imported"]}
    route.respond(
        json=_page({**renamed, "Name": "New name"}, {**archived, "ContactStatus": "ARCHIVED"}, same)
    )

    result = client.post("/suppliers/refresh").json()

    assert [(s["id"], s["name"], s["is_active"]) for s in result["updated"]] == [
        (before["Old name"], "New name", True),
        (before["Closing"], "Closing", False),
    ]
    assert result["unchanged"] == 1


def test_contacts_need_a_connection_but_imported_suppliers_stay_visible(
    client: TestClient, connected: XeroConnection, respx_mock: respx.MockRouter
) -> None:
    contact = _contact("ABC Furniture")
    respx_mock.get(CONTACTS_URL).respond(json=_page(contact))
    respx_mock.delete(url__regex=r".*/connections/.*").respond(204)
    _import(client, contact)
    client.delete("/connection")

    refused = client.post("/suppliers/import", json={"contact_ids": [contact["ContactID"]]})

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "not_connected"
    assert len(client.get("/suppliers").json()) == 1
