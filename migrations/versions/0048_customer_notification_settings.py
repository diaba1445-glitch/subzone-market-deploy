"""Customer notification settings singleton table.

Revision ID: 0048_customer_notification_settings
Revises: 0047_giveaway_cooldown_config
Create Date: 2026-09-20

Creates:
    customer_notification_settings -- Singleton table (id=1) storing configuration
    for new customer notifications and Telegram forum topic routing.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0048_customer_notification_settings"
down_revision = "0047_giveaway_cooldown_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "customer_notification_settings" not in existing_tables:
        op.create_table(
            "customer_notification_settings",
            sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
            sa.Column(
                "new_customer_enabled",
                sa.Boolean(),
                server_default="1",
                nullable=False,
            ),
            sa.Column(
                "topic_thread_id",
                sa.BigInteger(),
                nullable=True,
            ),
            sa.Column(
                "topic_name",
                sa.String(128),
                server_default="👤 New Customers",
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

    if "customer_notification_settings" in existing_tables:
        op.drop_table("customer_notification_settings")
