from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.clock import Clock
from app.errors import (
    AppError,
    BillConflictError,
    MissingMappingsError,
    SendInProgressError,
    TaxesNotSupportedError,
    XeroRejectedError,
    XeroUnavailableError,
)
from app.integrations.xero.accounting import XeroAccounting
from app.integrations.xero.mappers import bill_key, bill_url, to_bill, with_bill_id
from app.integrations.xero.schemas import XeroInvoice
from app.models import (
    CHART_OF_ACCOUNTS_FIELD_ID,
    AttemptAction,
    AttemptOutcome,
    CustomFieldOption,
    IntegrationAttempt,
    IntegrationStatus,
    InvoiceIntegration,
)
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.invoice_repository import InvoiceRepository, invoice_lock
from app.repositories.option_repository import OptionRepository
from app.repositories.supplier_repository import SupplierRepository
from app.schemas.invoices import PrecoroInvoice, PrecoroItem


class BillService:
    """Sends a Precoro invoice to Xero as a bill and records every attempt.

    The attempt is committed as pending before Xero is called and finished after, so a crash
    in between leaves a trace. The next send then finds the bill in Xero by what was sent.
    """

    def __init__(
        self,
        session: Session,
        lock_engine: Engine,
        xero: XeroAccounting,
        clock: Clock,
    ) -> None:
        self._session = session
        self._lock_engine = lock_engine
        self._xero = xero
        self._clock = clock
        self._invoices = InvoiceRepository(session)

    def send(self, invoice: PrecoroInvoice) -> IntegrationAttempt:
        """Create the invoice's bill in Xero, or update it if there is one already.

        Three commits: the pending attempt, the payload just before the call to Xero,
        and the result. Each is what the next send relies on if the app stops right after it.
        """
        with invoice_lock(self._lock_engine, invoice.id) as acquired:
            if not acquired:
                raise SendInProgressError(f"Invoice {invoice.id} is being sent right now")
            integration, attempt = self._start(invoice)
            try:
                payload = self._build_payload(invoice, integration)
                bill = self._deliver(invoice, payload, integration, attempt)
            except Exception as exc:  # any failure must leave a reason in the history
                self._finish_failed(integration, attempt, exc)
                raise
            self._finish_sent(integration, attempt, bill)
            return attempt

    def get_history(
        self, invoice_id: int
    ) -> tuple[InvoiceIntegration | None, Sequence[IntegrationAttempt]]:
        """The invoice's current state (None if it was never sent) and its attempts."""
        return self._invoices.get(invoice_id), self._invoices.list_attempts(invoice_id)

    def _start(self, invoice: PrecoroInvoice) -> tuple[InvoiceIntegration, IntegrationAttempt]:
        integration = self._invoices.get(invoice.id)
        if integration is None:
            integration = InvoiceIntegration(precoro_invoice_id=invoice.id)
        if integration.xero_invoice_id is None:
            connection = ConnectionRepository(self._session).get()
            integration.tenant_id = connection.tenant_id if connection else None
        integration.status = IntegrationStatus.PENDING
        self._invoices.add(integration)

        linked = integration.xero_invoice_id is not None
        attempt = IntegrationAttempt(
            id=uuid4(),
            precoro_invoice_id=invoice.id,
            action=AttemptAction.UPDATE if linked else AttemptAction.CREATE,
            outcome=AttemptOutcome.PENDING,
            xero_invoice_id=integration.xero_invoice_id,
            expected_total=invoice.sum,
            created_at=self._clock.now(),
        )
        self._invoices.add(attempt)
        # Commit 1: from here on the attempt is in the history, whatever happens next.
        self._session.commit()
        return integration, attempt

    def _build_payload(
        self, invoice: PrecoroInvoice, integration: InvoiceIntegration
    ) -> dict[str, Any]:
        """Translate Precoro's IDs into Xero's, or report everything that is missing at once."""
        tenant_id = self._xero.get_tenant_id()
        if integration.tenant_id != tenant_id:
            raise BillConflictError(
                f"Invoice {invoice.id} is linked to a bill in another Xero organisation"
            )
        if invoice.tax_sum:  # an approved bill without the tax would be underpaid
            raise TaxesNotSupportedError(invoice.tax_sum)
        problems: list[str] = []

        supplier = SupplierRepository(self._session).get(tenant_id, invoice.supplier_id)
        if supplier is None:
            problems.append(f"supplier {invoice.supplier_id} is not imported")
        elif not supplier.is_active:
            problems.append(f"supplier {supplier.id} ({supplier.name}) is archived in Xero")

        account_ids, line_problems = self._find_accounts(tenant_id, invoice.items)
        problems += line_problems
        if supplier is None or problems:  # the None check is for mypy
            raise MissingMappingsError(problems)
        return to_bill(invoice, supplier.xero_contact_id, account_ids)

    def _find_accounts(
        self, tenant_id: UUID, items: Sequence[PrecoroItem]
    ) -> tuple[list[UUID], list[str]]:
        """Xero's account for each line, and what is wrong with the lines that have none."""
        options = {
            option.id: option
            for option in OptionRepository(self._session).list_all(
                tenant_id, CHART_OF_ACCOUNTS_FIELD_ID
            )
        }
        account_ids: list[UUID] = []
        problems: list[str] = []
        for item in items:
            option_id = item.option_id(CHART_OF_ACCOUNTS_FIELD_ID)
            option = options.get(option_id) if option_id is not None else None
            if option is not None and option.is_active:
                account_ids.append(option.xero_account_id)
            else:
                problem = _option_problem(option_id, option)
                problems.append(f"line {item.id} ({item.name}): {problem}")
        return account_ids, problems

    def _deliver(
        self,
        invoice: PrecoroInvoice,
        payload: dict[str, Any],
        integration: InvoiceIntegration,
        attempt: IntegrationAttempt,
    ) -> XeroInvoice:
        if integration.xero_invoice_id is None:
            bill_id = self._find_bill(invoice.id, payload)
            if bill_id is not None:
                attempt.action = AttemptAction.UPDATE
                attempt.xero_invoice_id = integration.xero_invoice_id = bill_id
        if integration.xero_invoice_id is not None:
            payload = with_bill_id(payload, integration.xero_invoice_id)
        attempt.request_payload = payload
        # Commit 2: a saved payload means that Xero may have the bill, and tells the next send
        # what to search for. After the call it would be too late: a crash would lose it.
        self._session.commit()
        try:
            # One key per attempt: its retries repeat the key, so they can't create a second
            # bill. A new send needs a new key, or Xero could return its cached old answer.
            return self._xero.save_bill(payload, idempotency_key=str(attempt.id))
        except XeroRejectedError as refusal:
            if integration.xero_invoice_id is None:
                raise
            raise self._explain_refusal(integration.xero_invoice_id, refusal) from refusal

    def _explain_refusal(self, bill_id: UUID, refusal: XeroRejectedError) -> XeroRejectedError:
        """Add the reason to Xero's messages if the bill was voided or paid in Xero.

        Checked only after a refusal: Xero does accept some changes to a paid bill, so it is
        for Xero to decide, and a normal update needs no extra request.
        """
        try:
            bill = self._xero.get_bill(bill_id)
        except AppError:
            return refusal  # the original refusal matters more than the failed lookup
        if bill.is_cancelled:
            reason = (
                f"Bill {bill_id} was {bill.status.lower()} in Xero and can't be updated. "
                "No new bill was created: if the invoice still has to be paid, "
                "add a bill in Xero by hand"
            )
        elif bill.has_payments:
            reason = (
                f"Bill {bill_id} already has payments or credits in Xero, "
                "which limits what can be changed"
            )
        else:
            return refusal
        return XeroRejectedError([reason, *refusal.messages], refusal.response_body)

    def _find_bill(self, invoice_id: int, payload: dict[str, Any]) -> UUID | None:
        """The bill an earlier send may have created without the app learning about it.

        Searched by what the earlier attempts sent as well: the invoice's number or supplier
        may have been corrected since. The bill is ours only if its Url is one we sent. Another
        bill with the same number and supplier may be the accountant's: neither overwritten nor
        doubled, the user decides. Cancelled bills of others don't matter.
        """
        attempts = self._invoices.list_attempts(invoice_id)
        payloads = [payload, *(a.request_payload for a in attempts if a.request_payload)]
        self._session.commit()  # don't keep a transaction open while waiting for Xero

        found = self._search_bills(payloads)
        our_urls = {url for p in payloads if (url := bill_url(p))}
        ours = [bill for bill in found if bill.url in our_urls]
        live = [bill for bill in found if not bill.is_cancelled]
        our_live = [bill for bill in ours if not bill.is_cancelled]
        if len(our_live) == 1:
            return our_live[0].invoice_id
        if ours and not our_live:
            # Voided in Xero before the app learned its ID. It is linked like any other bill:
            # Xero refuses the update and the user learns why, instead of getting a second bill.
            return ours[0].invoice_id
        if not live:
            return None
        raise _unclear_bills_error(payloads, live, several_are_ours=bool(our_live))

    def _search_bills(self, payloads: Sequence[dict[str, Any]]) -> list[XeroInvoice]:
        """Xero's bills with the number and supplier of any of the payloads, each bill once."""
        keys = dict.fromkeys(bill_key(p) for p in payloads)  # unique, in order
        found: dict[UUID, XeroInvoice] = {}
        for number, contact_id in keys:
            for bill in self._xero.find_bills(number, contact_id):
                found[bill.invoice_id] = bill
        return list(found.values())

    def _finish_sent(
        self, integration: InvoiceIntegration, attempt: IntegrationAttempt, bill: XeroInvoice
    ) -> None:
        integration.status = IntegrationStatus.INTEGRATED
        integration.xero_invoice_id = attempt.xero_invoice_id = bill.invoice_id
        attempt.outcome = AttemptOutcome.SUCCESS
        attempt.xero_total = bill.total
        if bill.total != attempt.expected_total:
            attempt.messages = [
                f"Xero's total {bill.total} differs from Precoro's sum {attempt.expected_total}"
            ]
        self._finish(attempt)

    def _finish_failed(
        self, integration: InvoiceIntegration, attempt: IntegrationAttempt, error: Exception
    ) -> None:
        # Forget half-made changes; the link to the bill stays. The attempt is read again from
        # the database, so it has a request_payload only if the call to Xero was about to start.
        self._session.rollback()
        messages = _failure_messages(error)
        outcome_known = isinstance(error, AppError) and not isinstance(error, XeroUnavailableError)
        if attempt.request_payload and not outcome_known:
            messages.append(
                "The bill may have been saved in Xero; send the invoice again to find and update it"
            )

        integration.status = IntegrationStatus.FAILED
        attempt.outcome = AttemptOutcome.FAILED
        attempt.messages = messages
        if isinstance(error, XeroRejectedError):
            attempt.xero_response = error.response_body
        self._finish(attempt)

    def _finish(self, attempt: IntegrationAttempt) -> None:
        attempt.finished_at = self._clock.now()
        self._session.commit()  # commit 3: the result


