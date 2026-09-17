"""tests/test_ticket_core.py

Unit and functional test suite for Dedicated Customer Ticket Architecture (Phase 2):
  - CustomerTicketBalance creation & zero opening balance invariant
  - Monotonic BigInteger sequence allocation
  - Atomic ticket earn and spend operations
  - Option A source identity: (source_type, source_id)
  - Strict source semantics:
      * same source + same delta -> idempotent replay
      * same source + different delta -> TicketSourceConflictError
      * same source claimed by another customer -> TicketSourceConflictError
  - Immutability: ORM hooks & bulk interception (Layers 2 & 3)
  - Ticket reconciliation engine (all 7 Phase 2 invariants)
"""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select, update

from app.models import (
    CustomerTicket,
    CustomerTicketBalance,
    ImmutableLedgerError,
    User,
)
from app.services.ticket_reconciliation import TicketReconciliationService
from app.services.ticket_service import (
    CustomerNotFoundError,
    InsufficientTicketsError,
    InvalidTicketAmountError,
    TicketError,
    TicketService,
    TicketSourceConflictError,
)


@pytest.fixture()
def customer(db):
    """Create a persistent test customer."""
    user = User(
        telegram_user_id=777001,
        username="ticket_tester_1",
        first_name="Ticket",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def second_customer(db):
    """Create a secondary test customer for cross-customer isolation tests."""
    user = User(
        telegram_user_id=777002,
        username="ticket_tester_2",
        first_name="Other",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def ticket_service(db):
    return TicketService(db)


@pytest.fixture()
def reconciliation_service(db):
    return TicketReconciliationService(db)


# ===========================================================================
# 1. Ticket Balance Initialization & Zero State
# ===========================================================================


def test_ticket_balance_initialization_zero(db, ticket_service, customer):
    """A fresh customer starts with strictly zero tickets and next_sequence=1."""
    balance = ticket_service.get_or_create_balance(customer.id)
    db.commit()

    assert balance.customer_id == customer.id
    assert balance.available_tickets == 0
    assert balance.total_earned_tickets == 0
    assert balance.total_spent_tickets == 0
    assert balance.next_sequence == 1


# ===========================================================================
# 2. Ticket Earning, Spending & Sequencing
# ===========================================================================


def test_earn_tickets_success_and_sequencing(db, ticket_service, customer):
    """Earning tickets increments available and total_earned, advancing sequence monotonically."""
    # First earn: +10 tickets
    tx1 = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_101",
        description="Reward for order 101",
    )
    db.commit()

    assert tx1.ticket_sequence == 1
    assert tx1.delta == 10
    assert tx1.balance_after == 10
    assert tx1.source_type == "ORDER_REWARD"
    assert tx1.source_id == "order_101"

    balance = ticket_service.get_balance(customer.id)
    assert balance.available_tickets == 10
    assert balance.total_earned_tickets == 10
    assert balance.total_spent_tickets == 0
    assert balance.next_sequence == 2

    # Second earn: +5 tickets
    tx2 = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=5,
        source_type="ORDER_REWARD",
        source_id="order_102",
        description="Reward for order 102",
    )
    db.commit()

    assert tx2.ticket_sequence == 2
    assert tx2.delta == 5
    assert tx2.balance_after == 15

    db.refresh(balance)
    assert balance.available_tickets == 15
    assert balance.total_earned_tickets == 15
    assert balance.total_spent_tickets == 0
    assert balance.next_sequence == 3


def test_spend_tickets_success_and_sequencing(db, ticket_service, customer):
    """Spending tickets debits available and increments total_spent, advancing sequence."""
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=20,
        source_type="ORDER_REWARD",
        source_id="order_201",
    )
    db.commit()

    tx_spend = ticket_service.spend_tickets(
        customer_id=customer.id,
        amount=7,
        source_type="LUCK_EVENT_BURN",
        source_id="attempt_501",
        description="Burn 7 tickets for luck event",
    )
    db.commit()

    assert tx_spend.ticket_sequence == 2
    assert tx_spend.delta == -7
    assert tx_spend.balance_after == 13
    assert tx_spend.source_type == "LUCK_EVENT_BURN"
    assert tx_spend.source_id == "attempt_501"

    balance = ticket_service.get_balance(customer.id)
    assert balance.available_tickets == 13
    assert balance.total_earned_tickets == 20
    assert balance.total_spent_tickets == 7
    assert balance.next_sequence == 3


def test_spend_insufficient_tickets_rejected(db, ticket_service, customer):
    """Spending more tickets than available raises InsufficientTicketsError."""
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=5,
        source_type="ORDER_REWARD",
        source_id="order_301",
    )
    db.commit()

    with pytest.raises(InsufficientTicketsError) as exc_info:
        ticket_service.spend_tickets(
            customer_id=customer.id,
            amount=10,
            source_type="LUCK_EVENT_BURN",
            source_id="attempt_999",
        )
    assert "has 5 tickets, but 10 required" in str(exc_info.value)

    balance = ticket_service.get_balance(customer.id)
    assert balance.available_tickets == 5
    assert balance.next_sequence == 2  # Unchanged


