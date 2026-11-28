"""Voice core: phone numbers, calls, processed webhooks, number → tenant resolution.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("phone_numbers", "calls")


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    app_role = get_settings().app_db_role

    op.create_table(
        "phone_numbers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("number_e164", sa.String(16), nullable=False),
        sa.Column("status", sa.String(20), server_default="active", nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("tenant_id", "id", name="uq_phone_numbers_tenant_id"),
        sa.UniqueConstraint("number_e164", name="uq_phone_numbers_number_e164"),
        sa.CheckConstraint(
            "status IN ('active', 'inactive')", name="ck_phone_numbers_status_valid"
        ),
    )
    op.create_index("ix_phone_numbers_tenant_id", "phone_numbers", ["tenant_id"])

    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("provider_call_id", sa.String(100), nullable=False),
        sa.Column("phone_number_id", sa.Uuid()),
        sa.Column("caller_e164", sa.String(16)),
        sa.Column("routing", sa.String(20), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("duration_s", sa.Integer()),
        sa.Column("outcome", sa.String(30)),
        *_timestamps(),
        sa.UniqueConstraint("tenant_id", "id", name="uq_calls_tenant_id"),
        sa.UniqueConstraint("provider", "provider_call_id", name="uq_calls_provider"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "phone_number_id"],
            ["phone_numbers.tenant_id", "phone_numbers.id"],
            # Numbers with call history are deactivated (status), not deleted.
            ondelete="RESTRICT",
            name="fk_calls_tenant_id_phone_numbers",
        ),
        sa.CheckConstraint(
            "routing IN ('ai', 'fallback', 'unavailable')", name="ck_calls_routing_valid"
        ),
    )
    op.create_index("ix_calls_tenant_id", "calls", ["tenant_id"])
    op.create_index("ix_calls_tenant_started", "calls", ["tenant_id", sa.text("started_at DESC")])

    # Provider event IDs we've already handled. Holds no tenant or caller data.
    op.create_table(
        "processed_webhooks",
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("event_id", sa.String(200), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("provider", "event_id", name="pk_processed_webhooks"),
    )
    op.create_index("ix_processed_webhooks_received_at", "processed_webhooks", ["received_at"])

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant())"
            " WITH CHECK (tenant_id = app_current_tenant())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {app_role}")
    op.execute(f"GRANT SELECT, INSERT ON processed_webhooks TO {app_role}")

    # A call arrives before the tenant is known. Like auth_lookup_user, this SECURITY
    # DEFINER function returns only the IDs needed to set the tenant context, and only
    # for active numbers; everything else is then read under RLS.
    op.execute(
        """
        CREATE FUNCTION voice_resolve_number(p_number text)
        RETURNS TABLE (tenant_id uuid, phone_number_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT p.tenant_id, p.id FROM public.phone_numbers p
            WHERE p.number_e164 = p_number AND p.status = 'active'
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION voice_resolve_number(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION voice_resolve_number(text) TO {app_role}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS voice_resolve_number(text)")
    op.drop_table("processed_webhooks")
    op.drop_table("calls")
    op.drop_table("phone_numbers")
