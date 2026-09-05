"""Telegram-to-Web Admin Dashboard authentication ticket table and admin telegram mapping.

Revision ID: 0020_admin_telegram_login_ticket
Revises: 0019_admin_auth_and_audit

Creates:
    admin_telegram_login_tickets -- Short-lived, single-use hashed login tickets for Telegram admins
Adds:
    admin_users.telegram_user_id -- Deterministic mapping between Telegram admin user ID and AdminUser account
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0020_admin_telegram_login_ticket"
down_revision = "0019_admin_auth_and_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Add telegram_user_id column to admin_users if not present
    if "admin_users" in existing_tables:
        existing_cols = {col["name"] for col in inspector.get_columns("admin_users")}
        if "telegram_user_id" not in existing_cols:
            op.add_column("admin_users", sa.Column("telegram_user_id", sa.BigInteger(), nullable=True))
            op.create_index("ix_admin_users_telegram_user_id", "admin_users", ["telegram_user_id"], unique=True)

    # 2. Create admin_telegram_login_tickets table if not present
    if "admin_telegram_login_tickets" not in existing_tables:
        op.create_table(
            "admin_telegram_login_tickets",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("ticket_hash", sa.String(64), nullable=False),
            sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
            sa.Column("admin_user_id", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["admin_user_id"], ["admin_users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_admin_tg_tickets_ticket_hash", "admin_telegram_login_tickets", ["ticket_hash"], unique=True)
        op.create_index("ix_admin_tg_tickets_expires_at", "admin_telegram_login_tickets", ["expires_at"], unique=False)
        op.create_index("ix_admin_tg_tickets_tg_uid", "admin_telegram_login_tickets", ["telegram_user_id"], unique=False)
        op.create_index("ix_admin_tg_tickets_admin_uid", "admin_telegram_login_tickets", ["admin_user_id"], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "admin_telegram_login_tickets" in existing_tables:
        op.drop_table("admin_telegram_login_tickets")

    if "admin_users" in existing_tables:
        existing_cols = {col["name"] for col in inspector.get_columns("admin_users")}
        if "telegram_user_id" in existing_cols:
            op.drop_index("ix_admin_users_telegram_user_id", table_name="admin_users")
            op.drop_column("admin_users", "telegram_user_id")
