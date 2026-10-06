"""Add auto_broadcast flag to broadcast_presets table.

Revision ID: 0059_preset_auto_broadcast
Revises: 0058_product_group_routing
Create Date: 2026-10-06

Modifies:
    - broadcast_presets:
        - add auto_broadcast BOOLEAN NOT NULL DEFAULT FALSE
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0059_preset_auto_broadcast"
down_revision = "0058_product_group_routing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "broadcast_presets" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("broadcast_presets")}
        if "auto_broadcast" not in cols:
            with op.batch_alter_table("broadcast_presets") as batch_op:
                batch_op.add_column(
                    sa.Column(
                        "auto_broadcast",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "broadcast_presets" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("broadcast_presets")}
        if "auto_broadcast" in cols:
            with op.batch_alter_table("broadcast_presets") as batch_op:
                batch_op.drop_column("auto_broadcast")
