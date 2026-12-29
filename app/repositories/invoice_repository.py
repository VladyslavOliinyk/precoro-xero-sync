from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.errors import TooManySendsError
from app.models import IntegrationAttempt, InvoiceIntegration


class InvoiceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, invoice_id: int) -> InvoiceIntegration | None:
        return self._session.get(InvoiceIntegration, invoice_id)

    def list_attempts(self, invoice_id: int) -> Sequence[IntegrationAttempt]:
        """Every attempt to send the invoice, newest first."""
        return self._session.scalars(
            select(IntegrationAttempt)
            .where(IntegrationAttempt.precoro_invoice_id == invoice_id)
            .order_by(IntegrationAttempt.created_at.desc())
        ).all()

    def add(self, row: InvoiceIntegration | IntegrationAttempt) -> None:
        self._session.add(row)
        # Without a relationship() SQLAlchemy may insert an attempt before its invoice.
        self._session.flush()


@contextmanager
def invoice_lock(lock_engine: Engine, invoice_id: int) -> Iterator[bool]:
    """Hold a lock on the invoice while it is being sent; yields False if it is taken.

    An advisory lock in a transaction of its own: a row lock would be released by the first
    commit of the send, before the call to Xero. If the app crashes, its connection closes
    and Postgres releases the lock.
    """
    try:
        connection = lock_engine.connect()
    except PoolTimeoutError as exc:
        raise TooManySendsError("Too many invoices are being sent, try again shortly") from exc
    with connection, connection.begin():  # the end of the transaction releases the lock
        yield bool(connection.scalar(select(func.pg_try_advisory_xact_lock(invoice_id))))
