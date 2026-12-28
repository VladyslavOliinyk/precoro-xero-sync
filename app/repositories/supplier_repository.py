from collections.abc import Collection, Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Supplier


class SupplierRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self, tenant_id: UUID) -> Sequence[Supplier]:
        return self._session.scalars(
            select(Supplier).where(Supplier.tenant_id == tenant_id).order_by(Supplier.id)
        ).all()

    def get(self, tenant_id: UUID, supplier_id: int) -> Supplier | None:
        return self._session.scalars(
            select(Supplier).where(Supplier.tenant_id == tenant_id, Supplier.id == supplier_id)
        ).one_or_none()

    def get_by_contact_ids(
        self, tenant_id: UUID, contact_ids: Collection[UUID]
    ) -> Sequence[Supplier]:
        return self._session.scalars(
            select(Supplier)
            .where(Supplier.tenant_id == tenant_id, Supplier.xero_contact_id.in_(contact_ids))
            .order_by(Supplier.id)
        ).all()

    def add_missing(self, rows: list[dict[str, object]]) -> Sequence[Supplier]:
        """Insert suppliers and return the new ones.

        ON CONFLICT DO NOTHING: a contact imported by a parallel request is skipped, not doubled.
        """
        if not rows:
            return []
        return self._session.scalars(
            insert(Supplier)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["tenant_id", "xero_contact_id"])
            .returning(Supplier)
        ).all()