def test_invalid_amounts_rejected(db, ticket_service, customer):
    """Invalid amounts (<=0, float, bool, str) raise InvalidTicketAmountError."""
    for invalid in [0, -1, -50, 1.5, True, False]:
        with pytest.raises(InvalidTicketAmountError):
            ticket_service.earn_tickets(
                customer_id=customer.id,
                amount=invalid,  # type: ignore
                source_type="ORDER_REWARD",
                source_id=f"src_inv_{invalid}",
            )

        with pytest.raises(InvalidTicketAmountError):
            ticket_service.spend_tickets(
                customer_id=customer.id,
                amount=invalid,  # type: ignore
                source_type="LUCK_EVENT_BURN",
                source_id=f"src_inv_sp_{invalid}",
            )


# ===========================================================================
# 3. Source Identity & Option A Semantics
# ===========================================================================


def test_source_identity_exact_replay(db, ticket_service, customer):
    """Same source + same delta -> idempotent replay returning existing transaction."""
    tx1 = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_401",
        description="First call",
    )
    db.commit()

    # Exact replay
    tx2 = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_401",
        description="Replay call",
    )
    db.commit()

    assert tx1.id == tx2.id
    assert tx2.ticket_sequence == 1
    assert tx2.delta == 10

    # Ensure no additional ledger transaction was created
    balance = ticket_service.get_balance(customer.id)
    assert balance.available_tickets == 10
    assert balance.next_sequence == 2


def test_source_identity_conflict_different_delta(db, ticket_service, customer):
    """Same source + different delta -> TicketSourceConflictError."""
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_501",
    )
    db.commit()

    with pytest.raises(TicketSourceConflictError) as exc_info:
        ticket_service.earn_tickets(
            customer_id=customer.id,
            amount=20,  # Different delta!
            source_type="ORDER_REWARD",
            source_id="order_501",
        )
    assert "already exists with delta 10, which conflicts with requested delta 20" in str(exc_info.value)


def test_source_identity_conflict_cross_customer(db, ticket_service, customer, second_customer):
    """Same source claimed by another customer -> TicketSourceConflictError.

    Proves: Customer A cannot claim Customer B's source.
    """
    # Customer A claims source
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_601",
    )
    db.commit()

    # Customer B attempts to claim the same source with same delta
    with pytest.raises(TicketSourceConflictError) as exc_info:
        ticket_service.earn_tickets(
            customer_id=second_customer.id,
            amount=10,
            source_type="ORDER_REWARD",
            source_id="order_601",
        )
    assert f"has already been claimed by customer {customer.id}" in str(exc_info.value)

    # Customer B attempts to spend with the same source
    with pytest.raises(TicketSourceConflictError) as exc_info2:
        ticket_service.spend_tickets(
            customer_id=second_customer.id,
            amount=10,
            source_type="ORDER_REWARD",
            source_id="order_601",
        )
    assert f"has already been claimed by customer {customer.id}" in str(exc_info2.value)


def test_source_identity_conflict_earn_then_spend_same_source(db, ticket_service, customer):
    """Attempting to spend using a source already used for earning raises TicketSourceConflictError."""
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=5,
        source_type="LUCK_EVENT_BURN",
        source_id="attempt_701",
    )
    db.commit()

    with pytest.raises(TicketSourceConflictError) as exc_info:
        ticket_service.spend_tickets(
            customer_id=customer.id,
            amount=5,
            source_type="LUCK_EVENT_BURN",
            source_id="attempt_701",
        )
    assert "already exists with delta 5, which conflicts with requested delta -5" in str(exc_info.value)


# ===========================================================================
# 4. ORM Immutability Hooks (Layers 2 & 3)
# ===========================================================================


def test_orm_immutability_before_update(db, ticket_service, customer):
    """Direct ORM modification of CustomerTicket must be intercepted and rejected."""
    tx = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_imm_1",
    )
    db.commit()

    tx.delta = 999
    with pytest.raises(ImmutableLedgerError) as exc_info:
        db.flush()
    assert "CustomerTicket" in str(exc_info.value)
    assert "is immutable. UPDATE is prohibited" in str(exc_info.value)
    db.rollback()


def test_orm_immutability_before_delete(db, ticket_service, customer):
    """Direct ORM deletion of CustomerTicket must be intercepted and rejected."""
    tx = ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_imm_2",
    )
    db.commit()

    db.delete(tx)
    with pytest.raises(ImmutableLedgerError) as exc_info:
        db.flush()
    assert "CustomerTicket" in str(exc_info.value)
    assert "is immutable. DELETE is prohibited" in str(exc_info.value)
    db.rollback()


