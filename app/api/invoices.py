from fastapi import APIRouter

from app.deps import BillServiceDep
from app.schemas.invoices import PrecoroInvoice, SendInvoiceResponse

router = APIRouter(prefix="/invoices", tags=["invoices"])


@router.post("/send")
def send_invoice(invoice: PrecoroInvoice, service: BillServiceDep) -> SendInvoiceResponse:
    return SendInvoiceResponse.from_attempt(service.send(invoice))
