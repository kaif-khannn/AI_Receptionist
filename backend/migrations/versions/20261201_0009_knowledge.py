"""Knowledge base: owner-approved answers for the AI, plus unanswered-question log.

Search is Postgres full-text (weighted title + content) with trigram matching for typos
and near-misses (decision D14). No external embedding service: nothing leaves the
database. ``embedding_model`` is reserved so meaning-based (vector) search can be added
alongside later without reshaping the table.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant_table(name: str) -> None:
    app_role = get_settings().app_db_role
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {name}"
        " USING (tenant_id = app_current_tenant())"
        " WITH CHECK (tenant_id = app_current_tenant())"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO {app_role}")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "knowledge_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(10), server_default="draft", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        # The approved entry this draft will replace when it is approved.
        sa.Column("replaces_id", sa.Uuid()),
        sa.Column("created_by", sa.Uuid()),
        sa.Column("approved_by", sa.Uuid()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        # Reserved for hybrid search: which model produced this entry's vector.
        sa.Column("embedding_model", sa.String(100)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_knowledge_entries_tenant_id"),
    )
    op.execute(
        "ALTER TABLE knowledge_entries ADD COLUMN search_vector tsvector GENERATED ALWAYS AS ("
        " setweight(to_tsvector('english', title), 'A')"
        " || setweight(to_tsvector('english', content), 'B')) STORED"
    )
    op.execute(
        "ALTER TABLE knowledge_entries ADD CONSTRAINT fk_knowledge_entries_tenant_id_replaces"
        " FOREIGN KEY (tenant_id, replaces_id) REFERENCES knowledge_entries (tenant_id, id)"
        " ON DELETE SET NULL (replaces_id)"
    )
    op.execute(
        "ALTER TABLE knowledge_entries ADD CONSTRAINT ck_knowledge_entries_status_valid"
        " CHECK (status IN ('draft', 'approved', 'archived'))"
    )
    op.execute(
        "ALTER TABLE knowledge_entries ADD CONSTRAINT ck_knowledge_entries_category_valid"
        " CHECK (category IN ('faq', 'policy', 'warranty', 'service_info', 'area', 'other'))"
    )
    op.execute(
        "ALTER TABLE knowledge_entries ADD CONSTRAINT ck_knowledge_entries_approved_has_time"
        " CHECK (status <> 'approved' OR approved_at IS NOT NULL)"
    )
    op.create_index("ix_knowledge_entries_tenant_id", "knowledge_entries", ["tenant_id"])
    op.create_index(
        "ix_knowledge_entries_search",
        "knowledge_entries",
        ["search_vector"],
        postgresql_using="gin",
        postgresql_where=sa.text("status = 'approved'"),
    )
    # At most one pending draft per approved entry.
    op.create_index(
        "uq_knowledge_entries_one_draft",
        "knowledge_entries",
        ["replaces_id"],
        unique=True,
        postgresql_where=sa.text("status = 'draft' AND replaces_id IS NOT NULL"),
    )
    _tenant_table("knowledge_entries")

    op.create_table(
        "knowledge_gaps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("call_id", sa.Uuid()),
        sa.Column("question", sa.String(500), nullable=False),
        sa.Column("best_score", sa.Float()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.execute(
        "ALTER TABLE knowledge_gaps ADD CONSTRAINT fk_knowledge_gaps_tenant_id_calls"
        " FOREIGN KEY (tenant_id, call_id) REFERENCES calls (tenant_id, id)"
        " ON DELETE SET NULL (call_id)"
    )
    op.create_index(
        "ix_knowledge_gaps_tenant_created", "knowledge_gaps", ["tenant_id", "created_at"]
    )
    _tenant_table("knowledge_gaps")


def downgrade() -> None:
    op.drop_table("knowledge_gaps")
    op.drop_table("knowledge_entries")
    # pg_trgm is left installed: it holds no data.
