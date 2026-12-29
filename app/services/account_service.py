from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.integrations.xero.accounting import XeroAccounting
from app.integrations.xero.schemas import XeroAccount
from app.models import CHART_OF_ACCOUNTS_FIELD_ID, CustomFieldOption
from app.repositories.connection_repository import ConnectionRepository
from app.repositories.option_repository import OptionRepository


@dataclass(frozen=True)
class OptionsImportResult:
    created: Sequence[CustomFieldOption]
    updated: Sequence[CustomFieldOption]
    unchanged: int


class AccountService:
    """Keeps Xero's expense accounts as options of Precoro's Chart of accounts field."""

    def __init__(self, session: Session, xero: XeroAccounting) -> None:
        self._session = session
        self._options = OptionRepository(session)
        self._xero = xero

    def list_options(self) -> Sequence[CustomFieldOption]:
        """Options of the current organisation; available after a disconnect too."""
        connection = ConnectionRepository(self._session).get()
        if connection is None:
            return []
        return self._options.list_all(connection.tenant_id, CHART_OF_ACCOUNTS_FIELD_ID)

    def import_options(self) -> OptionsImportResult:
        """Add new accounts, update known ones, deactivate those no longer available."""
        tenant_id = self._xero.get_tenant_id()
        accounts = {
            account.account_id: account
            for account in self._xero.list_accounts()
            if account.is_active_expense
        }

        existing = self._options.list_all(tenant_id, CHART_OF_ACCOUNTS_FIELD_ID)
        updated = []
        for option in existing:
            account = accounts.pop(option.xero_account_id, None)
            # Archived, deleted or no longer an expense account: kept, since invoices may
            # refer to the option, but a bill can't use it.
            fields = _option_fields(account) if account else {"is_active": False}
            if option.update_from(**fields):
                updated.append(option)

        created = self._options.add_missing(
            [
                {
                    "tenant_id": tenant_id,
                    "custom_field_id": CHART_OF_ACCOUNTS_FIELD_ID,
                    "xero_account_id": account.account_id,
                    **_option_fields(account),
                }
                for account in accounts.values()  # only the ones without an option are left
            ]
        )
        self._session.commit()
        return OptionsImportResult(
            created=created, updated=updated, unchanged=len(existing) - len(updated)
        )


def _option_fields(account: XeroAccount) -> dict[str, object]:
    return {"code": account.code, "name": account.name, "is_active": account.is_active_expense}
