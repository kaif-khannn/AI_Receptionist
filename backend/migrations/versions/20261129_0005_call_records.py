"""Call records: transcripts, call summaries, end-of-call fields and live safety state.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("transcripts", "call_summaries")


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )


def _call_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "call_id"],
        ["calls.tenant_id", "calls.id"],
        ondelete="CASCADE",
        name=f"fk_{table}_tenant_id_calls",
    )


def upgrade() -> None:
    app_role = get_settings().app_db_role

    op.add_column("calls", sa.Column("ended_reason", sa.String(80)))
    op.add_column("calls", sa.Column("cost_usd", sa.Numeric(10, 4)))
    # Vapi's live-control URL for this call (a capability URL: never logged or returned).
    op.add_column("calls", sa.Column("control_url", sa.Text()))
    op.add_column("calls", sa.Column("safety_triggered_at", sa.DateTime(timezone=True)))
    op.add_column(
        "calls", sa.Column("transferred", sa.Boolean(), server_default=sa.false(), nullable=False)
    )

    op.create_table(
        "transcripts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("offset_ms", sa.Integer()),
        _call_fk("transcripts"),
        sa.UniqueConstraint("call_id", "seq", name="uq_transcripts_call_id"),
        sa.CheckConstraint("speaker IN ('caller', 'agent')", name="ck_transcripts_speaker_valid"),
    )
    op.create_index("ix_transcripts_tenant_id", "transcripts", ["tenant_id"])

    op.create_table(
        "call_summaries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column(
            "extracted_data",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        _call_fk("call_summaries"),
        sa.UniqueConstraint("call_id", name="uq_call_summaries_call_id"),
    )
    op.create_index("ix_call_summaries_tenant_id", "call_summaries", ["tenant_id"])

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant())"
            " WITH CHECK (tenant_id = app_current_tenant())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {app_role}")


def downgrade() -> None:
    op.drop_table("call_summaries")
    op.drop_table("transcripts")
    for column in ("transferred", "safety_triggered_at", "control_url", "cost_usd", "ended_reason"):
        op.drop_column("calls", column)
