"""allow sends without an organisation

Revision ID: 7c1d5e0a92b4
Revises: f0c3184e09f9
Create Date: 2026-12-29 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c1d5e0a92b4"
down_revision: str | Sequence[str] | None = "f0c3184e09f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("invoice_integrations", "tenant_id", existing_type=sa.Uuid(), nullable=True)


def downgrade() -> None:
    op.alter_column("invoice_integrations", "tenant_id", existing_type=sa.Uuid(), nullable=False)
