"""Listing Xero's contacts, importing them as suppliers and refreshing the copies."""

from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.integrations.xero.client import API_URL
from app.models import Supplier, XeroConnection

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
    first, new, last = _contact("ABC Furniture"), _contact("Xenon"), _contact("Young Bros")
    by_id = respx_mock.get(CONTACTS_URL, params={"IDs": last["ContactID"]})
    by_id.respond(json=_page(last))
    active = {"where": 'ContactStatus=="ACTIVE"', "order": "Name"}
    respx_mock.get(CONTACTS_URL, params={"page": 1, **active}).respond(
        json=_page(first, page_count=2)
    )
    respx_mock.get(CONTACTS_URL, params={"page": 2, **active}).respond(
        json=_page(new, last, page=2, page_count=2)
    )
    _import(client, last)

    pages = [client.get("/xero/contacts", params={"page": n}).json() for n in (1, 2)]

    assert [page["page_count"] for page in pages] == [2, 2]
    marks = [(i["name"], i["already_imported"]) for page in pages for i in page["items"]]
    assert marks == [("ABC Furniture", False), ("Xenon", False), ("Young Bros", True)]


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
    gone = _contact("Gone")
    contacts = [renamed, archived, same, gone]
    route = respx_mock.get(CONTACTS_URL)
    route.respond(json=_page(*contacts))
    before = {s["name"]: s["id"] for s in _import(client, *contacts)["imported"]}
    route.respond(
        json=_page({**renamed, "Name": "New name"}, {**archived, "ContactStatus": "ARCHIVED"}, same)
    )

    result = client.post("/suppliers/refresh").json()

    assert [(s["id"], s["name"], s["is_active"]) for s in result["updated"]] == [
        (before["Old name"], "New name", True),
        (before["Closing"], "Closing", False),
        (before["Gone"], "Gone", False),  # Xero no longer returns it
    ]
    assert result["unchanged"] == 1
    query = route.calls.last.request.url.params
    assert query["IDs"] == ",".join(contact["ContactID"] for contact in contacts)
    assert query["includeArchived"] == "true"


def test_refresh_reaches_suppliers_beyond_the_first_hundred(
    client: TestClient,
    session: Session,
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
) -> None:
    session.add_all(
        Supplier(tenant_id=connected.tenant_id, xero_contact_id=uuid4(), name="Old name")
        for _ in range(101)
    )
    session.commit()

    def answer(request: httpx.Request) -> httpx.Response:
        ids = request.url.params["IDs"].split(",")
        assert len(ids) <= 100  # Xero's page: the rest would be missing from the answer
        return httpx.Response(
            200, json=_page(*(_contact("New name", ContactID=contact_id) for contact_id in ids))
        )

    respx_mock.get(CONTACTS_URL).mock(side_effect=answer)

    updated = client.post("/suppliers/refresh").json()["updated"]

    assert [(s["name"], s["is_active"]) for s in updated] == [("New name", True)] * 101


def test_contact_imported_by_a_parallel_request_is_not_doubled(
    client: TestClient,
    session: Session,
    connected: XeroConnection,
    respx_mock: respx.MockRouter,
) -> None:
    contact = _contact("ABC Furniture")

    def answer(_: httpx.Request) -> httpx.Response:
        # The other request saves the same contact while this one is waiting for Xero.
        session.add(
            Supplier(
                tenant_id=connected.tenant_id,
                xero_contact_id=contact["ContactID"],
                name="ABC Furniture",
            )
        )
        session.commit()
        return httpx.Response(200, json=_page(contact))

    respx_mock.get(CONTACTS_URL).mock(side_effect=answer)

    result = _import(client, contact)

    assert (result["imported"], result["not_found"]) == ([], [])
    assert result["already_imported"] == client.get("/suppliers").json()
    assert len(result["already_imported"]) == 1


@pytest.mark.usefixtures("connected")
def test_suppliers_of_another_organisation_are_not_ours(
    client: TestClient, session: Session, respx_mock: respx.MockRouter
) -> None:
    contact = _contact("ABC Furniture")
    session.add(
        Supplier(tenant_id=uuid4(), xero_contact_id=contact["ContactID"], name="ABC Furniture")
    )
    session.commit()
    respx_mock.get(CONTACTS_URL).respond(json=_page(contact))

    assert client.get("/suppliers").json() == []
    (item,) = client.get("/xero/contacts").json()["items"]
    assert item["already_imported"] is False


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
