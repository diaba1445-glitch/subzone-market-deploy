"""Create order ticket refund settlements architecture.

Revision ID: 0035_order_ticket_refund_settlement
Revises: 0034_luck_event_notifications_index
Create Date: 2026-09-17

Wallet Economy v2.7 — Phase 6:
  - creates table order_ticket_refund_settlements
  - adds check constraints for non-negativity and mathematical parity
  - creates index on customer_id
  - creates PostgreSQL immutability trigger preventing UPDATE and DELETE
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0035_order_ticket_refund_settlement"
down_revision = "0034_luck_event_notifications_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "order_ticket_refund_settlements" not in existing_tables:
        op.create_table(
            "order_ticket_refund_settlements",
            sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("original_earned_tickets", sa.Integer(), nullable=False),
            sa.Column("clawback_tickets", sa.Integer(), nullable=False),
            sa.Column("unrecovered_tickets", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="SETTLED"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("original_earned_tickets >= 0", name="chk_refund_settle_original_nonneg"),
            sa.CheckConstraint("clawback_tickets >= 0", name="chk_refund_settle_clawback_nonneg"),
            sa.CheckConstraint("unrecovered_tickets >= 0", name="chk_refund_settle_unrecovered_nonneg"),
            sa.CheckConstraint("clawback_tickets + unrecovered_tickets = original_earned_tickets", name="chk_refund_settle_math_parity"),
        )
        op.create_index(
            "ix_order_ticket_refund_settlements_customer_id",
            "order_ticket_refund_settlements",
            ["customer_id"],
        )

    if conn.dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_order_ticket_refund_settlements_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'PERMISSION DENIED: order_ticket_refund_settlements is an immutable settlement ledger. Row mutations and deletions are prohibited.'
                USING ERRCODE = '23506';
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS trg_order_ticket_refund_settlements_immutable ON order_ticket_refund_settlements;
            CREATE TRIGGER trg_order_ticket_refund_settlements_immutable
            BEFORE UPDATE OR DELETE ON order_ticket_refund_settlements
            FOR EACH ROW
            EXECUTE FUNCTION prevent_order_ticket_refund_settlements_mutation();
            """
        )


def downgrade() -> None:
    conn = op.get_bind()

    if conn.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_order_ticket_refund_settlements_immutable ON order_ticket_refund_settlements;")
        op.execute("DROP FUNCTION IF EXISTS prevent_order_ticket_refund_settlements_mutation();")

    op.drop_index("ix_order_ticket_refund_settlements_customer_id", table_name="order_ticket_refund_settlements")
    op.drop_table("order_ticket_refund_settlements")
