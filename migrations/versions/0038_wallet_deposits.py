"""Create wallet_deposits table with lifecycle constraints, indexes, and foreign keys.

Revision ID: 0038_wallet_deposits
Revises: 0037_withdrawal_requests
Create Date: 2026-09-18

Wallet Deposit via Payment Gateway:
  - creates table wallet_deposits with lifecycle CHECK constraints
  - creates unique constraints and partial indexes for gateway transaction/reference
  - links to users, user_wallets, and wallet_transactions
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision = "0038_wallet_deposits"
down_revision = "0037_withdrawal_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "wallet_deposits" not in existing_tables:
        op.create_table(
            "wallet_deposits",
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("internal_deposit_id", sa.String(40), nullable=False),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("wallet_id", sa.BigInteger(), sa.ForeignKey("user_wallets.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("currency", sa.String(3), server_default="EGP", nullable=False),
            sa.Column("status", sa.String(32), server_default="PENDING", nullable=False),
            sa.Column("wallet_method", sa.String(20), nullable=False),
            sa.Column("wallet_number_last4", sa.String(4), nullable=False),
            sa.Column("gateway_transaction_id", sa.String(255), nullable=True),
            sa.Column("gateway_reference", sa.String(255), nullable=True),
            sa.Column("provider_status", sa.String(40), nullable=True),
            sa.Column("raw_response", sa.JSON(), nullable=True),
            sa.Column("client_idempotency_key", sa.String(64), nullable=False),
            sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column("wallet_tx_id", sa.BigInteger(), sa.ForeignKey("wallet_transactions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),

            # Lifecycle & Invariant CHECK Constraints
            sa.CheckConstraint("amount > 0.00", name="chk_deposit_amount_positive"),
            sa.CheckConstraint("currency = 'EGP'", name="chk_deposit_currency_egp"),
            sa.CheckConstraint(
                "status IN ('PENDING', 'COMPLETED', 'FAILED', 'CANCELLED')",
                name="chk_deposit_status_valid",
            ),
            sa.CheckConstraint(
                "wallet_method IN ('vf_cash', 'or_cash', 'et_cash')",
                name="chk_deposit_wallet_method",
            ),
            sa.UniqueConstraint("internal_deposit_id", name="uq_deposit_internal_id"),
            sa.UniqueConstraint("client_idempotency_key", name="uq_deposit_idempotency"),
        )

        # Standard Indexes
        op.create_index("ix_wallet_deposits_customer_id", "wallet_deposits", ["customer_id"])
        op.create_index("ix_wallet_deposits_wallet_id", "wallet_deposits", ["wallet_id"])
        op.create_index("ix_wallet_deposits_status", "wallet_deposits", ["status"])
        op.create_index("ix_wallet_deposits_created_at", "wallet_deposits", ["created_at"])

        # Partial Unique Indexes for Gateway Transaction & Reference
        if is_postgres:
            op.execute(
                "CREATE UNIQUE INDEX uq_deposit_gateway_tx ON wallet_deposits (gateway_transaction_id) "
                "WHERE gateway_transaction_id IS NOT NULL;"
            )
            op.execute(
                "CREATE UNIQUE INDEX uq_deposit_gateway_ref ON wallet_deposits (gateway_reference) "
                "WHERE gateway_reference IS NOT NULL;"
            )
        else:
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_deposit_gateway_tx ON wallet_deposits (gateway_transaction_id) "
                "WHERE gateway_transaction_id IS NOT NULL;"
            )
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_deposit_gateway_ref ON wallet_deposits (gateway_reference) "
                "WHERE gateway_reference IS NOT NULL;"
            )


def downgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if is_postgres:
        op.execute("DROP INDEX IF EXISTS uq_deposit_gateway_ref;")
        op.execute("DROP INDEX IF EXISTS uq_deposit_gateway_tx;")

    if "wallet_deposits" in existing_tables:
        op.drop_table("wallet_deposits")
