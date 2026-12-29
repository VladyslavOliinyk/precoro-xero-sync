"""Sending a Precoro invoice to Xero: checks, creating the bill once, recording the result."""

import json
import time
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.integrations.xero.accounting import XeroAccounting
from app.integrations.xero.client import API_URL, XeroClient
from app.integrations.xero.token_store import TokenStore
from app.models import (
    AttemptAction,
    AttemptOutcome,
    CustomFieldOption,
    IntegrationAttempt,
    IntegrationStatus,
    InvoiceIntegration,
    Supplier,
    XeroConnection,
)
from app.schemas.invoices import PrecoroInvoice
from app.services.bill_service import BillService
from tests.helpers import FakeClock

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
INVOICE_ID = 73015
INVOICE_URL = "https://precoro.example/invoices/73015"
INVOICES_URL = f"{API_URL}/Invoices"
NO_BILLS: dict[str, Any] = {"Invoices": []}


def _bill(invoice_id: str, total: float = 1287.50, url: str | None = INVOICE_URL) -> Any:
    bill = {"InvoiceID": invoice_id, "Status": "AUTHORISED", "Total": total}
    return {**bill, "Url": url} if url else bill


def _saved(invoice_id: str, total: float = 1287.50) -> httpx.Response:
    return httpx.Response(200, json={"Invoices": [_bill(invoice_id, total)]})


def _sent_body(route: respx.Route) -> Any:
    return json.loads(route.calls.last.request.content)


def _integration(session: Session) -> InvoiceIntegration:
    session.expire_all()
    return session.get_one(InvoiceIntegration, INVOICE_ID)


def _attempts(session: Session) -> Sequence[IntegrationAttempt]:
    return session.scalars(select(IntegrationAttempt)).all()


def test_valid_invoice_becomes_an_approved_bill_linked_to_it(
    client: TestClient,
    session: Session,
    invoice: dict[str, Any],
    supplier: Supplier,
    options: list[CustomFieldOption],
    respx_mock: respx.MockRouter,
) -> None:
    bill_id = str(uuid4())
    search = respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    create = respx_mock.post(INVOICES_URL).mock(return_value=_saved(bill_id))

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "create"
    assert body["xero_invoice_id"] == bill_id
    assert body["warnings"] == []

    office, printing = (str(option.xero_account_id) for option in options)
    assert _sent_body(create) == {
        "Type": "ACCPAY",
        "Status": "AUTHORISED",
        "LineAmountTypes": "NoTax",
        "Contact": {"ContactID": str(supplier.xero_contact_id)},
        "InvoiceNumber": "PD-88213",
        "CurrencyCode": "USD",
        "Date": "2026-12-01",
        "DueDate": "2026-12-31",
        "Url": "https://precoro.example/invoices/73015",
        "LineItems": [
            {
                "Description": "Ergonomic office chair\nModel K2, black",
                "Quantity": "5",
                "UnitAmount": "189.90",
                "AccountID": office,
            },
            {
                "Description": "Printer paper A4\nBox of 5 reams",
                "Quantity": "8",
                "UnitAmount": "32.25",
                "AccountID": printing,
            },
            {
                "Description": "Delivery and assembly",
                "Quantity": "2.5",
                "UnitAmount": "32.00",
                "AccountID": office,
            },
        ],
    }
    # Voided bills are included: ours must be recognised, not created again.
    query = search.calls.last.request.url.params
    assert query["where"] == 'Type=="ACCPAY" AND InvoiceNumber=="PD-88213"'
    assert query["Statuses"] == "DRAFT,SUBMITTED,AUTHORISED,PAID,VOIDED,DELETED"
    assert query["ContactIDs"] == str(supplier.xero_contact_id)
    assert create.calls.last.request.url.params["unitdp"] == "4"  # else prices are rounded to 2

    (attempt,) = _attempts(session)
    assert create.calls.last.request.headers["Idempotency-Key"] == str(attempt.id)
    assert attempt.outcome is AttemptOutcome.SUCCESS
    integration = _integration(session)
    assert integration.status is IntegrationStatus.INTEGRATED
    assert str(integration.xero_invoice_id) == bill_id


