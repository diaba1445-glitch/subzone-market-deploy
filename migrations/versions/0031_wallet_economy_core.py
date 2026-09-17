"""Create core wallet economy tables (user_wallets and wallet_transactions).

Revision ID: 0031_wallet_economy_core
Revises: 0030_promotional_campaigns_and_raffle_engine

Modifies:
    - creates table user_wallets
    - creates table wallet_transactions
    - creates composite relational foreign key (wallet_id, customer_id, currency)
    - creates partial unique index for idempotency
    - creates PostgreSQL immutability trigger preventing UPDATE and DELETE on wallet_transactions
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0031_wallet_economy_core"
down_revision = "0030_promotional_campaigns_and_raffle_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. user_wallets
    if "user_wallets" not in existing_tables:
        op.create_table(
            "user_wallets",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("currency", sa.String(3), server_default="EGP", nullable=False),
            sa.Column("balance", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("locked_balance", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("total_earned", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("total_spent", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("total_withdrawn", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("next_sequence", sa.BigInteger(), server_default="1", nullable=False),
            sa.Column("status", sa.String(20), server_default="ACTIVE", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("customer_id", "currency", name="uq_user_wallets_customer_currency"),
            sa.UniqueConstraint("id", "customer_id", "currency", name="uq_user_wallets_composite"),
            sa.CheckConstraint("balance >= 0", name="chk_user_wallets_balance_nonneg"),
            sa.CheckConstraint("locked_balance >= 0", name="chk_user_wallets_locked_nonneg"),
            sa.CheckConstraint("total_earned >= 0", name="chk_user_wallets_earned_nonneg"),
            sa.CheckConstraint("total_spent >= 0", name="chk_user_wallets_spent_nonneg"),
            sa.CheckConstraint("total_withdrawn >= 0", name="chk_user_wallets_withdrawn_nonneg"),
            sa.CheckConstraint("next_sequence >= 1", name="chk_user_wallets_next_seq_pos"),
        )
        op.create_index("ix_user_wallets_customer_id", "user_wallets", ["customer_id"])

    # 2. wallet_transactions
    if "wallet_transactions" not in existing_tables:
        op.create_table(
            "wallet_transactions",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("wallet_id", sa.BigInteger(), nullable=False),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("currency", sa.String(3), server_default="EGP", nullable=False),
            sa.Column("wallet_sequence", sa.BigInteger(), nullable=False),
            sa.Column("available_delta", sa.Numeric(12, 2), nullable=False),
            sa.Column("locked_delta", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("balance_after", sa.Numeric(12, 2), nullable=False),
            sa.Column("locked_balance_after", sa.Numeric(12, 2), nullable=False),
            sa.Column("type", sa.String(32), nullable=False),
            sa.Column("reference_type", sa.String(64), nullable=False),
            sa.Column("reference_id", sa.String(128), nullable=False),
            sa.Column("idempotency_key", sa.String(128), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(
                ["wallet_id", "customer_id", "currency"],
                ["user_wallets.id", "user_wallets.customer_id", "user_wallets.currency"],
                name="fk_wallet_tx_wallet_composite",
                ondelete="RESTRICT",
            ),
            sa.UniqueConstraint("wallet_id", "wallet_sequence", name="uq_wallet_tx_sequence"),
            sa.UniqueConstraint("reference_type", "reference_id", "type", name="uq_wallet_tx_reference_type"),
            sa.CheckConstraint("available_delta != 0 OR locked_delta != 0", name="chk_wallet_tx_nonzero_delta"),
            sa.CheckConstraint("balance_after >= 0", name="chk_wallet_tx_balance_after_nonneg"),
            sa.CheckConstraint("locked_balance_after >= 0", name="chk_wallet_tx_locked_after_nonneg"),
        )
        op.create_index("ix_wallet_transactions_wallet_id", "wallet_transactions", ["wallet_id"])
        op.create_index("ix_wallet_transactions_customer_id", "wallet_transactions", ["customer_id"])
        op.create_index("ix_wallet_transactions_type", "wallet_transactions", ["type"])

        # Partial unique index for idempotency
        op.create_index(
            "uq_wallet_tx_wallet_idempotency",
            "wallet_transactions",
            ["wallet_id", "idempotency_key"],
            unique=True,
            postgresql_where=sa.text("idempotency_key IS NOT NULL"),
            sqlite_where=sa.text("idempotency_key IS NOT NULL"),
        )

    # 3. PostgreSQL Immutability Trigger (Layer 4)
    if conn.dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_wallet_ledger_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'PERMISSION DENIED: wallet_transactions is an immutable append-only ledger. Row mutations and deletions are prohibited.'
                USING ERRCODE = '23506';
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS trg_wallet_transactions_immutable ON wallet_transactions;
            CREATE TRIGGER trg_wallet_transactions_immutable
            BEFORE UPDATE OR DELETE ON wallet_transactions
            FOR EACH ROW
            EXECUTE FUNCTION prevent_wallet_ledger_mutation();
            """
        )


def downgrade() -> None:
    conn = op.get_bind()

    if conn.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_wallet_transactions_immutable ON wallet_transactions;")
        op.execute("DROP FUNCTION IF EXISTS prevent_wallet_ledger_mutation();")

    op.drop_table("wallet_transactions")
    op.drop_table("user_wallets")
