from fastapi import APIRouter

from app.deps import AccountServiceDep
from app.errors import XERO_ERRORS, error_responses
from app.models import CHART_OF_ACCOUNTS_FIELD_ID
from app.schemas.options import ImportOptionsResponse, OptionResponse

router = APIRouter(
    prefix=f"/custom-fields/{CHART_OF_ACCOUNTS_FIELD_ID}/options", tags=["chart of accounts"]
)


@router.get("")
def list_options(service: AccountServiceDep) -> list[OptionResponse]:
    return [OptionResponse.model_validate(option) for option in service.list_options()]


@router.post("/import", responses=error_responses(*XERO_ERRORS))
def import_options(service: AccountServiceDep) -> ImportOptionsResponse:
    return ImportOptionsResponse.model_validate(service.import_options())