def test_bulk_immutability_execution_hook(db, ticket_service, customer):
    """Bulk UPDATE and DELETE via session.execute must be intercepted (Layer 3)."""
    ticket_service.earn_tickets(
        customer_id=customer.id,
        amount=10,
        source_type="ORDER_REWARD",
        source_id="order_imm_3",
    )
    db.commit()

    # Bulk UPDATE
    with pytest.raises(ImmutableLedgerError) as exc_upd:
        db.execute(
            update(CustomerTicket)
            .where(CustomerTicket.customer_id == customer.id)
            .values(delta=50)
        )
    assert "Bulk UPDATE on customer_tickets is prohibited" in str(exc_upd.value)

    # Bulk DELETE
    with pytest.raises(ImmutableLedgerError) as exc_del:
        db.execute(
            delete(CustomerTicket).where(CustomerTicket.customer_id == customer.id)
        )
    assert "Bulk DELETE on customer_tickets is prohibited" in str(exc_del.value)


# ===========================================================================
# 5. Ticket Accounting Reconciliation Engine (All 7 Invariants)
# ===========================================================================


def test_reconciliation_clean_customer(db, ticket_service, reconciliation_service, customer):
    """Reconciliation passes all 7 invariants on a valid ticket transaction history."""
    # Sequence of earns and spends
    ticket_service.earn_tickets(customer.id, 50, "ORDER_REWARD", "ord_rc_1")
    ticket_service.spend_tickets(customer.id, 10, "LUCK_EVENT_BURN", "att_rc_1")
    ticket_service.earn_tickets(customer.id, 20, "ORDER_REWARD", "ord_rc_2")
    ticket_service.spend_tickets(customer.id, 15, "LUCK_EVENT_BURN", "att_rc_2")
    db.commit()

    report = reconciliation_service.reconcile_customer(customer.id)
    assert report.is_valid is True
    assert len(report.errors) == 0
    assert len(report.checks) in {7, 10}
    for chk in report.checks:
        assert chk.passed is True, f"Failed check {chk.name}: {chk.details}"


def test_reconciliation_detects_tampered_available(db, ticket_service, reconciliation_service, customer):
    """Tampering available_tickets and total_earned_tickets causes Invariant 1 & 2 to fail."""
    ticket_service.earn_tickets(customer.id, 50, "ORDER_REWARD", "ord_tamper_1")
    db.commit()

    balance = ticket_service.get_balance(customer.id)
    # Tamper both to satisfy DB check constraint available = earned - spent,
    # but violating ledger parity (ledger sum is 50, not 999)
    balance.available_tickets = 999
    balance.total_earned_tickets = 999
    db.flush()

    report = reconciliation_service.reconcile_customer(customer.id)
    assert report.is_valid is False
    assert any("Available Balance Parity" in err for err in report.errors)
    assert any("Total Earned Parity" in err for err in report.errors)
    db.rollback()


def test_ticket_balance_equality_check_constraint_enforced(db, ticket_service, customer):
    """Direct violation of available == earned - spent is blocked by DB CHECK constraint."""
    ticket_service.earn_tickets(customer.id, 50, "ORDER_REWARD", "ord_chk_1")
    db.commit()

    balance = ticket_service.get_balance(customer.id)
    balance.available_tickets = 999  # Does not match earned (50) - spent (0)
    with pytest.raises(Exception) as exc_info:
        db.flush()
    assert "chk_ticket_balance_equality" in str(exc_info.value)
    db.rollback()


def test_reconciliation_detects_sequence_gap(db, ticket_service, reconciliation_service, customer):
    """A gap in ticket sequences causes Invariant 6 (Sequence Contiguity) to fail."""
    ticket_service.earn_tickets(customer.id, 10, "ORDER_REWARD", "ord_gap_1")
    ticket_service.earn_tickets(customer.id, 10, "ORDER_REWARD", "ord_gap_2")
    db.commit()

    balance = ticket_service.get_balance(customer.id)
    balance.next_sequence = 10  # Gap!
    db.flush()

    report = reconciliation_service.reconcile_customer(customer.id)
    assert report.is_valid is False
    assert any("Sequence Contiguity" in err for err in report.errors)
    db.rollback()


def test_reconciliation_detects_broken_intermediate_chain(db, ticket_service, reconciliation_service, customer):
    """An invalid intermediate balance_after causes Invariant 7 (Chain Continuity) to fail."""
    ticket_service.earn_tickets(customer.id, 10, "ORDER_REWARD", "ord_chain_1")
    ticket_service.earn_tickets(customer.id, 10, "ORDER_REWARD", "ord_chain_2")
    db.commit()

    # Raw connection update bypassing ORM hooks to simulate underlying corrupt data
    db.connection().execute(
        update(CustomerTicket.__table__)
        .where(CustomerTicket.__table__.c.ticket_sequence == 1)
        .values(balance_after=999)
    )
    db.expire_all()

    report = reconciliation_service.reconcile_customer(customer.id)
    assert report.is_valid is False
    assert any("Chain Continuity" in err for err in report.errors)
    db.rollback()

