"""The Accounting API endpoints the app uses, returning typed data."""

from collections.abc import Sequence
from uuid import UUID

from app.integrations.xero.client import XeroClient
from app.integrations.xero.schemas import (
    AccountsResponse,
    ContactsPage,
    XeroAccount,
    XeroContact,
)

CONTACTS_PAGE_SIZE = 100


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
