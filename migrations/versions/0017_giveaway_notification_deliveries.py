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
    dialect_name = conn.dialect.name

    # Use batch_alter_table for SQLite compatibility (copy-and-move strategy).
    # Add plain Integer columns WITHOUT inline ForeignKey — batch mode requires
    # named FK constraints, which we create separately below.
    with op.batch_alter_table("notification_deliveries") as batch_op:
        if "giveaway_id" not in existing_columns:
            batch_op.add_column(sa.Column("giveaway_id", sa.Integer(), nullable=True))
        if "giveaway_winner_id" not in existing_columns:
            batch_op.add_column(sa.Column("giveaway_winner_id", sa.Integer(), nullable=True))
        if "payload" not in existing_columns:
            batch_op.add_column(sa.Column("payload", sa.JSON(), nullable=True))
        # Make order_id nullable to support campaign-level notifications
        batch_op.alter_column("order_id", existing_type=sa.Integer(), nullable=True)

    # Create named FK constraints on dialects that enforce them.
    # SQLite does not enforce FK constraints by default and does not support
    # ADD CONSTRAINT via ALTER TABLE, so we skip FK creation there.
    if dialect_name != "sqlite":
        existing_fks = {fk["name"] for fk in inspector.get_foreign_keys("notification_deliveries")}
        if "giveaway_id" not in existing_columns:
            if "fk_nd_giveaway_id" not in existing_fks:
                op.create_foreign_key(
                    "fk_nd_giveaway_id",
                    "notification_deliveries",
                    "giveaways",
                    ["giveaway_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
        if "giveaway_winner_id" not in existing_columns:
            if "fk_nd_giveaway_winner_id" not in existing_fks:
                op.create_foreign_key(
                    "fk_nd_giveaway_winner_id",
                    "notification_deliveries",
                    "giveaway_winners",
                    ["giveaway_winner_id"],
                    ["id"],
                    ondelete="SET NULL",
                )




def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_columns = {col["name"] for col in inspector.get_columns("notification_deliveries")}
    dialect_name = conn.dialect.name

    # Drop named FK constraints on dialects that support them
    if dialect_name != "sqlite":
        existing_fks = {fk["name"] for fk in inspector.get_foreign_keys("notification_deliveries")}
        for fk_name in ("fk_nd_giveaway_winner_id", "fk_nd_giveaway_id"):
            if fk_name in existing_fks:
                op.drop_constraint(fk_name, "notification_deliveries", type_="foreignkey")

    with op.batch_alter_table("notification_deliveries") as batch_op:
        for col in ("payload", "giveaway_winner_id", "giveaway_id"):
            if col in existing_columns:
                batch_op.drop_column(col)
        batch_op.alter_column("order_id", existing_type=sa.Integer(), nullable=False)

