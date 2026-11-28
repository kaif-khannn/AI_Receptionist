"""Voice tools: contacts, leads, callbacks, outbox events, idempotency keys, call lookup.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("contacts", "leads", "callbacks", "outbox_events", "idempotency_keys")


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column],
        [f"{target}.tenant_id", f"{target}.id"],
        ondelete=ondelete,
        name=f"fk_{table}_tenant_id_{target}",
    )


def upgrade() -> None:
    app_role = get_settings().app_db_role

    op.create_table(
        "contacts",
        _id(),
        _tenant(),
        sa.Column("name", sa.String(200)),
        sa.Column("phone_e164", sa.String(16)),
        sa.Column("email", sa.String(320)),
        sa.Column("postcode", sa.String(10)),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_contacts_tenant_id"),
    )
    op.create_index("ix_contacts_tenant_id", "contacts", ["tenant_id"])
    # One contact per phone number per business; contacts without a phone are allowed.
    op.create_index(
        "uq_contacts_tenant_phone",
        "contacts",
        ["tenant_id", "phone_e164"],
        unique=True,
        postgresql_where=sa.text("phone_e164 IS NOT NULL"),
    )

    op.create_table(
        "leads",
        _id(),
        _tenant(),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid()),
        sa.Column("source_call_id", sa.Uuid()),
        sa.Column("status", sa.String(30), server_default="new", nullable=False),
        sa.Column("urgency", sa.String(20), server_default="routine", nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("postcode", sa.String(10)),
        sa.Column("preferred_time", sa.String(200)),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_leads_tenant_id"),
        _fk("leads", "contact_id", "contacts", "RESTRICT"),
        _fk("leads", "source_call_id", "calls", "RESTRICT"),
        sa.CheckConstraint(
            "status IN ('new', 'qualified', 'callback_required', 'quoted', 'booked',"
            " 'completed', 'not_interested', 'lost', 'cancelled', 'duplicate')",
            name="ck_leads_status_valid",
        ),
        sa.CheckConstraint(
            "urgency IN ('routine', 'soon', 'urgent', 'emergency')",
            name="ck_leads_urgency_valid",
        ),
    )
    # Deleting a service keeps its leads (service_id becomes NULL, tenant_id stays).
    # Column-list SET NULL (PostgreSQL 15+) isn't expressible through SQLAlchemy here.
    op.execute(
        "ALTER TABLE leads ADD CONSTRAINT fk_leads_tenant_id_services"
        " FOREIGN KEY (tenant_id, service_id) REFERENCES services (tenant_id, id)"
        " ON DELETE SET NULL (service_id)"
    )
    op.create_index("ix_leads_tenant_id", "leads", ["tenant_id"])
    op.create_index("ix_leads_tenant_status", "leads", ["tenant_id", "status"])
    # At most one lead per call: create_lead updates it instead of duplicating.
    op.create_index(
        "uq_leads_tenant_call",
        "leads",
        ["tenant_id", "source_call_id"],
        unique=True,
        postgresql_where=sa.text("source_call_id IS NOT NULL"),
    )

    op.create_table(
        "callbacks",
        _id(),
        _tenant(),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("call_id", sa.Uuid()),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("preferred_time", sa.String(200)),
        sa.Column("priority", sa.String(10), server_default="normal", nullable=False),
        sa.Column("status", sa.String(20), server_default="open", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_callbacks_tenant_id"),
        _fk("callbacks", "contact_id", "contacts", "RESTRICT"),
        _fk("callbacks", "call_id", "calls", "RESTRICT"),
        sa.CheckConstraint("priority IN ('normal', 'urgent')", name="ck_callbacks_priority_valid"),
        sa.CheckConstraint(
            "status IN ('open', 'done', 'cancelled')", name="ck_callbacks_status_valid"
        ),
    )
    op.create_index("ix_callbacks_tenant_id", "callbacks", ["tenant_id"])
    op.create_index("ix_callbacks_tenant_status", "callbacks", ["tenant_id", "status"])

    # Transactional outbox (decision D3): written with the change it describes, sent by
    # the worker (Phase 4).
    op.create_table(
        "outbox_events",
        _id(),
        _tenant(),
        sa.Column("kind", sa.String(60), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("priority", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("last_error", sa.Text()),
        _ts("created_at"),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'dead')", name="ck_outbox_events_status_valid"
        ),
    )
    op.create_index("ix_outbox_events_tenant_id", "outbox_events", ["tenant_id"])
    op.create_index(
        "ix_outbox_events_due",
        "outbox_events",
        [sa.text("priority DESC"), "next_attempt_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )

    # Stored responses for retried / replayed writes (e.g. a Vapi toolCallId).
    op.create_table(
        "idempotency_keys",
        _tenant(),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("tenant_id", "key", name="pk_idempotency_keys"),
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant())"
            " WITH CHECK (tenant_id = app_current_tenant())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {app_role}")

    # A tool call names only the provider's call ID. Return just the IDs needed to set
    # the tenant context, like voice_resolve_number.
    op.execute(
        """
        CREATE FUNCTION voice_resolve_call(p_provider text, p_provider_call_id text)
        RETURNS TABLE (tenant_id uuid, call_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT c.tenant_id, c.id FROM public.calls c
            WHERE c.provider = p_provider AND c.provider_call_id = p_provider_call_id
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION voice_resolve_call(text, text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION voice_resolve_call(text, text) TO {app_role}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS voice_resolve_call(text, text)")
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)
