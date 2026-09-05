"""Admin authentication, session management, and audit logging tables.

Revision ID: 0019_admin_auth_and_audit
Revises: 0018_resource_catalog_approval

Creates:
    admin_users       -- Administrator accounts for web admin dashboard
    admin_sessions    -- Server-side session records for authenticated web admins
    admin_audit_logs  -- Immutable audit trail for admin actions and security events
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0019_admin_auth_and_audit"
down_revision = "0018_resource_catalog_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # -----------------------------------------------------------------------
    # admin_users
    # -----------------------------------------------------------------------
    if "admin_users" not in existing_tables:
        op.create_table(
            "admin_users",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("username", sa.String(100), nullable=False),
            sa.Column("email", sa.String(255), nullable=True),
            sa.Column("password_hash", sa.String(255), nullable=False),
            sa.Column("role", sa.String(50), server_default="superadmin", nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_admin_users_username", "admin_users", ["username"], unique=True)
        op.create_index("ix_admin_users_email", "admin_users", ["email"], unique=True)

    # -----------------------------------------------------------------------
    # admin_sessions
    # -----------------------------------------------------------------------
    if "admin_sessions" not in existing_tables:
        op.create_table(
            "admin_sessions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("session_token_hash", sa.String(64), nullable=False),
            sa.Column("admin_user_id", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("user_agent", sa.String(500), nullable=True),
            sa.ForeignKeyConstraint(["admin_user_id"], ["admin_users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_admin_sessions_token_hash", "admin_sessions", ["session_token_hash"], unique=True)
        op.create_index("ix_admin_sessions_user_id", "admin_sessions", ["admin_user_id"], unique=False)
        op.create_index("ix_admin_sessions_expires_at", "admin_sessions", ["expires_at"], unique=False)

    # -----------------------------------------------------------------------
    # admin_audit_logs
    # -----------------------------------------------------------------------
    if "admin_audit_logs" not in existing_tables:
        op.create_table(
            "admin_audit_logs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("admin_user_id", sa.Integer(), nullable=True),
            sa.Column("action", sa.String(80), nullable=False),
            sa.Column("resource_type", sa.String(80), nullable=True),
            sa.Column("resource_id", sa.String(255), nullable=True),
            sa.Column("details", sa.JSON(), nullable=True),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["admin_user_id"], ["admin_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_admin_audit_logs_action", "admin_audit_logs", ["action"], unique=False)
        op.create_index("ix_admin_audit_logs_user_id", "admin_audit_logs", ["admin_user_id"], unique=False)
        op.create_index("ix_admin_audit_logs_created_at", "admin_audit_logs", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("admin_audit_logs")
    op.drop_table("admin_sessions")
    op.drop_table("admin_users")
