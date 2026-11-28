"""Link a saved Vapi assistant to a business number, for browser (web) calls.

Web calls carry no phone number, only the assistant's ID, so the tenant is resolved
from the assistant ID we stored when we created that assistant.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    app_role = get_settings().app_db_role
    op.add_column("phone_numbers", sa.Column("vapi_assistant_id", sa.String(100)))
    op.create_unique_constraint(
        "uq_phone_numbers_vapi_assistant_id", "phone_numbers", ["vapi_assistant_id"]
    )
    # Like voice_resolve_number: returns only the business number, for active numbers.
    op.execute(
        """
        CREATE FUNCTION voice_resolve_assistant(p_assistant_id text)
        RETURNS TABLE (number_e164 text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT p.number_e164 FROM public.phone_numbers p
            WHERE p.vapi_assistant_id = p_assistant_id AND p.status = 'active'
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION voice_resolve_assistant(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION voice_resolve_assistant(text) TO {app_role}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS voice_resolve_assistant(text)")
    op.drop_constraint("uq_phone_numbers_vapi_assistant_id", "phone_numbers")
    op.drop_column("phone_numbers", "vapi_assistant_id")
