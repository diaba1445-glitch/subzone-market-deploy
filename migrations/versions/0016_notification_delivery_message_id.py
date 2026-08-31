"""Add telegram_message_id, sending_started_at, message_thread_id, idempotency_key
to notification_deliveries.

Revision ID: 0016_notification_delivery_message_id
Revises: 0015_giveaway_system

Adds:
    notification_deliveries.telegram_message_id  -- BigInteger, nullable
        Telegram message_id returned by sendMessage(); retained for future
        reply-thread support.

    notification_deliveries.sending_started_at   -- DateTime(timezone=True), nullable
        Stamped when status transitions to SENDING.  Used by the delivery worker
        to detect stale in-flight records and apply the staleness-recovery window.

    notification_deliveries.message_thread_id    -- BigInteger, nullable
        Snapshotted Telegram forum topic message_thread_id at enqueue time.
        Guarantees that config changes after enqueue do not redirect the delivery.

    notification_deliveries.idempotency_key      -- VARCHAR(255), nullable, UNIQUE
        Per-notification-event idempotency identifier.
        For PURCHASE_PAID notifications: "{order_id}:PURCHASE_PAID"
        For existing customer notifications: NULL (SQL standard allows multiple
        NULLs in a UNIQUE column, so no existing rows are affected).
        Enforces one purchase notification per order regardless of recipient
        config changes after enqueue.

Constraints added:
    uq_notification_idempotency_key  UNIQUE(idempotency_key)

Existing constraint unchanged:
    uq_notification_delivery  UNIQUE(order_id, notification_type, channel, recipient)
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0016_notification_delivery_message_id"
down_revision = "0015_giveaway_system"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_columns = {col["name"] for col in inspector.get_columns("notification_deliveries")}

    if "telegram_message_id" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column("telegram_message_id", sa.BigInteger(), nullable=True),
        )

    if "sending_started_at" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column("sending_started_at", sa.DateTime(timezone=True), nullable=True),
        )

    if "message_thread_id" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column("message_thread_id", sa.BigInteger(), nullable=True),
        )

    if "idempotency_key" not in existing_columns:
        op.add_column(
            "notification_deliveries",
            sa.Column("idempotency_key", sa.String(255), nullable=True),
        )
        # Unique index on idempotency_key.  NULLs are not considered equal by
        # the SQL standard, so existing rows (idempotency_key=NULL) are unaffected.
        op.create_index(
            "uq_notification_idempotency_key",
            "notification_deliveries",
            ["idempotency_key"],
            unique=True,
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_columns = {col["name"] for col in inspector.get_columns("notification_deliveries")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("notification_deliveries")}

    if "uq_notification_idempotency_key" in existing_indexes:
        op.drop_index("uq_notification_idempotency_key", table_name="notification_deliveries")

    for col in ("idempotency_key", "message_thread_id", "sending_started_at", "telegram_message_id"):
        if col in existing_columns:
            op.drop_column("notification_deliveries", col)
