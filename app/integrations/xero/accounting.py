"""The Accounting API endpoints the app uses, returning typed data."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.integrations.xero.client import XeroClient
from app.integrations.xero.schemas import (
    AccountsResponse,
    ContactsPage,
    InvoicesResponse,
    XeroAccount,
    XeroContact,
    XeroInvoice,
)

CONTACTS_PAGE_SIZE = 100
# Every status except VOIDED and DELETED.
LIVE_BILL_STATUSES = "DRAFT,SUBMITTED,AUTHORISED,PAID"


class XeroAccounting:
    def __init__(self, client: XeroClient) -> None:
        self._client = client

    @property
    def tenant_id(self) -> UUID:
        """The connected organisation; raises NotConnectedError if there is none."""
        return self._client.tenant_id

    def list_active_contacts(self, page: int) -> ContactsPage:
        body = self._client.get(
            "Contacts",
            {
                "page": page,
                "pageSize": CONTACTS_PAGE_SIZE,
                "where": 'ContactStatus=="ACTIVE"',
                "order": "Name",
            },
        )
        return ContactsPage.model_validate(body)

    def get_contacts(self, contact_ids: Sequence[UUID]) -> list[XeroContact]:
        """Contacts by ID, archived ones included; IDs unknown to Xero are simply missing."""
        contacts: list[XeroContact] = []
        for start in range(0, len(contact_ids), CONTACTS_PAGE_SIZE):
            batch = contact_ids[start : start + CONTACTS_PAGE_SIZE]
            body = self._client.get(
                "Contacts",
                {
                    "IDs": ",".join(str(contact_id) for contact_id in batch),
                    "includeArchived": "true",
                    "page": 1,
                    "pageSize": CONTACTS_PAGE_SIZE,
                },
            )
            contacts += ContactsPage.model_validate(body).contacts
        return contacts

    def list_accounts(self) -> list[XeroAccount]:
        """The whole chart of accounts: Xero doesn't page it."""
        return AccountsResponse.model_validate(self._client.get("Accounts")).accounts

    def find_bills(self, number: str, contact_id: UUID) -> list[XeroInvoice]:
        """Bills of the contact with this number, except voided and deleted ones."""
        quoted = number.replace('"', '""')
        body = self._client.get(
            "Invoices",
            {
                "where": f'Type=="ACCPAY" AND InvoiceNumber=="{quoted}"',
                "ContactIDs": str(contact_id),
                "Statuses": LIVE_BILL_STATUSES,
                "page": 1,
            },
        )
        return InvoicesResponse.model_validate(body).invoices

    def get_bill(self, bill_id: UUID) -> XeroInvoice:
        body = self._client.get(f"Invoices/{bill_id}")
        return InvoicesResponse.model_validate(body).invoices[0]

    def save_bill(self, bill: dict[str, Any], idempotency_key: str) -> XeroInvoice:
        """Create the bill, or update it if it has an InvoiceID; its lines are replaced."""
        # unitdp=4: by default Xero rounds unit prices to 2 decimal places.
        body = self._client.post(
            "Invoices", bill, idempotency_key=idempotency_key, params={"unitdp": 4}
        )
        return InvoicesResponse.model_validate(body).invoices[0]
