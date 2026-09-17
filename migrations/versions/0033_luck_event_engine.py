"""Create luck event and attempt engine tables (luck_events and luck_event_attempts).

Revision ID: 0033_luck_event_engine
Revises: 0032_dedicated_customer_tickets

Modifies:
    - adds composite unique constraint (id, customer_id) on customer_tickets
    - adds composite unique constraint (id, wallet_id, customer_id, currency) on wallet_transactions
    - creates table luck_events
    - creates table luck_event_attempts
    - creates composite foreign key constraints linking luck_event_attempts to user_wallets, customer_tickets, and wallet_transactions
    - creates partial unique index on wallet_tx_id in luck_event_attempts
    - creates PostgreSQL immutability trigger preventing UPDATE and DELETE on luck_event_attempts
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0033_luck_event_engine"
down_revision = "0032_dedicated_customer_tickets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Add supporting composite unique constraints if not present
    if "customer_tickets" in existing_tables:
        existing_ct_uqs = {uq["name"] for uq in inspector.get_unique_constraints("customer_tickets")}
        if "uq_customer_tickets_id_customer" not in existing_ct_uqs:
            op.create_unique_constraint(
                "uq_customer_tickets_id_customer",
                "customer_tickets",
                ["id", "customer_id"],
            )

    if "wallet_transactions" in existing_tables:
        existing_wt_uqs = {uq["name"] for uq in inspector.get_unique_constraints("wallet_transactions")}
        if "uq_wallet_tx_composite_id" not in existing_wt_uqs:
            op.create_unique_constraint(
                "uq_wallet_tx_composite_id",
                "wallet_transactions",
                ["id", "wallet_id", "customer_id", "currency"],
            )

    # 2. Table luck_events
    if "luck_events" not in existing_tables:
        op.create_table(
            "luck_events",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(128), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", sa.String(20), server_default="DRAFT", nullable=False),
            sa.Column("currency", sa.String(3), server_default="EGP", nullable=False),
            sa.Column("ticket_cost", sa.Integer(), nullable=False),
            sa.Column("prize_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("budget_cap", sa.Numeric(12, 2), nullable=False),
            sa.Column("distributed_budget", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("max_winners", sa.Integer(), nullable=True),
            sa.Column("winners_count", sa.Integer(), server_default="0", nullable=False),
            sa.Column("is_exhausted", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("win_probability_basis_points", sa.Integer(), nullable=False),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("ticket_cost > 0", name="chk_luck_event_ticket_cost_pos"),
            sa.CheckConstraint("prize_amount > 0", name="chk_luck_event_prize_amount_pos"),
            sa.CheckConstraint("budget_cap >= prize_amount", name="chk_luck_event_budget_gte_prize"),
            sa.CheckConstraint("distributed_budget >= 0", name="chk_luck_event_distributed_nonneg"),
            sa.CheckConstraint("distributed_budget <= budget_cap", name="chk_luck_event_distributed_lte_cap"),
            sa.CheckConstraint("winners_count >= 0", name="chk_luck_event_winners_count_nonneg"),
            sa.CheckConstraint("max_winners IS NULL OR max_winners > 0", name="chk_luck_event_max_winners_pos"),
            sa.CheckConstraint("max_winners IS NULL OR winners_count <= max_winners", name="chk_luck_event_winners_lte_max"),
            sa.CheckConstraint("win_probability_basis_points > 0 AND win_probability_basis_points <= 10000", name="chk_luck_event_prob_bps_valid"),
            sa.CheckConstraint("status IN ('DRAFT', 'ACTIVE', 'PAUSED', 'EXHAUSTED', 'COMPLETED', 'ARCHIVED')", name="chk_luck_event_status_valid"),
        )
        op.create_index("ix_luck_events_status", "luck_events", ["status"])

    # 3. Table luck_event_attempts
    if "luck_event_attempts" not in existing_tables:
        op.create_table(
            "luck_event_attempts",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("attempt_id", sa.String(36), nullable=False),
            sa.Column("event_id", sa.BigInteger(), sa.ForeignKey("luck_events.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("wallet_id", sa.BigInteger(), nullable=False),
            sa.Column("currency", sa.String(3), nullable=False),
            sa.Column("ticket_cost_snapshot", sa.Integer(), nullable=False),
            sa.Column("prize_amount_snapshot", sa.Numeric(12, 2), nullable=False),
            sa.Column("probability_bps_snapshot", sa.Integer(), nullable=False),
            sa.Column("tickets_burned", sa.Integer(), nullable=False),
            sa.Column("ticket_id", sa.BigInteger(), nullable=False),
            sa.Column("rng_roll", sa.Integer(), nullable=False),
            sa.Column("threshold", sa.Integer(), nullable=False),
            sa.Column("is_win", sa.Boolean(), nullable=False),
            sa.Column("prize_credited", sa.Numeric(12, 2), server_default="0.00", nullable=False),
            sa.Column("wallet_tx_id", sa.BigInteger(), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("attempt_id", name="uq_luck_event_attempt_id"),
            sa.UniqueConstraint("ticket_id", name="uq_luck_event_attempt_ticket_id"),
            sa.ForeignKeyConstraint(
                ["wallet_id", "customer_id", "currency"],
                ["user_wallets.id", "user_wallets.customer_id", "user_wallets.currency"],
                name="fk_luck_attempt_wallet_composite",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["ticket_id", "customer_id"],
                ["customer_tickets.id", "customer_tickets.customer_id"],
                name="fk_luck_attempt_ticket_composite",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["wallet_tx_id", "wallet_id", "customer_id", "currency"],
                ["wallet_transactions.id", "wallet_transactions.wallet_id", "wallet_transactions.customer_id", "wallet_transactions.currency"],
                name="fk_luck_attempt_wallet_tx_composite",
                ondelete="RESTRICT",
            ),
            sa.CheckConstraint("rng_roll >= 1 AND rng_roll <= 10000", name="chk_luck_attempt_roll_range"),
            sa.CheckConstraint("threshold >= 1 AND threshold <= 10000", name="chk_luck_attempt_threshold_range"),
            sa.CheckConstraint("tickets_burned > 0", name="chk_luck_attempt_tickets_burned_pos"),
            sa.CheckConstraint("prize_credited >= 0", name="chk_luck_attempt_prize_nonneg"),
            sa.CheckConstraint(
                "(is_win = TRUE AND prize_credited > 0 AND wallet_tx_id IS NOT NULL) OR "
                "(is_win = FALSE AND prize_credited = 0 AND wallet_tx_id IS NULL)",
                name="chk_luck_attempt_win_prize_parity",
            ),
        )
        op.create_index("ix_luck_event_attempts_attempt_id", "luck_event_attempts", ["attempt_id"])
        op.create_index("ix_luck_event_attempts_event_id", "luck_event_attempts", ["event_id"])
        op.create_index("ix_luck_event_attempts_customer_id", "luck_event_attempts", ["customer_id"])
        op.create_index("ix_luck_event_attempts_wallet_id", "luck_event_attempts", ["wallet_id"])

        # Partial unique index for wallet_tx_id
        op.create_index(
            "uq_luck_event_attempt_wallet_tx",
            "luck_event_attempts",
            ["wallet_tx_id"],
            unique=True,
            postgresql_where=sa.text("wallet_tx_id IS NOT NULL"),
            sqlite_where=sa.text("wallet_tx_id IS NOT NULL"),
        )

    # 4. PostgreSQL Immutability Trigger (Layer 4)
    if conn.dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_luck_event_attempts_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'PERMISSION DENIED: luck_event_attempts is an immutable append-only ledger. Row mutations and deletions are prohibited.'
                USING ERRCODE = '23506';
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS trg_luck_event_attempts_immutable ON luck_event_attempts;
            CREATE TRIGGER trg_luck_event_attempts_immutable
            BEFORE UPDATE OR DELETE ON luck_event_attempts
            FOR EACH ROW
            EXECUTE FUNCTION prevent_luck_event_attempts_mutation();
            """
        )


def downgrade() -> None:
    conn = op.get_bind()

    if conn.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_luck_event_attempts_immutable ON luck_event_attempts;")
        op.execute("DROP FUNCTION IF EXISTS prevent_luck_event_attempts_mutation();")

    op.drop_index("uq_luck_event_attempt_wallet_tx", table_name="luck_event_attempts")
    op.drop_table("luck_event_attempts")
    op.drop_table("luck_events")

    if conn.dialect.name != "sqlite":
        op.drop_constraint("uq_wallet_tx_composite_id", "wallet_transactions", type_="unique")
        op.drop_constraint("uq_customer_tickets_id_customer", "customer_tickets", type_="unique")
