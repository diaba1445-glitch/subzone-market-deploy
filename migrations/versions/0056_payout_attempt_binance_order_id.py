"""Add binance_order_id and ProdSeller funding fields to binance_payout_attempts.

Revision ID: 0056_payout_attempt_binance_order_id
Revises: 0055_user_bot_blocked_status
Create Date: 2026-10-01

Modifies:
    - binance_payout_attempts:
        - add binance_order_id VARCHAR(64) NULL (indexed)
        - add prodseller_order_id_submitted BOOLEAN NOT NULL DEFAULT FALSE
        - add prodseller_order_id_submitted_at TIMESTAMP WITH TIME ZONE NULL
        - add prodseller_deposit_approved BOOLEAN NOT NULL DEFAULT FALSE
        - add prodseller_deposit_approved_at TIMESTAMP WITH TIME ZONE NULL
        - add prodseller_credited_amount NUMERIC(18, 8) NULL
        - add prodseller_reported_balance NUMERIC(18, 8) NULL
        - add prodseller_rest_verified_balance NUMERIC(18, 8) NULL
        - add prodseller_balance_verified_at TIMESTAMP WITH TIME ZONE NULL
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0056_payout_attempt_binance_order_id"
down_revision = "0055_user_bot_blocked_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "binance_payout_attempts" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("binance_payout_attempts")}
        with op.batch_alter_table("binance_payout_attempts") as batch_op:
            if "binance_order_id" not in cols:
                batch_op.add_column(
                    sa.Column("binance_order_id", sa.String(64), nullable=True)
                )
            if "prodseller_order_id_submitted" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "prodseller_order_id_submitted",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )
            if "prodseller_order_id_submitted_at" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "prodseller_order_id_submitted_at",
                        sa.DateTime(timezone=True),
                        nullable=True,
                    )
                )
            if "prodseller_deposit_approved" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "prodseller_deposit_approved",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )
            if "prodseller_deposit_approved_at" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "prodseller_deposit_approved_at",
                        sa.DateTime(timezone=True),
                        nullable=True,
                    )
                )
            if "prodseller_credited_amount" not in cols:
                batch_op.add_column(
                    sa.Column("prodseller_credited_amount", sa.Numeric(18, 8), nullable=True)
                )
            if "prodseller_reported_balance" not in cols:
                batch_op.add_column(
                    sa.Column("prodseller_reported_balance", sa.Numeric(18, 8), nullable=True)
                )
            if "prodseller_rest_verified_balance" not in cols:
                batch_op.add_column(
                    sa.Column("prodseller_rest_verified_balance", sa.Numeric(18, 8), nullable=True)
                )
            if "prodseller_balance_verified_at" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "prodseller_balance_verified_at",
                        sa.DateTime(timezone=True),
                        nullable=True,
                    )
                )

        # Create index if it does not exist
        indexes = {idx["name"] for idx in inspector.get_indexes("binance_payout_attempts")}
        if "ix_payout_attempts_binance_order_id" not in indexes:
            op.create_index(
                "ix_payout_attempts_binance_order_id",
                "binance_payout_attempts",
                ["binance_order_id"],
            )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "binance_payout_attempts" in existing_tables:
        indexes = {idx["name"] for idx in inspector.get_indexes("binance_payout_attempts")}
        if "ix_payout_attempts_binance_order_id" in indexes:
            op.drop_index(
                "ix_payout_attempts_binance_order_id",
                table_name="binance_payout_attempts",
            )

        cols = {col["name"] for col in inspector.get_columns("binance_payout_attempts")}
        with op.batch_alter_table("binance_payout_attempts") as batch_op:
            for col_name in [
                "prodseller_balance_verified_at",
                "prodseller_rest_verified_balance",
                "prodseller_reported_balance",
                "prodseller_credited_amount",
                "prodseller_deposit_approved_at",
                "prodseller_deposit_approved",
                "prodseller_order_id_submitted_at",
                "prodseller_order_id_submitted",
                "binance_order_id",
            ]:
                if col_name in cols:
                    batch_op.drop_column(col_name)
