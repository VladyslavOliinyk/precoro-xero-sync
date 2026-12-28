from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.integrations.xero.accounting import XeroAccounting
from app.integrations.xero.schemas import ContactsPage, XeroContact
from app.models import Supplier
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.supplier_repository import SupplierRepository


@dataclass(frozen=True)
class ImportResult:
    imported: Sequence[Supplier]
    already_imported: Sequence[Supplier]
    not_found: Sequence[UUID]


@dataclass(frozen=True)
class RefreshResult:
    updated: Sequence[Supplier]
    unchanged: int


class SupplierService:
    """Brings Xero's contacts into the app as suppliers and keeps them up to date."""

    def __init__(self, session: Session, xero: XeroAccounting) -> None:
        self._session = session
        self._suppliers = SupplierRepository(session)
        self._xero = xero

    def list_contacts(self, page: int) -> tuple[ContactsPage, set[UUID]]:
        """One page of Xero's active contacts and the IDs of those already imported."""
        tenant_id = self._xero.tenant_id
        contacts = self._xero.list_active_contacts(page)
        imported = self._suppliers.get_by_contact_ids(
            tenant_id, [contact.contact_id for contact in contacts.contacts]
        )
        return contacts, {supplier.xero_contact_id for supplier in imported}

    def list_suppliers(self) -> Sequence[Supplier]:
        """Suppliers of the current organisation; available after a disconnect too."""
        connection = ConnectionRepository(self._session).get()
        return self._suppliers.list_all(connection.tenant_id) if connection else []

    def import_contacts(self, contact_ids: Sequence[UUID]) -> ImportResult:
        tenant_id = self._xero.tenant_id
        existing = self._suppliers.get_by_contact_ids(tenant_id, contact_ids)
        self._session.commit()  # don't keep a transaction open while waiting for Xero

        known = {supplier.xero_contact_id for supplier in existing}
        wanted = [cid for cid in dict.fromkeys(contact_ids) if cid not in known]
        contacts = [c for c in self._xero.get_contacts(wanted) if c.is_active]
        imported = self._suppliers.add_missing(
            [
                {"tenant_id": tenant_id, "xero_contact_id": c.contact_id, **_supplier_fields(c)}
                for c in contacts
            ]
        )
        self._session.commit()

        # Read again: a parallel import may have added some of them first.
        new_ids = {supplier.id for supplier in imported}
        stored = self._suppliers.get_by_contact_ids(tenant_id, contact_ids)
        stored_contact_ids = {supplier.xero_contact_id for supplier in stored}
        return ImportResult(
            imported=[s for s in stored if s.id in new_ids],
            already_imported=[s for s in stored if s.id not in new_ids],
            not_found=[cid for cid in wanted if cid not in stored_contact_ids],
        )

    def refresh(self) -> RefreshResult:
        """Copy the current state of every imported contact from Xero."""
        suppliers = self._suppliers.list_all(self._xero.tenant_id)
        self._session.commit()  # don't keep a transaction open while waiting for Xero

        found = self._xero.get_contacts([supplier.xero_contact_id for supplier in suppliers])
        contacts = {contact.contact_id: contact for contact in found}
        updated = []
        for supplier in suppliers:
            contact = contacts.get(supplier.xero_contact_id)
            # Archived or gone in Xero: kept, since invoices may refer to it, but inactive.
            fields = _supplier_fields(contact) if contact else {"is_active": False}
            changed = {k: v for k, v in fields.items() if getattr(supplier, k) != v}
            for name, value in changed.items():
                setattr(supplier, name, value)
            if changed:
                updated.append(supplier)
        self._session.commit()
        return RefreshResult(updated=updated, unchanged=len(suppliers) - len(updated))


def _supplier_fields(contact: XeroContact) -> dict[str, object]:
    return {
        "name": contact.name,
        "email": contact.email,
        "tax_number": contact.tax_number,
        "currency": contact.currency,
        "is_active": contact.is_active,
    }
