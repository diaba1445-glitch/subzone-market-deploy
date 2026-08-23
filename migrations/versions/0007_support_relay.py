"""Phase 1.0 -- Support Relay Bot: conversations and messages

Revision ID: 0007_support_relay
Revises: 0006_product_display_order

Creates:
    support_conversations  -- one logical support thread per customer.
    support_messages       -- one row per relayed message, direction INBOUND/OUTBOUND.

Key indexes:
    ix_support_conversations_customer (customer_telegram_id, status)
    ix_support_messages_conversation  (conversation_id)
    ix_support_messages_customer      (customer_telegram_id)

Key constraints:
    uq_support_messages_chat_msg (support_chat_id, support_message_id)
        -- idempotency guard; prevents duplicate rows for re-delivered Telegram updates.
"""

from alembic import op
import sqlalchemy as sa

revision = "0007_support_relay"
down_revision = "0006_product_display_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()

    # -----------------------------------------------------------------------
    # support_conversations
    # -----------------------------------------------------------------------
    if "support_conversations" not in existing_tables:
        op.create_table(
            "support_conversations",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("customer_telegram_id", sa.BigInteger(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="OPEN"),
            sa.Column("assigned_admin_id", sa.BigInteger(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_support_conversations_customer",
            "support_conversations",
            ["customer_telegram_id", "status"],
        )

    # -----------------------------------------------------------------------
    # support_messages
    # -----------------------------------------------------------------------
    if "support_messages" not in existing_tables:
        op.create_table(
            "support_messages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("conversation_id", sa.Integer(), nullable=False),
            sa.Column("customer_telegram_id", sa.BigInteger(), nullable=False),
            sa.Column("customer_message_id", sa.BigInteger(), nullable=True),
            sa.Column("support_chat_id", sa.BigInteger(), nullable=False),
            sa.Column("support_message_id", sa.BigInteger(), nullable=False),
            sa.Column("direction", sa.String(10), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["conversation_id"],
                ["support_conversations.id"],
                name="fk_support_messages_conversation",
            ),
            sa.UniqueConstraint(
                "support_chat_id",
                "support_message_id",
                name="uq_support_messages_chat_msg",
            ),
        )
        op.create_index(
            "ix_support_messages_conversation",
            "support_messages",
            ["conversation_id"],
        )
        op.create_index(
            "ix_support_messages_customer",
            "support_messages",
            ["customer_telegram_id"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()

    if "support_messages" in existing_tables:
        existing_indices = {
            idx["name"]
            for idx in inspector.get_indexes("support_messages")
        }
        for idx_name in ("ix_support_messages_conversation", "ix_support_messages_customer"):
            if idx_name in existing_indices:
                op.drop_index(idx_name, table_name="support_messages")
        op.drop_table("support_messages")

    if "support_conversations" in existing_tables:
        existing_indices = {
            idx["name"]
            for idx in inspector.get_indexes("support_conversations")
        }
        if "ix_support_conversations_customer" in existing_indices:
            op.drop_index(
                "ix_support_conversations_customer",
                table_name="support_conversations",
            )
        op.drop_table("support_conversations")
