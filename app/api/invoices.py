from fastapi import APIRouter

from app.deps import BillServiceDep
from app.errors import (
    XERO_ERRORS,
    BillConflictError,
    MissingMappingsError,
    SendInProgressError,
    error_responses,
)
from app.schemas.invoices import PrecoroInvoice, SendInvoiceResponse

router = APIRouter(prefix="/invoices", tags=["invoices"])


@router.post(
    "/send",
    responses=error_responses(
        *XERO_ERRORS,
        MissingMappingsError,
        BillConflictError,
        SendInProgressError,
        validates_input=True,
    ),
)
def send_invoice(invoice: PrecoroInvoice, service: BillServiceDep) -> SendInvoiceResponse:
    return SendInvoiceResponse.from_attempt(service.send(invoice))
