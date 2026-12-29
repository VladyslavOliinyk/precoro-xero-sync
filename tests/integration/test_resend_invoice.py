"""Life of a bill after it was created: sending again, refusals and the invoice's history."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.integrations.xero.client import API_URL
from tests.helpers import FakeClock

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
INVOICES_URL = f"{API_URL}/Invoices"
STATUS_URL = "/invoices/73015/integration"
BILL_ID = str(uuid4())
BILL_URL = f"{INVOICES_URL}/{BILL_ID}"
# Xero's real answer to updating a voided bill, shortened. Note its "AUTHORISED": Xero repeats
# the status we sent, so the bill's real one has to be read separately.
REFUSAL = json.loads((FIXTURES / "xero_voided_bill_refusal.json").read_text("utf-8"))
REFUSAL_MESSAGE = "Invoice not of valid status for modification"


def _bill(**fields: Any) -> dict[str, Any]:
    bill = {"InvoiceID": BILL_ID, "Status": "AUTHORISED", "Total": 1287.50, **fields}
    return {"Invoices": [bill]}


@pytest.fixture
def save(
    client: TestClient, clock: FakeClock, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> respx.Route:
    """The invoice was already sent and has a bill; returns the route that saves bills."""
    search = respx_mock.get(INVOICES_URL).respond(json={"Invoices": []})
    save = respx_mock.post(INVOICES_URL).respond(json=_bill())
    assert client.post("/invoices/send", json=invoice).status_code == 200
    assert search.call_count == 1
    clock.advance(timedelta(minutes=1))
    return save


def test_changed_invoice_updates_the_same_bill(
    client: TestClient, invoice: dict[str, Any], save: respx.Route
) -> None:
    invoice["items"] = invoice["items"][:1]
    invoice["sum"] = "949.50"
    save.respond(json=_bill(Total=949.50))

    body = client.post("/invoices/send", json=invoice).json()

    assert (body["action"], body["xero_invoice_id"]) == ("update", BILL_ID)
    sent = json.loads(save.calls.last.request.content)
    assert sent["InvoiceID"] == BILL_ID
    assert len(sent["LineItems"]) == 1
    keys = [call.request.headers["Idempotency-Key"] for call in save.calls]
    assert keys[0] != keys[1]  # else Xero would repeat its first answer and ignore the change


def test_failed_update_keeps_the_bill_and_the_next_send_updates_it(
    client: TestClient,
    clock: FakeClock,
    invoice: dict[str, Any],
    save: respx.Route,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(BILL_URL).respond(json=_bill())
    save.respond(400, json=REFUSAL)

    assert client.post("/invoices/send", json=invoice).status_code == 422

    state = client.get(STATUS_URL).json()
    assert (state["status"], state["xero_invoice_id"]) == ("failed", BILL_ID)

    clock.advance(timedelta(minutes=1))
    save.respond(json=_bill())
    assert client.post("/invoices/send", json=invoice).json()["action"] == "update"
    assert json.loads(save.calls.last.request.content)["InvoiceID"] == BILL_ID

    state = client.get(STATUS_URL).json()
    assert (state["status"], state["xero_invoice_id"]) == ("integrated", BILL_ID)
    history = [(a["action"], a["outcome"], a["messages"]) for a in state["attempts"]]
    assert history == [  # newest first
        ("update", "success", []),
        ("update", "failed", [REFUSAL_MESSAGE]),
        ("create", "success", []),
    ]


@pytest.mark.parametrize(
    ("bill", "reason"),
    [
        ({"Status": "VOIDED"}, "was voided in Xero"),
        ({"Status": "DELETED"}, "was deleted in Xero"),
        ({"Status": "PAID", "AmountPaid": 1287.50}, "already has payments"),
        ({"Status": "AUTHORISED", "AmountPaid": 100}, "already has payments"),
        ({"Status": "AUTHORISED", "AmountCredited": 100}, "already has payments or credits"),
    ],
)
def test_refused_update_of_a_voided_or_paid_bill_explains_why(
    client: TestClient,
    invoice: dict[str, Any],
    save: respx.Route,
    respx_mock: respx.MockRouter,
    bill: dict[str, Any],
    reason: str,
) -> None:
    respx_mock.get(BILL_URL).respond(json=_bill(**bill))
    save.respond(400, json=REFUSAL)

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 422
    ours, xeros = response.json()["error"]["details"]
    assert reason in ours
    assert xeros == REFUSAL_MESSAGE
    assert save.call_count == 2  # the first send and the refused update, no new bill
    state = client.get(STATUS_URL).json()
    assert (state["status"], state["xero_invoice_id"]) == ("failed", BILL_ID)
    assert state["attempts"][0]["messages"] == [ours, xeros]


def test_refusal_is_reported_even_if_the_bill_cannot_be_read(
    client: TestClient,
    invoice: dict[str, Any],
    save: respx.Route,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(BILL_URL).mock(return_value=httpx.Response(404, json={"Message": "Not found"}))
    save.respond(400, json=REFUSAL)

    response = client.post("/invoices/send", json=invoice)

    assert response.json()["error"]["details"] == [REFUSAL_MESSAGE]


def test_history_shows_only_the_attempts_of_its_own_invoice(
    client: TestClient, invoice: dict[str, Any], save: respx.Route
) -> None:
    other_bill_id = str(uuid4())
    save.respond(json=_bill(InvoiceID=other_bill_id))
    other = {**invoice, "id": 73016, "invoice_number": "PD-88214"}
    assert client.post("/invoices/send", json=other).status_code == 200

    for url, bill_id in [
        (STATUS_URL, BILL_ID),
        ("/invoices/73016/integration", other_bill_id),
    ]:
        (attempt,) = client.get(url).json()["attempts"]
        assert attempt["xero_invoice_id"] == bill_id


def test_invoice_never_sent_is_not_integrated(client: TestClient) -> None:
    response = client.get(STATUS_URL)

    assert response.status_code == 200
    assert response.json() == {
        "invoice_id": 73015,
        "status": "not_integrated",
        "xero_invoice_id": None,
        "attempts": [],
    }