def test_missing_supplier_and_accounts_are_all_named_and_nothing_is_sent(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    # No Xero route is mocked: any call to Xero would fail the test.
    invoice["supplier_id"] = 999
    invoice["items"][1]["custom_fields"][0]["option_id"] = 888
    invoice["items"][2]["custom_fields"] = []

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "missing_mappings"
    assert error["details"] == [
        "supplier 999 is not imported",
        "line 502 (Printer paper A4): option 888 of field 12 is not imported",
        "line 503 (Delivery and assembly): no option of field 12 is chosen",
    ]
    assert _integration(session).status is IntegrationStatus.FAILED
    assert _attempts(session)[0].request_payload is None


def test_supplier_and_account_of_another_organisation_are_not_used(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    # Imported while another organisation was connected: their Xero IDs mean nothing here.
    supplier = Supplier(tenant_id=uuid4(), xero_contact_id=uuid4(), name="Theirs")
    option = CustomFieldOption(
        custom_field_id=12, tenant_id=supplier.tenant_id, xero_account_id=uuid4(), name="Theirs"
    )
    session.add_all([supplier, option])
    session.commit()
    invoice["supplier_id"] = supplier.id
    invoice["items"][0]["custom_fields"][0]["option_id"] = option.id

    error = client.post("/invoices/send", json=invoice).json()["error"]

    assert error["code"] == "missing_mappings"
    assert error["details"] == [
        f"supplier {supplier.id} is not imported",
        f"line 501 (Ergonomic office chair): option {option.id} of field 12 is not imported",
    ]
    assert option.id not in [o["id"] for o in client.get("/custom-fields/12/options").json()]


def test_invoice_with_taxes_is_refused_and_nothing_is_sent(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    # No Xero route is mocked: any call to Xero would fail the test.
    invoice.update(tax_sum="257.50", sum="1545.00")

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "taxes_not_supported"
    assert "257.50" in error["message"]
    assert _integration(session).status is IntegrationStatus.FAILED
    attempt = _attempts(session)[0]
    assert attempt.outcome is AttemptOutcome.FAILED
    assert attempt.messages == [error["message"]]
    assert attempt.request_payload is None


def test_archived_supplier_and_account_are_refused(
    client: TestClient,
    session: Session,
    invoice: dict[str, Any],
    supplier: Supplier,
    options: list[CustomFieldOption],
    respx_mock: respx.MockRouter,
) -> None:
    supplier.is_active = options[1].is_active = False
    session.commit()

    error = client.post("/invoices/send", json=invoice).json()["error"]

    assert error["code"] == "missing_mappings"
    supplier_problem, account_problem = error["details"]
    assert "archived in Xero" in supplier_problem
    assert "line 502" in account_problem
    (attempt,) = _attempts(session)
    assert attempt.outcome is AttemptOutcome.FAILED
    assert attempt.request_payload is None


def test_refused_bill_is_recorded_and_can_be_sent_again(
    client: TestClient,
    session: Session,
    clock: FakeClock,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
) -> None:
    bill_id = str(uuid4())
    message = "Account code 'NOPE' is not a valid code for this document."
    refusal = {
        "ErrorNumber": 10,
        "Type": "ValidationException",
        "Message": "A validation exception occurred",
        "Elements": [{"ValidationErrors": [{"Message": message}]}],
    }
    respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    create = respx_mock.post(INVOICES_URL).mock(
        side_effect=[httpx.Response(400, json=refusal), _saved(bill_id)]
    )

    refused = client.post("/invoices/send", json=invoice)

    assert refused.status_code == 422
    assert refused.json()["error"]["details"] == [message]
    (failed,) = _attempts(session)
    assert failed.outcome is AttemptOutcome.FAILED
    assert failed.messages == [message]
    assert failed.xero_response == refusal
    assert _integration(session).status is IntegrationStatus.FAILED

    clock.advance(timedelta(minutes=1))
    assert client.post("/invoices/send", json=invoice).status_code == 200

    state = client.get(f"/invoices/{INVOICE_ID}/integration").json()
    assert (state["status"], state["xero_invoice_id"]) == ("integrated", bill_id)
    assert [a["outcome"] for a in state["attempts"]] == ["success", "failed"]
    keys = {call.request.headers["Idempotency-Key"] for call in create.calls}
    assert len(keys) == 2  # a new attempt never gets the cached answer of the old one


def test_bill_created_by_a_failed_send_is_found_and_updated_not_doubled(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    # Xero created the bill, but answered with an error, so the app never got its ID.
    bill_id = str(uuid4())
    search = respx_mock.get(INVOICES_URL)
    save = respx_mock.post(INVOICES_URL)
    search.respond(json=NO_BILLS)
    save.respond(500)
    assert client.post("/invoices/send", json=invoice).status_code == 502
    assert "may have been saved" in _attempts(session)[0].messages[-1]

    search.respond(json={"Invoices": [_bill(bill_id)]})
    save.mock(return_value=_saved(bill_id))
    body = client.post("/invoices/send", json=invoice).json()

    assert (body["action"], body["xero_invoice_id"]) == ("update", bill_id)
    assert _sent_body(save)["InvoiceID"] == bill_id


def test_send_after_a_crash_finds_the_bill_and_updates_it(
    app: FastAPI,
    client: TestClient,
    session: Session,
    tokens: TokenStore,
    clock: FakeClock,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
) -> None:
    class Crash(BaseException):
        """Not an Exception, so the app can't record a failure, as if the process had died."""

    def crash(_: httpx.Request) -> httpx.Response:
        raise Crash

    bill_id = str(uuid4())
    search = respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    save = respx_mock.post(INVOICES_URL).mock(side_effect=crash)
    xero = XeroClient(app.state.http, tokens, max_retries=0, max_retry_wait=0, sleep=time.sleep)
    service = BillService(session, app.state.lock_engine, XeroAccounting(xero), clock)
    with pytest.raises(Crash):
        service.send(PrecoroInvoice.model_validate(invoice))
    session.rollback()  # a dead process loses everything it hasn't committed
    (interrupted,) = _attempts(session)
    assert interrupted.outcome is AttemptOutcome.PENDING
    assert interrupted.request_payload is not None  # tells the next send what to search for

    # Xero did create the bill before the crash.
    search.respond(json={"Invoices": [_bill(bill_id)]})
    save.mock(side_effect=None, return_value=_saved(bill_id))
    clock.advance(timedelta(minutes=10))
    body = client.post("/invoices/send", json=invoice).json()

    assert (body["action"], body["xero_invoice_id"]) == ("update", bill_id)
    assert _sent_body(save)["InvoiceID"] == bill_id
    state = client.get(f"/invoices/{INVOICE_ID}/integration").json()
    assert (state["status"], state["xero_invoice_id"]) == ("integrated", bill_id)
    # The interrupted attempt stays pending: how it ended is unknown.
    assert [a["outcome"] for a in state["attempts"]] == ["success", "pending"]


def test_bill_voided_before_the_app_learned_its_id_is_not_created_again(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    # Xero created the bill but answered with an error; then the accountant voided it.
    bill_id = str(uuid4())
    voided = {"Invoices": [{**_bill(bill_id), "Status": "VOIDED"}]}
    search = respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    save = respx_mock.post(INVOICES_URL).respond(500)
    client.post("/invoices/send", json=invoice)
    search.respond(json=voided)
    respx_mock.get(f"{INVOICES_URL}/{bill_id}").respond(json=voided)
    refusal = json.loads((FIXTURES / "xero_voided_bill_refusal.json").read_text("utf-8"))
    save.respond(400, json=refusal)

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 422
    assert "was voided in Xero" in response.json()["error"]["details"][0]
    assert _sent_body(save)["InvoiceID"] == bill_id  # an update, which Xero refuses
    integration = _integration(session)
    assert integration.status is IntegrationStatus.FAILED
    assert str(integration.xero_invoice_id) == bill_id


def test_quotes_in_the_number_do_not_break_the_search(
    client: TestClient, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    invoice["invoice_number"] = 'PD "A"'
    search = respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    respx_mock.post(INVOICES_URL).mock(return_value=_saved(str(uuid4())))

    assert client.post("/invoices/send", json=invoice).status_code == 200

    where = search.calls.last.request.url.params["where"]
    assert where == 'Type=="ACCPAY" AND InvoiceNumber=="PD ""A"""'


def test_voided_bill_of_someone_else_does_not_block_a_new_one(
    client: TestClient, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    foreign = {**_bill(str(uuid4()), url=None), "Status": "VOIDED"}
    respx_mock.get(INVOICES_URL).respond(json={"Invoices": [foreign]})
    save = respx_mock.post(INVOICES_URL).mock(return_value=_saved(str(uuid4())))

    assert client.post("/invoices/send", json=invoice).json()["action"] == "create"
    assert "InvoiceID" not in _sent_body(save)


@pytest.mark.parametrize(
    ("urls", "reason"),
    [
        ([None], "entered by hand"),
        (["https://precoro.example/invoices/1"], "entered by hand"),
        ([INVOICE_URL, INVOICE_URL], "several of them link to this invoice"),
    ],
)
def test_unclear_bills_are_listed_and_left_alone(
    client: TestClient,
    session: Session,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
    urls: list[str | None],
    reason: str,
) -> None:
    # POST isn't mocked: neither an update nor a new bill may be sent.
    bills = [_bill(str(uuid4()), url=url) for url in urls]
    respx_mock.get(INVOICES_URL).respond(json={"Invoices": bills})

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 409
    error = response.json()["error"]
    assert reason in error["message"]
    assert all(b["InvoiceID"] in line for b, line in zip(bills, error["details"], strict=True))
    assert _integration(session).status is IntegrationStatus.FAILED


def test_different_total_is_a_warning(
    client: TestClient, session: Session, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    respx_mock.post(INVOICES_URL).mock(return_value=_saved(str(uuid4()), total=1287.49))

    body = client.post("/invoices/send", json=invoice).json()

    assert _integration(session).status is IntegrationStatus.INTEGRATED
    assert body["warnings"] == ["Xero's total 1287.49 differs from Precoro's sum 1287.50"]
    assert _attempts(session)[0].messages == body["warnings"]


def test_invoice_being_sent_is_not_sent_in_parallel(
    client: TestClient, engine: Engine, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    with engine.connect() as other_request:
        other_request.execute(select(func.pg_advisory_xact_lock(INVOICE_ID)))
        response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "send_in_progress"


def test_send_after_a_disconnect_says_the_app_is_not_connected(
    client: TestClient,
    session: Session,
    connected: XeroConnection,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.delete(url__regex=r".*/connections/.*").respond(204)
    client.delete("/connection")

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_connected"
    (attempt,) = _attempts(session)
    assert (attempt.action, attempt.outcome) == (AttemptAction.CREATE, AttemptOutcome.FAILED)


@pytest.mark.parametrize("corrected", ["number", "supplier"])
def test_invoice_corrected_after_an_unknown_result_is_not_doubled(
    client: TestClient,
    session: Session,
    invoice: dict[str, Any],
    supplier: Supplier,
    respx_mock: respx.MockRouter,
    corrected: str,
) -> None:
    # Xero has the bill under the old number and supplier, but answered with an error.
    bill_id = str(uuid4())
    old_contact = str(supplier.xero_contact_id)

    def search(request: httpx.Request) -> httpx.Response:
        query = request.url.params
        created = save.call_count > 0
        matches = '"PD-88213"' in query["where"] and query["ContactIDs"] == old_contact
        return httpx.Response(
            200, json={"Invoices": [_bill(bill_id)] if created and matches else []}
        )

    respx_mock.get(INVOICES_URL).mock(side_effect=search)
    save = respx_mock.post(INVOICES_URL).respond(500)
    client.post("/invoices/send", json=invoice)

    if corrected == "number":
        invoice["invoice_number"] = "PD-88214"
    else:
        other = Supplier(tenant_id=supplier.tenant_id, xero_contact_id=uuid4(), name="Other")
        session.add(other)
        session.commit()
        invoice["supplier_id"] = other.id
    save.mock(return_value=_saved(bill_id))
    body = client.post("/invoices/send", json=invoice).json()

    assert (body["action"], body["xero_invoice_id"]) == ("update", bill_id)
    assert _sent_body(save)["InvoiceID"] == bill_id


def test_invoice_stays_locked_while_xero_is_working(
    client: TestClient, engine: Engine, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    lock_was_free = []

    def save(_: httpx.Request) -> httpx.Response:
        with engine.connect() as other_request:
            lock = select(func.pg_try_advisory_xact_lock(INVOICE_ID))
            lock_was_free.append(other_request.scalar(lock))
        return _saved(str(uuid4()))

    respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    respx_mock.post(INVOICES_URL).mock(side_effect=save)

    assert client.post("/invoices/send", json=invoice).status_code == 200
    assert lock_was_free == [False]


def test_sends_above_the_limit_are_refused_at_once(
    app: FastAPI, client: TestClient, invoice: dict[str, Any], respx_mock: respx.MockRouter
) -> None:
    limit = app.state.settings.max_concurrent_sends
    sends_in_progress = [app.state.lock_engine.connect() for _ in range(limit)]
    try:
        response = client.post("/invoices/send", json=invoice)
    finally:
        for connection in sends_in_progress:
            connection.close()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "too_many_sends"


@pytest.mark.parametrize("answer", ["<html>not JSON</html>", '{"unexpected": true}'])
def test_unexpected_answer_is_recorded_as_a_failure(
    app: FastAPI,
    session: Session,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
    answer: str,
) -> None:
    respx_mock.get(INVOICES_URL).respond(json=NO_BILLS)
    respx_mock.post(INVOICES_URL).respond(200, text=answer)

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/invoices/send", json=invoice).status_code >= 500

    assert _integration(session).status is IntegrationStatus.FAILED
    assert "may have been saved" in _attempts(session)[0].messages[-1]


def test_send_before_the_first_connection_is_recorded(client: TestClient, session: Session) -> None:
    item = {"id": 1, "name": "Chair", "quantity": "1", "price": "10"}
    invoice = {
        "entity_type": "invoice",
        "id": INVOICE_ID,
        "idn": "INV-1",
        "supplier_id": 1,
        "currency": "USD",
        "issue_date": "2026-12-01",
        "due_date": "2026-12-31",
        "sum": "10",
        "items": [item],
    }

    assert client.post("/invoices/send", json=invoice).status_code == 409

    assert _integration(session).status is IntegrationStatus.FAILED
    assert "not connected" in _attempts(session)[0].messages[0]


def test_bill_in_another_organisation_is_not_touched(
    client: TestClient,
    session: Session,
    connected: XeroConnection,
    invoice: dict[str, Any],
    respx_mock: respx.MockRouter,
) -> None:
    bill_id = uuid4()
    session.add(
        InvoiceIntegration(
            precoro_invoice_id=INVOICE_ID,
            tenant_id=uuid4(),
            status=IntegrationStatus.INTEGRATED,
            xero_invoice_id=bill_id,
        )
    )
    session.commit()

    response = client.post("/invoices/send", json=invoice)

    assert response.status_code == 409
    assert "another Xero organisation" in response.json()["error"]["message"]
    assert _integration(session).xero_invoice_id == bill_id  # the link is kept
