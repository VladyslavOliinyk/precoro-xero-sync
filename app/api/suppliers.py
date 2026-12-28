from typing import Annotated

from fastapi import APIRouter, Query

from app.deps import SupplierServiceDep
from app.schemas.suppliers import (
    ContactResponse,
    ContactsResponse,
    ImportSuppliersRequest,
    ImportSuppliersResponse,
    RefreshSuppliersResponse,
    SupplierResponse,
)

router = APIRouter(tags=["suppliers"])


@router.get("/xero/contacts")
def list_contacts(
    service: SupplierServiceDep, page: Annotated[int, Query(ge=1)] = 1
) -> ContactsResponse:
    contacts, imported_ids = service.list_contacts(page)
    items = [ContactResponse.model_validate(contact) for contact in contacts.contacts]
    for item in items:
        item.already_imported = item.contact_id in imported_ids
    return ContactsResponse(
        items=items,
        page=contacts.pagination.page,
        page_count=contacts.pagination.page_count,
        total=contacts.pagination.item_count,
    )


@router.get("/suppliers")
def list_suppliers(service: SupplierServiceDep) -> list[SupplierResponse]:
    return [SupplierResponse.model_validate(supplier) for supplier in service.list_suppliers()]


@router.post("/suppliers/import")
def import_suppliers(
    body: ImportSuppliersRequest, service: SupplierServiceDep
) -> ImportSuppliersResponse:
    return ImportSuppliersResponse.model_validate(service.import_contacts(body.contact_ids))


@router.post("/suppliers/refresh")
def refresh_suppliers(service: SupplierServiceDep) -> RefreshSuppliersResponse:
    return RefreshSuppliersResponse.model_validate(service.refresh())
