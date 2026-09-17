"""Create withdrawal_requests table with lifecycle constraints, indexes, and immutability trigger.

Revision ID: 0037_withdrawal_requests
Revises: 0036_wallet_history_indexes
Create Date: 2026-09-17

Wallet Economy v2.7 — Phase 7B:
  - creates table withdrawal_requests with 12 lifecycle CHECK constraints
  - creates unique constraints and partial indexes
  - creates destination immutability trigger trg_prevent_withdrawal_destination_update
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision = "0037_withdrawal_requests"
down_revision = "0036_wallet_history_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "withdrawal_requests" not in existing_tables:
        op.create_table(
            "withdrawal_requests",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("internal_withdrawal_id", sa.String(40), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("wallet_id", sa.BigInteger(), sa.ForeignKey("user_wallets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), server_default="EGP", nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("destination_type", sa.String(32), nullable=False),
        sa.Column("destination_account", sa.String(128), nullable=False),
        sa.Column("client_idempotency_key", sa.String(64), nullable=False),
        sa.Column("external_payout_reference", sa.String(256), nullable=True),
        sa.Column("admin_notes", sa.Text(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("provider_status", sa.String(64), nullable=True),
        sa.Column("processed_by_admin_id", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("processing_claimed_by_admin_id", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("processing_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_generation", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),

        # Lifecycle & Invariant CHECK Constraints
        sa.CheckConstraint("amount > 0.00", name="chk_withdrawal_amount_positive"),
        sa.CheckConstraint("currency = 'EGP'", name="chk_withdrawal_currency_egp"),
        sa.CheckConstraint(
            "status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'PROCESSING', 'PAID', 'FAILED', 'CANCELLED')",
            name="chk_withdrawal_status_valid",
        ),
        sa.CheckConstraint(
            "destination_type IN ('vodafone_cash', 'instapay', 'bank_account')",
            name="chk_withdrawal_destination_type",
        ),
        sa.CheckConstraint(
            "(status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0) "
            "OR (status != 'PAID' AND external_payout_reference IS NULL)",
            name="chk_withdrawal_external_reference_state",
        ),
        sa.CheckConstraint(
            "(status = 'FAILED' AND failure_reason IS NOT NULL AND length(trim(failure_reason)) > 0) "
            "OR (status != 'FAILED')",
            name="chk_withdrawal_failed_reason_mandatory",
        ),
        sa.CheckConstraint(
            "(status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) "
            "OR (status NOT IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)",
            name="chk_withdrawal_terminal_at_consistency",
        ),
        sa.CheckConstraint(
            "(status = 'PAID' AND paid_at IS NOT NULL) "
            "OR (status != 'PAID' AND paid_at IS NULL)",
            name="chk_withdrawal_paid_at_consistency",
        ),
        sa.CheckConstraint(
            "(status IN ('APPROVED', 'PROCESSING', 'PAID', 'FAILED') AND approved_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'REJECTED', 'CANCELLED') AND approved_at IS NULL)",
            name="chk_withdrawal_approved_at_consistency",
        ),
        sa.CheckConstraint(
            "(status IN ('PROCESSING', 'PAID', 'FAILED') AND dispatched_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'CANCELLED') AND dispatched_at IS NULL)",
            name="chk_withdrawal_dispatched_at_consistency",
        ),
        sa.CheckConstraint(
            "(status = 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NOT NULL "
            "AND processing_claimed_at IS NOT NULL "
            "AND claim_expires_at IS NOT NULL) "
            "OR (status != 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NULL "
            "AND processing_claimed_at IS NULL "
            "AND claim_expires_at IS NULL)",
            name="chk_withdrawal_claim_state_consistency",
        ),
        sa.CheckConstraint(
            "(status = 'CANCELLED' AND processed_by_admin_id IS NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'PROCESSING') AND processed_by_admin_id IS NULL) "
            "OR (status IN ('PAID', 'FAILED', 'REJECTED') AND processed_by_admin_id IS NOT NULL)",
            name="chk_withdrawal_processed_admin_consistency",
        ),
        sa.UniqueConstraint("internal_withdrawal_id", name="uq_withdrawal_internal_id"),
        sa.UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency"),
    )

        # Standard Indexes
        op.create_index("ix_withdrawal_requests_customer_id", "withdrawal_requests", ["customer_id"])
        op.create_index("ix_withdrawal_requests_wallet_id", "withdrawal_requests", ["wallet_id"])
        op.create_index("ix_withdrawal_requests_status", "withdrawal_requests", ["status"])

        if is_postgres:
            # PostgreSQL-specific descending and partial indexes
            op.execute("CREATE INDEX ix_withdrawal_requests_created_at ON withdrawal_requests (created_at DESC);")
            op.execute(
                "CREATE INDEX ix_withdrawal_requests_terminal_at ON withdrawal_requests (customer_id, terminal_at DESC) "
                "WHERE terminal_at IS NOT NULL;"
            )
            op.execute(
                "CREATE INDEX ix_withdrawal_requests_active_claim ON withdrawal_requests (processing_claimed_by_admin_id, claim_expires_at) "
                "WHERE status = 'PROCESSING';"
            )
            op.execute(
                "CREATE UNIQUE INDEX uq_withdrawal_external_payout_ref ON withdrawal_requests (external_payout_reference) "
                "WHERE external_payout_reference IS NOT NULL;"
            )

            # Trigger: Destination Immutability (Protects ONLY destination fields)
            op.execute(
                """
                CREATE OR REPLACE FUNCTION trg_prevent_withdrawal_destination_update_fn()
                RETURNS TRIGGER AS $$
                BEGIN
                    IF (OLD.destination_type IS DISTINCT FROM NEW.destination_type 
                        OR OLD.destination_account IS DISTINCT FROM NEW.destination_account) THEN
                        RAISE EXCEPTION 'Withdrawal destination is strictly immutable after creation.';
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
            op.execute(
                """
                CREATE TRIGGER trg_prevent_withdrawal_destination_update
                BEFORE UPDATE ON withdrawal_requests
                FOR EACH ROW EXECUTE FUNCTION trg_prevent_withdrawal_destination_update_fn();
                """
            )
        else:
            op.create_index("ix_withdrawal_requests_created_at", "withdrawal_requests", ["created_at"])
    else:
        if is_postgres:
            op.execute("CREATE INDEX IF NOT EXISTS ix_withdrawal_requests_created_at ON withdrawal_requests (created_at DESC);")
            op.execute(
                "CREATE INDEX IF NOT EXISTS ix_withdrawal_requests_terminal_at ON withdrawal_requests (customer_id, terminal_at DESC) "
                "WHERE terminal_at IS NOT NULL;"
            )
            op.execute(
                "CREATE INDEX IF NOT EXISTS ix_withdrawal_requests_active_claim ON withdrawal_requests (processing_claimed_by_admin_id, claim_expires_at) "
                "WHERE status = 'PROCESSING';"
            )
            op.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_withdrawal_external_payout_ref ON withdrawal_requests (external_payout_reference) "
                "WHERE external_payout_reference IS NOT NULL;"
            )
            op.execute(
                """
                CREATE OR REPLACE FUNCTION trg_prevent_withdrawal_destination_update_fn()
                RETURNS TRIGGER AS $$
                BEGIN
                    IF (OLD.destination_type IS DISTINCT FROM NEW.destination_type 
                        OR OLD.destination_account IS DISTINCT FROM NEW.destination_account) THEN
                        RAISE EXCEPTION 'Withdrawal destination is strictly immutable after creation.';
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
            op.execute(
                """
                DROP TRIGGER IF EXISTS trg_prevent_withdrawal_destination_update ON withdrawal_requests;
                CREATE TRIGGER trg_prevent_withdrawal_destination_update
                BEFORE UPDATE ON withdrawal_requests
                FOR EACH ROW EXECUTE FUNCTION trg_prevent_withdrawal_destination_update_fn();
                """
            )


def downgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if is_postgres:
        op.execute("DROP TRIGGER IF EXISTS trg_prevent_withdrawal_destination_update ON withdrawal_requests;")
        op.execute("DROP FUNCTION IF EXISTS trg_prevent_withdrawal_destination_update_fn();")
        op.execute("DROP INDEX IF EXISTS uq_withdrawal_external_payout_ref;")
        op.execute("DROP INDEX IF EXISTS ix_withdrawal_requests_active_claim;")
        op.execute("DROP INDEX IF EXISTS ix_withdrawal_requests_terminal_at;")
        op.execute("DROP INDEX IF EXISTS ix_withdrawal_requests_created_at;")

    if "withdrawal_requests" in existing_tables:
        op.drop_table("withdrawal_requests")
