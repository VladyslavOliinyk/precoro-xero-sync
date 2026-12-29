from fastapi import APIRouter

from app.deps import BillServiceDep
from app.errors import (
    XERO_ERRORS,
    BillConflictError,
    MissingMappingsError,
    SendInProgressError,
    TaxesNotSupportedError,
    TooManySendsError,
    error_responses,
)
from app.schemas.invoices import (
    InvoiceId,
    InvoiceIntegrationResponse,
    PrecoroInvoice,
    SendInvoiceResponse,
)

router = APIRouter(prefix="/invoices", tags=["invoices"])


@router.post(
    "/send",
    responses=error_responses(
        *XERO_ERRORS,
        MissingMappingsError,
        TaxesNotSupportedError,
        BillConflictError,
        SendInProgressError,
        TooManySendsError,
        validates_input=True,
    ),
)
def send_invoice(invoice: PrecoroInvoice, service: BillServiceDep) -> SendInvoiceResponse:
    return SendInvoiceResponse.from_attempt(service.send(invoice))


@router.get("/{invoice_id}/integration", responses=error_responses(validates_input=True))
def get_integration(invoice_id: InvoiceId, service: BillServiceDep) -> InvoiceIntegrationResponse:
    integration, attempts = service.get_history(invoice_id)
    return InvoiceIntegrationResponse.build(invoice_id, integration, attempts)
