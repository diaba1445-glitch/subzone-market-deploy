"""Add giveaway_id, giveaway_winner_id, payload to notification_deliveries and make order_id nullable.

Revision ID: 0017_giveaway_notification_deliveries
Revises: 0016_notification_delivery_message_id

Adds:
    notification_deliveries.giveaway_id          -- Integer, nullable, FK to giveaways.id
    notification_deliveries.giveaway_winner_id   -- Integer, nullable, FK to giveaway_winners.id
    notification_deliveries.payload              -- JSON, nullable (event-time snapshot)

Modifies:
    notification_deliveries.order_id             -- Made nullable to support campaign-level notifications
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0017_giveaway_notification_deliveries"
down_revision = "0016_notification_delivery_message_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_columns = {col["name"] for col in inspector.get_columns("notification_deliveries")}

    if "giveaway_id" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column(
                "giveaway_id",
                sa.Integer(),
                sa.ForeignKey("giveaways.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )

    if "giveaway_winner_id" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column(
                "giveaway_winner_id",
                sa.Integer(),
                sa.ForeignKey("giveaway_winners.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )

    if "payload" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column("payload", sa.JSON(), nullable=True),
        )

    # Use batch_alter_table for SQLite compatibility when altering column nullability
    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.alter_column("order_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_columns = {col["name"] for col in inspector.get_columns("notification_deliveries")}

    for col in ("payload", "giveaway_winner_id", "giveaway_id"):
        if col in existing_columns:
            op.drop_column("notification_deliveries", col)

    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.alter_column("order_id", existing_type=sa.Integer(), nullable=False)
