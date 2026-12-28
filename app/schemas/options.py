from uuid import UUID

from pydantic import BaseModel, ConfigDict


class OptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    custom_field_id: int
    xero_account_id: UUID
    code: str | None
    name: str
    is_active: bool


class ImportOptionsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    created: list[OptionResponse]
    # Renamed, recoded, or (de)activated because of a change in Xero.
    updated: list[OptionResponse]
    unchanged: int
