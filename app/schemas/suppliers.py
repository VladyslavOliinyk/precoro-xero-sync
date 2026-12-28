from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ContactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    contact_id: UUID
    name: str
    email: str | None
    tax_number: str | None
    currency: str | None
    # A hint only: Xero sets it once the contact has a bill, so new suppliers don't have it.
    is_supplier: bool
    already_imported: bool = False


class ContactsResponse(BaseModel):
    items: list[ContactResponse]
    page: int
    page_count: int
    total: int


class SupplierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    xero_contact_id: UUID
    name: str
    email: str | None
    tax_number: str | None
    currency: str | None
    is_active: bool


class ImportSuppliersRequest(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=100)


class ImportSuppliersResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    imported: list[SupplierResponse]
    already_imported: list[SupplierResponse]
    # Unknown to Xero or archived there.
    not_found: list[UUID]


class RefreshSuppliersResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    updated: list[SupplierResponse]
    unchanged: int
