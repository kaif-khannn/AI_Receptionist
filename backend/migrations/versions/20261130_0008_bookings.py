"""Bookings, with double-booking made impossible by an exclusion constraint (D8).

No separate slot-holds table (decision D13): the constraint alone guarantees that two
confirmed bookings for one engineer never overlap, so a caller who loses a race is
simply offered the next free times.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    app_role = get_settings().app_db_role
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "bookings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("engineer_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("lead_id", sa.Uuid()),
        sa.Column("call_id", sa.Uuid()),
        sa.Column("during", postgresql.TSTZRANGE(), nullable=False),
        sa.Column("status", sa.String(20), server_default="confirmed", nullable=False),
        sa.Column("address_line1", sa.String(200)),
        sa.Column("postcode", sa.String(10)),
        sa.Column("notes", sa.Text()),
        sa.Column("source", sa.String(20), server_default="voice", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_bookings_tenant_id"),
    )
    # Exact names via raw SQL (Alembic's convention double-prefixes CHECK names).
    for column, target, ondelete in (
        ("engineer_id", "engineers", "RESTRICT"),
        ("service_id", "services", "RESTRICT"),
        ("contact_id", "contacts", "RESTRICT"),
        ("lead_id", "leads", "SET NULL (lead_id)"),
        ("call_id", "calls", "SET NULL (call_id)"),
    ):
        op.execute(
            f"ALTER TABLE bookings ADD CONSTRAINT fk_bookings_tenant_id_{target}"
            f" FOREIGN KEY (tenant_id, {column}) REFERENCES {target} (tenant_id, id)"
            f" ON DELETE {ondelete}"
        )
    op.execute(
        "ALTER TABLE bookings ADD CONSTRAINT ck_bookings_status_valid"
        " CHECK (status IN ('confirmed', 'cancelled', 'completed'))"
    )
    op.execute(
        "ALTER TABLE bookings ADD CONSTRAINT ck_bookings_source_valid"
        " CHECK (source IN ('voice', 'dashboard'))"
    )
    op.execute(
        "ALTER TABLE bookings ADD CONSTRAINT ck_bookings_during_valid"
        " CHECK (NOT isempty(during) AND lower_inc(during) AND NOT upper_inc(during))"
    )
    # The double-booking guard: one engineer, no overlapping live bookings, ever.
    op.execute(
        "ALTER TABLE bookings ADD CONSTRAINT ex_bookings_no_overlap"
        " EXCLUDE USING gist (engineer_id WITH =, during WITH &&)"
        " WHERE (status = 'confirmed')"
    )
    op.create_index("ix_bookings_tenant_id", "bookings", ["tenant_id"])
    op.create_index(
        "ix_bookings_tenant_during", "bookings", ["tenant_id", "during"], postgresql_using="gist"
    )

    op.execute("ALTER TABLE bookings ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON bookings"
        " USING (tenant_id = app_current_tenant())"
        " WITH CHECK (tenant_id = app_current_tenant())"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON bookings TO {app_role}")


def downgrade() -> None:
    op.drop_table("bookings")
    # btree_gist is left installed: other objects may use it and it holds no data.
