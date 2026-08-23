"""Phase 1.1 -- Support Relay: Forum Topic per conversation

Revision ID: 0008_support_forum_topics
Revises: 0007_support_relay

Adds:
    support_conversations.support_topic_id  (BigInteger, nullable)
        -- Telegram Forum Topic message_thread_id.
        -- NULL for conversations created before Forum Topics were enabled.
        -- NULL when the support chat is a plain group (not a Forum supergroup).
"""

from alembic import op
import sqlalchemy as sa

revision = "0008_support_forum_topics"
down_revision = "0007_support_relay"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    columns = {c["name"] for c in inspector.get_columns("support_conversations")}

    if "support_topic_id" not in columns:
        op.add_column(
            "support_conversations",
            sa.Column("support_topic_id", sa.BigInteger(), nullable=True),
        )
        op.create_index(
            "ix_support_conversations_topic",
            "support_conversations",
            ["support_topic_id"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    columns = {c["name"] for c in inspector.get_columns("support_conversations")}

    if "support_topic_id" in columns:
        existing_indices = {
            idx["name"] for idx in inspector.get_indexes("support_conversations")
        }
        if "ix_support_conversations_topic" in existing_indices:
            op.drop_index(
                "ix_support_conversations_topic",
                table_name="support_conversations",
            )
        op.drop_column("support_conversations", "support_topic_id")
