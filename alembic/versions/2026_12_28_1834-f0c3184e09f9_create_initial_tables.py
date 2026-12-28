"""create initial tables

Revision ID: f0c3184e09f9
Revises:
Create Date: 2026-12-28 18:34:57.442825

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f0c3184e09f9"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "custom_field_options",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("custom_field_id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("xero_account_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_field_options")),
        sa.UniqueConstraint(
            "tenant_id",
            "custom_field_id",
            "xero_account_id",
            name=op.f("uq_custom_field_options_tenant_id_custom_field_id_xero_account_id"),
        ),
    )
    op.create_table(
        "invoice_integrations",
        sa.Column("precoro_invoice_id", sa.BigInteger(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("pending", "integrated", "failed", name="integration_status"),
            nullable=False,
        ),
        sa.Column("xero_invoice_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("precoro_invoice_id", name=op.f("pk_invoice_integrations")),
    )
    op.create_table(
        "oauth_states",
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("state", name=op.f("pk_oauth_states")),
    )
    op.create_table(
        "suppliers",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("xero_contact_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("tax_number", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        sa.UniqueConstraint(
            "tenant_id", "xero_contact_id", name=op.f("uq_suppliers_tenant_id_xero_contact_id")
        ),
    )
    op.create_table(
        "xero_connections",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_name", sa.Text(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("access_token_enc", sa.Text(), nullable=True),
        sa.Column("refresh_token_enc", sa.Text(), nullable=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.Enum("connected", "disconnected", name="connection_status"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = 'disconnected' OR (access_token_enc IS NOT NULL AND refresh_token_enc IS NOT NULL AND access_expires_at IS NOT NULL)",
            name=op.f("ck_xero_connections_connected_has_tokens"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_xero_connections_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_xero_connections")),
    )
    op.create_table(
        "integration_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("precoro_invoice_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.Enum("create", "update", name="attempt_action"), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum("pending", "success", "failed", name="attempt_outcome"),
            nullable=False,
        ),
        sa.Column("xero_invoice_id", sa.Uuid(), nullable=True),
        sa.Column("request_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("xero_response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("messages", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expected_total", sa.Numeric(), nullable=True),
        sa.Column("xero_total", sa.Numeric(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(outcome = 'pending') = (finished_at IS NULL)",
            name=op.f("ck_integration_attempts_finished_unless_pending"),
        ),
        sa.ForeignKeyConstraint(
            ["precoro_invoice_id"],
            ["invoice_integrations.precoro_invoice_id"],
            name=op.f("fk_integration_attempts_precoro_invoice_id_invoice_integrations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_attempts")),
    )
    op.create_index(
        "ix_integration_attempts_invoice_created",
        "integration_attempts",
        ["precoro_invoice_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_integration_attempts_invoice_created", table_name="integration_attempts")
    op.drop_table("integration_attempts")
    op.drop_table("xero_connections")
    op.drop_table("suppliers")
    op.drop_table("oauth_states")
    op.drop_table("invoice_integrations")
    op.drop_table("custom_field_options")
    # drop_table leaves Postgres enum types behind; without this a re-upgrade fails.
    for enum_name in (
        "attempt_outcome",
        "attempt_action",
        "connection_status",
        "integration_status",
    ):
        sa.Enum(name=enum_name).drop(op.get_bind(), checkfirst=True)
