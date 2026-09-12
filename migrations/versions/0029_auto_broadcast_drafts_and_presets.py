"""Create broadcast_presets and broadcast_drafts tables.

Revision ID: 0029_auto_broadcast_drafts_and_presets
Revises: 0028_promocode_exhausted_message

Modifies:
    - creates table broadcast_presets
    - creates table broadcast_drafts
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0029_auto_broadcast_drafts_and_presets"
down_revision = "0028_promocode_exhausted_message"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "broadcast_presets" not in existing_tables:
        op.create_table(
            "broadcast_presets",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("event_type", sa.String(50), nullable=False, unique=True),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("template_text", sa.Text(), nullable=False),
            sa.Column("button_text_template", sa.String(100), server_default="🛒 Order Now", nullable=False),
            sa.Column("is_enabled", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_broadcast_presets_event_type",
            "broadcast_presets",
            ["event_type"],
            unique=True,
        )

    if "broadcast_drafts" not in existing_tables:
        op.create_table(
            "broadcast_drafts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("event_type", sa.String(50), nullable=False),
            sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(30), server_default="PENDING_APPROVAL", nullable=False),
            sa.Column("message_text", sa.Text(), nullable=False),
            sa.Column("image_url", sa.String(500), nullable=True),
            sa.Column("button_text", sa.String(100), nullable=True),
            sa.Column("button_url", sa.String(500), nullable=True),
            sa.Column("snapshot_data", sa.JSON(), nullable=False),
            sa.Column("sent_stats", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        )
        op.create_index("ix_broadcast_drafts_status", "broadcast_drafts", ["status"])
        op.create_index("ix_broadcast_drafts_product_id", "broadcast_drafts", ["product_id"])
        op.create_index("ix_broadcast_drafts_event_type", "broadcast_drafts", ["event_type"])
        op.create_index("ix_broadcast_drafts_created_at", "broadcast_drafts", ["created_at"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "broadcast_drafts" in existing_tables:
        op.drop_table("broadcast_drafts")

    if "broadcast_presets" in existing_tables:
        op.drop_table("broadcast_presets")
