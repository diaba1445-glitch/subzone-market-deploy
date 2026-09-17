"""Create wallet history and reference lookup indexes.

Revision ID: 0036_wallet_history_indexes
Revises: 0035_order_ticket_refund_settlement
Create Date: 2026-09-17

Wallet Economy v2.7 — Phase 7A:
  - creates index ix_wallet_tx_customer_seq on wallet_transactions (customer_id, wallet_sequence)
  - creates index ix_wallet_tx_ref_lookup on wallet_transactions (reference_type, reference_id)
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0036_wallet_history_indexes"
down_revision = "0035_order_ticket_refund_settlement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_indexes = {ix["name"] for ix in inspector.get_indexes("wallet_transactions")}

    if "ix_wallet_tx_customer_seq" not in existing_indexes:
        op.create_index(
            "ix_wallet_tx_customer_seq",
            "wallet_transactions",
            ["customer_id", "wallet_sequence"],
        )

    if "ix_wallet_tx_ref_lookup" not in existing_indexes:
        op.create_index(
            "ix_wallet_tx_ref_lookup",
            "wallet_transactions",
            ["reference_type", "reference_id"],
        )


def downgrade() -> None:
    op.drop_index("ix_wallet_tx_ref_lookup", table_name="wallet_transactions")
    op.drop_index("ix_wallet_tx_customer_seq", table_name="wallet_transactions")
