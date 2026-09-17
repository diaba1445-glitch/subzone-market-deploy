"""luck event notifications index

Revision ID: 0034_luck_event_notifications_index
Revises: 0033_luck_event_engine
Create Date: 2026-09-16
"""
from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0034_luck_event_notifications_index"
down_revision = "0033_luck_event_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_notification_deliveries_status_type",
        "notification_deliveries",
        ["status", "notification_type"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_notification_deliveries_status_type",
        table_name="notification_deliveries",
    )
