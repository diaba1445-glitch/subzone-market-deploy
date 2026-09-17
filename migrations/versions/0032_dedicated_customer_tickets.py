"""Create dedicated customer ticket architecture (customer_ticket_balances and customer_tickets).

Revision ID: 0032_dedicated_customer_tickets
Revises: 0031_wallet_economy_core

Modifies:
    - creates table customer_ticket_balances
    - creates table customer_tickets
    - creates unique constraint (source_type, source_id) for single-use business sources
    - creates unique constraint (customer_id, ticket_sequence) for unbroken per-customer sequence
    - creates PostgreSQL immutability trigger preventing UPDATE and DELETE on customer_tickets
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0032_dedicated_customer_tickets"
down_revision = "0031_wallet_economy_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. customer_ticket_balances
    if "customer_ticket_balances" not in existing_tables:
        op.create_table(
            "customer_ticket_balances",
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("available_tickets", sa.Integer(), server_default="0", nullable=False),
            sa.Column("total_earned_tickets", sa.Integer(), server_default="0", nullable=False),
            sa.Column("total_spent_tickets", sa.Integer(), server_default="0", nullable=False),
            sa.Column("next_sequence", sa.BigInteger(), server_default="1", nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("available_tickets >= 0", name="chk_ticket_balance_available_nonneg"),
            sa.CheckConstraint("total_earned_tickets >= 0", name="chk_ticket_balance_earned_nonneg"),
            sa.CheckConstraint("total_spent_tickets >= 0", name="chk_ticket_balance_spent_nonneg"),
            sa.CheckConstraint("next_sequence >= 1", name="chk_ticket_balance_next_seq_pos"),
            sa.CheckConstraint("available_tickets = total_earned_tickets - total_spent_tickets", name="chk_ticket_balance_equality"),
        )

    # 2. customer_tickets
    if "customer_tickets" not in existing_tables:
        op.create_table(
            "customer_tickets",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("ticket_sequence", sa.BigInteger(), nullable=False),
            sa.Column("delta", sa.Integer(), nullable=False),
            sa.Column("balance_after", sa.Integer(), nullable=False),
            sa.Column("source_type", sa.String(32), nullable=False),
            sa.Column("source_id", sa.String(128), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("customer_id", "ticket_sequence", name="uq_customer_ticket_sequence"),
            sa.UniqueConstraint("source_type", "source_id", name="uq_customer_ticket_source"),
            sa.CheckConstraint("delta != 0", name="chk_customer_ticket_nonzero_delta"),
            sa.CheckConstraint("balance_after >= 0", name="chk_customer_ticket_balance_after_nonneg"),
        )
        op.create_index("ix_customer_tickets_customer_id", "customer_tickets", ["customer_id"])
        op.create_index("ix_customer_tickets_source_type", "customer_tickets", ["source_type"])

    # 3. PostgreSQL Immutability Trigger (Layer 4)
    if conn.dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_customer_tickets_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'PERMISSION DENIED: customer_tickets is an immutable append-only ledger. Row mutations and deletions are prohibited.'
                USING ERRCODE = '23506';
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS trg_customer_tickets_immutable ON customer_tickets;
            CREATE TRIGGER trg_customer_tickets_immutable
            BEFORE UPDATE OR DELETE ON customer_tickets
            FOR EACH ROW
            EXECUTE FUNCTION prevent_customer_tickets_mutation();
            """
        )


def downgrade() -> None:
    conn = op.get_bind()

    if conn.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_customer_tickets_immutable ON customer_tickets;")
        op.execute("DROP FUNCTION IF EXISTS prevent_customer_tickets_mutation();")

    op.drop_table("customer_tickets")
    op.drop_table("customer_ticket_balances")
