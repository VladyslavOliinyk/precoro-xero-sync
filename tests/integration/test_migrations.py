from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine

from app.models import Base
from tests.helpers import alembic_config


def test_migrations_match_models(engine: Engine) -> None:
    # If someone changes a model and forgets the migration, this lists the difference.
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)

    assert diff == []


def test_migrations_downgrade_and_upgrade_again(engine: Engine) -> None:
    config = alembic_config(engine.url.render_as_string(hide_password=False))

    command.downgrade(config, "base")
    command.upgrade(config, "head")
