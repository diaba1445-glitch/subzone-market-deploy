"""Giveaway notification settings singleton table.

Revision ID: 0049_giveaway_notification_settings
Revises: 0048_customer_notification_settings
Create Date: 2026-09-21

Creates:
    giveaway_notification_settings -- Singleton table (id=1) storing an on/off
    toggle for all admin giveaway event notifications sent to the support group.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0049_giveaway_notification_settings"
down_revision = "0048_customer_notification_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaway_notification_settings" not in existing_tables:
        op.create_table(
            "giveaway_notification_settings",
            sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
            sa.Column(
                "enabled",
                sa.Boolean(),
                server_default="1",
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_by",
                sa.String(255),
                server_default="system",
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id"),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaway_notification_settings" in existing_tables:
        op.drop_table("giveaway_notification_settings")
