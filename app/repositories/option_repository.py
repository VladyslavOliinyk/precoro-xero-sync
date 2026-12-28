from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import CustomFieldOption


class OptionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self, tenant_id: UUID, custom_field_id: int) -> Sequence[CustomFieldOption]:
        return self._session.scalars(
            select(CustomFieldOption)
            .where(
                CustomFieldOption.tenant_id == tenant_id,
                CustomFieldOption.custom_field_id == custom_field_id,
            )
            .order_by(CustomFieldOption.id)
        ).all()

    def add_missing(self, rows: list[dict[str, object]]) -> Sequence[CustomFieldOption]:
        """Insert options and return the new ones; one added by a parallel import is skipped."""
        if not rows:
            return []
        return self._session.scalars(
            insert(CustomFieldOption)
            .values(rows)
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "custom_field_id", "xero_account_id"]
            )
            .returning(CustomFieldOption)
        ).all()
