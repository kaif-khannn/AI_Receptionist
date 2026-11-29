"""Worker: outbox leasing, email delivery log, scheduled-job runs, transcript retention.

The worker has no tenant of its own, so it reads across tenants only through narrow
SECURITY DEFINER functions; each event is then handled in that tenant's RLS context.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUS_CHECK = "ck_outbox_events_ck_outbox_events_status_valid"  # as created by 0004


def upgrade() -> None:
    app_role = get_settings().app_db_role

    # ---- Outbox leasing --------------------------------------------------------------
    # 'processing' + locked_until is a lease: no transaction stays open while an email is
    # sent, and a crashed worker's events are picked up again once the lease expires.
    op.add_column("outbox_events", sa.Column("locked_until", sa.DateTime(timezone=True)))
    # Raw SQL with exact names: Alembic's naming convention double-prefixed the CHECK
    # constraint names created in migrations 0003-0005.
    op.execute(f"ALTER TABLE outbox_events DROP CONSTRAINT {OLD_STATUS_CHECK}")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT ck_outbox_events_status_valid"
        " CHECK (status IN ('pending', 'processing', 'done', 'dead'))"
    )
    op.execute(
        """
        CREATE FUNCTION outbox_claim(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (
            id uuid, tenant_id uuid, kind text, payload jsonb, attempts integer, priority smallint
        )
        LANGUAGE sql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            UPDATE public.outbox_events o
            SET status = 'processing',
                locked_until = now()
                    + make_interval(secs => least(greatest(p_lease_seconds, 10), 3600)),
                attempts = o.attempts + 1
            WHERE o.id IN (
                SELECT e.id FROM public.outbox_events e
                WHERE (e.status = 'pending' AND e.next_attempt_at <= now())
                   OR (e.status = 'processing' AND e.locked_until < now())
                ORDER BY e.priority DESC, e.next_attempt_at
                LIMIT least(greatest(p_limit, 1), 100)
                FOR UPDATE SKIP LOCKED
            )
            RETURNING o.id, o.tenant_id, o.kind, o.payload, o.attempts, o.priority
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION outbox_claim(integer, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION outbox_claim(integer, integer) TO {app_role}")

    op.execute(
        """
        CREATE FUNCTION worker_active_tenants()
        RETURNS TABLE (tenant_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$ SELECT t.id FROM public.tenants t WHERE t.status = 'active' $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION worker_active_tenants() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION worker_active_tenants() TO {app_role}")

    # ---- Email delivery log (idempotency: one email per outbox event) -----------------
    op.create_table(
        "email_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(60), nullable=False),
        sa.Column("recipients", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("provider_message_id", sa.String(200)),
        sa.Column(
            "sent_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("tenant_id", "dedupe_key", name="uq_email_deliveries_dedupe"),
    )
    op.create_index("ix_email_deliveries_tenant_id", "email_deliveries", ["tenant_id"])
    op.execute("ALTER TABLE email_deliveries ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON email_deliveries"
        " USING (tenant_id = app_current_tenant())"
        " WITH CHECK (tenant_id = app_current_tenant())"
    )
    op.execute(f"GRANT SELECT, INSERT ON email_deliveries TO {app_role}")

    # ---- Scheduled jobs: each (job, run key) runs once across all workers --------------
    op.create_table(
        "scheduled_runs",
        sa.Column("job", sa.String(60), nullable=False),
        sa.Column("run_key", sa.String(100), nullable=False),
        sa.Column(
            "claimed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("job", "run_key", name="pk_scheduled_runs"),
    )
    op.execute(f"GRANT SELECT, INSERT ON scheduled_runs TO {app_role}")

    # ---- Transcript retention (docs/08: 90 days by default, per business) -------------
    op.add_column(
        "businesses",
        sa.Column("transcript_retention_days", sa.Integer(), server_default="90", nullable=False),
    )
    op.execute(
        "ALTER TABLE businesses ADD CONSTRAINT ck_businesses_retention_range"
        " CHECK (transcript_retention_days BETWEEN 7 AND 3650)"
    )


def downgrade() -> None:
    op.drop_column("businesses", "transcript_retention_days")  # drops its CHECK too
    op.drop_table("scheduled_runs")
    op.drop_table("email_deliveries")
    op.execute("DROP FUNCTION IF EXISTS worker_active_tenants()")
    op.execute("DROP FUNCTION IF EXISTS outbox_claim(integer, integer)")
    op.execute("UPDATE outbox_events SET status = 'pending' WHERE status = 'processing'")
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT ck_outbox_events_status_valid")
    op.execute(
        f"ALTER TABLE outbox_events ADD CONSTRAINT {OLD_STATUS_CHECK}"
        " CHECK (status IN ('pending', 'done', 'dead'))"
    )
    op.drop_column("outbox_events", "locked_until")
