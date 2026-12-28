from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar

from sqlalchemy import DateTime, Enum, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Explicit constraint names: Alembic can then drop or alter them by name in later migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every datetime column is timestamptz: naive datetimes are a classic source of bugs.
    type_annotation_map: ClassVar[dict[Any, Any]] = {datetime: DateTime(timezone=True)}

    def update_from(self, **values: object) -> bool:
        """Set the given columns; return whether anything really changed."""
        changed = {name: v for name, v in values.items() if getattr(self, name) != v}
        for name, value in changed.items():
            setattr(self, name, value)
        return bool(changed)


def db_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """A native Postgres enum that stores the enum *values* ("connected"), not member names."""
    return Enum(enum_cls, name=name, values_callable=lambda members: [m.value for m in members])


class TimestampMixin:
    """Audit timestamps set by the database.

    Timestamps that drive logic (token expiry, state TTL, attempt time) are set from the
    injected Clock instead, so tests can control them.
    """

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
