from fastapi import APIRouter

from app.deps import ConnectionServiceDep
from app.schemas.connection import ConnectionResponse

router = APIRouter(prefix="/connection", tags=["connection"])


@router.get("")
def get_connection(service: ConnectionServiceDep) -> ConnectionResponse:
    return ConnectionResponse.from_model(service.get())


@router.delete("")
def delete_connection(service: ConnectionServiceDep) -> ConnectionResponse:
    warning = service.disconnect()
    response = ConnectionResponse.from_model(service.get())
    response.warning = warning
    return response