def _failure_messages(error: Exception) -> list[str]:
    if isinstance(error, XeroRejectedError):
        return list(error.messages)
    if isinstance(error, AppError):
        return [error.message, *(d for d in error.details if isinstance(d, str))]
    return ["Unexpected error in the app, see its log"]


def _option_problem(option_id: int | None, option: CustomFieldOption | None) -> str:
    field = CHART_OF_ACCOUNTS_FIELD_ID
    if option_id is None:
        return f"no option of field {field} is chosen"
    if option is None:
        return f"option {option_id} of field {field} is not imported"
    return (
        f"option {option_id} of field {field} ({option.name})"
        " is no longer an active expense account in Xero"
    )


def _unclear_bills_error(
    payloads: Sequence[dict[str, Any]], bills: Sequence[XeroInvoice], *, several_are_ours: bool
) -> BillConflictError:
    numbers = ", ".join(dict.fromkeys(bill_key(p)[0] for p in payloads))  # unique, in order
    reason = (
        "several of them link to this invoice"
        if several_are_ours
        else "none of them links to this invoice, so they may have been entered by hand"
    )
    return BillConflictError(
        f"Xero already has bills with number {numbers} for this supplier, and {reason}. "
        "Void the extra bill or change its number in Xero, then send the invoice again",
        details=[f"bill {b.invoice_id}: {b.status}, total {b.total}, url {b.url}" for b in bills],
    )
