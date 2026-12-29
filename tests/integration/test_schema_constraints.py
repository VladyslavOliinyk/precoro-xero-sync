"""Rules the database enforces itself, so a bug in the code cannot store an inconsistent state."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    AttemptAction,
    AttemptOutcome,
    ConnectionStatus,
    CustomFieldOption,
    IntegrationAttempt,
    IntegrationStatus,
    InvoiceIntegration,
    Supplier,
    XeroConnection,
)

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
TENANT = uuid4()
OTHER_TENANT = uuid4()


def _assert_rejected(session: Session, *rows: object) -> None:
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add_all(rows)


def _supplier(tenant_id: UUID, contact_id: UUID) -> Supplier:
    return Supplier(tenant_id=tenant_id, xero_contact_id=contact_id, name="ABC Furniture")


def _option(tenant_id: UUID, account_id: UUID) -> CustomFieldOption:
    return CustomFieldOption(
        custom_field_id=12, tenant_id=tenant_id, xero_account_id=account_id, name="Office"
    )


def _connection(**overrides: object) -> XeroConnection:
    values: dict[str, object] = {
        "tenant_id": TENANT,
        "tenant_name": "Demo Company (US)",
        "connection_id": uuid4(),
        "access_token_enc": "enc-access",
        "refresh_token_enc": "enc-refresh",
        "access_expires_at": NOW,
        "status": ConnectionStatus.CONNECTED,
    }
    values.update(overrides)
    return XeroConnection(**values)


def _integration(session: Session) -> InvoiceIntegration:
    integration = InvoiceIntegration(
        precoro_invoice_id=73015, tenant_id=TENANT, status=IntegrationStatus.PENDING
    )
    session.add(integration)
    session.flush()
    return integration


def _attempt(**overrides: object) -> IntegrationAttempt:
    values: dict[str, object] = {
        "id": uuid4(),
        "precoro_invoice_id": 73015,
        "action": AttemptAction.CREATE,
        "outcome": AttemptOutcome.PENDING,
        "created_at": NOW,
    }
    values.update(overrides)
    return IntegrationAttempt(**values)


def test_same_contact_is_one_supplier_per_tenant(session: Session) -> None:
    contact_id = uuid4()
    session.add(_supplier(TENANT, contact_id))
    session.flush()

    _assert_rejected(session, _supplier(TENANT, contact_id))

    # The same Xero contact id in another organisation is a different supplier.
    session.add(_supplier(OTHER_TENANT, contact_id))
    session.flush()


def test_same_account_is_one_option_per_tenant(session: Session) -> None:
    account_id = uuid4()
    session.add(_option(TENANT, account_id))
    session.flush()

    _assert_rejected(session, _option(TENANT, account_id))

    session.add(_option(OTHER_TENANT, account_id))
    session.flush()


def test_only_one_connection_row_is_allowed(session: Session) -> None:
    session.add(_connection())
    session.flush()

    _assert_rejected(session, _connection(id=2))


def test_connected_requires_tokens_but_disconnected_does_not(session: Session) -> None:
    _assert_rejected(session, _connection(access_token_enc=None))

    session.add(
        _connection(
            status=ConnectionStatus.DISCONNECTED,
            access_token_enc=None,
            refresh_token_enc=None,
            access_expires_at=None,
        )
    )
    session.flush()


def test_attempt_has_finished_at_exactly_when_it_is_not_pending(session: Session) -> None:
    _integration(session)

    _assert_rejected(session, _attempt(outcome=AttemptOutcome.PENDING, finished_at=NOW))
    _assert_rejected(session, _attempt(outcome=AttemptOutcome.SUCCESS, finished_at=None))


def test_amounts_and_timestamps_round_trip_exactly(session: Session) -> None:
    _integration(session)
    attempt_id = uuid4()
    session.add(
        _attempt(
            id=attempt_id,
            outcome=AttemptOutcome.SUCCESS,
            finished_at=NOW,
            expected_total=Decimal("1287.50"),
            xero_total=Decimal("1287.5"),
        )
    )
    session.flush()
    session.expire_all()

    stored = session.scalars(
        select(IntegrationAttempt).where(IntegrationAttempt.id == attempt_id)
    ).one()

    assert stored.expected_total == Decimal("1287.50")
    assert str(stored.expected_total) == "1287.50"  # no float rounding, scale kept
    assert stored.xero_total == stored.expected_total
    assert stored.created_at == NOW
    assert stored.created_at.tzinfo is not None
    assert stored.messages == []
