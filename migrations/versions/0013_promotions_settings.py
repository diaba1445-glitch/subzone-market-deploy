"""Admin-configurable Promotions text table

Revision ID: 0013_promotions_settings
Revises: 0012_team_invite_inputs

Creates the `promotions_settings` singleton table that stores admin-configurable
Promotions and Special Offers content. When a row exists (always id=1), the
bot reads from here instead of the canonical default text.

Columns:
    id         — always 1 (singleton pattern)
    text       — custom promotions text
    updated_at — last modification timestamp
    updated_by — admin Telegram user ID (string, not a credential)

Audit trail uses the existing `audit_logs` table (order_id=NULL,
actor_type='admin', event_type='PROMOTIONS_TEXT_UPDATED' / 'PROMOTIONS_TEXT_RESET').
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0013_promotions_settings"
down_revision = "0012_team_invite_inputs"
branch_labels = None
depends_on = None

_TABLE = "promotions_settings"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()
    if _TABLE not in existing_tables:
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("text", sa.Text, nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_by", sa.String(255), nullable=False, server_default="system"),
        )


def downgrade() -> None:
    op.drop_table(_TABLE)
