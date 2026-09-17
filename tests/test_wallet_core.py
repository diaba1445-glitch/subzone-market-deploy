"""tests/test_wallet_core.py

Unit and functional test suite for Wallet Economy v2.7 — Phase 1:
  - UserWallet creation & zero opening balance invariant
  - Monotonic BigInteger sequence allocation
  - Atomic credit, debit, lock, unlock, settle operations
  - Approved transaction-type / sign matrix enforcement
  - Idempotency: exact replay vs. semantic conflict
  - Immutability: ORM hooks & bulk interception (Layers 2 & 3)
  - Financial reconciliation engine (all 8 Phase 1 invariants)
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import delete, select, update

from app.models import ImmutableLedgerError, User, UserWallet, WalletTransaction
from app.services.reconciliation import ReconciliationService
from app.services.wallet_service import (
    IdempotencyConflictError,
    InsufficientFundsError,
    InvalidAmountError,
    InvalidTransactionTypeError,
    WalletFrozenError,
    WalletNotFoundError,
    WalletService,
    ZERO,
)


@pytest.fixture()
def customer(db):
    """Create a persistent test customer."""
    user = User(
        telegram_user_id=888001,
        username="test_wallet_user",
        first_name="Wallet",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def wallet_service(db):
    return WalletService(db)


@pytest.fixture()
def reconciliation_service(db):
    return ReconciliationService(db)


# ===========================================================================
# 1. Wallet Creation & Zero Opening Balance Invariant
# ===========================================================================


def test_wallet_creation_zero_opening_balance(wallet_service, customer, db):
    """A newly created wallet must start strictly at 0.00 and next_sequence=1."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    assert wallet.id is not None
    assert wallet.customer_id == customer.id
    assert wallet.currency == "EGP"
    assert wallet.balance == ZERO
    assert wallet.locked_balance == ZERO
    assert wallet.total_earned == ZERO
    assert wallet.total_spent == ZERO
    assert wallet.total_withdrawn == ZERO
    assert wallet.next_sequence == 1
    assert wallet.status == "ACTIVE"

    # Subsequent call returns the existing wallet
    same_wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    assert same_wallet.id == wallet.id


def test_multiple_currency_wallets_per_customer(wallet_service, customer, db):
    """A customer may have distinct wallets for distinct currencies."""
    egp_wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    usd_wallet = wallet_service.get_or_create_wallet(customer.id, currency="USD")
    db.commit()

    assert egp_wallet.id != usd_wallet.id
    assert egp_wallet.currency == "EGP"
    assert usd_wallet.currency == "USD"


# ===========================================================================
# 2. Credit Mutation & Invariants
# ===========================================================================


def test_credit_luck_event_win(wallet_service, customer, db):
    """LUCK_EVENT_WIN credits available balance and increments total_earned."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    tx = wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("150.00"),
        type="LUCK_EVENT_WIN",
        reference_type="luck_event",
        reference_id="evt_101",
        idempotency_key="luck_tx_001",
        description="Won tier 1 luck prize",
    )
    db.commit()
    db.refresh(wallet)

    assert tx.wallet_sequence == 1
    assert tx.available_delta == Decimal("150.00")
    assert tx.locked_delta == ZERO
    assert tx.balance_after == Decimal("150.00")
    assert tx.locked_balance_after == ZERO

    assert wallet.balance == Decimal("150.00")
    assert wallet.locked_balance == ZERO
    assert wallet.total_earned == Decimal("150.00")
    assert wallet.total_spent == ZERO
    assert wallet.next_sequence == 2


def test_credit_order_refund_does_not_mutate_total_earned(wallet_service, customer, db):
    """ORDER_REFUND restores balance but does NOT alter total_earned."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("50.00"),
        type="ORDER_REFUND",
        reference_type="order",
        reference_id="ord_999",
    )
    db.commit()
    db.refresh(wallet)

    assert wallet.balance == Decimal("50.00")
    assert wallet.total_earned == ZERO  # Invariant: refund does not count as gross earned


# ===========================================================================
# 3. Debit Mutation & Invariants
# ===========================================================================


def test_debit_store_purchase(wallet_service, customer, db):
    """STORE_PURCHASE reduces available balance and increments total_spent."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    # Fund wallet first
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("200.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="adm_001",
    )
    db.commit()

    tx = wallet_service.debit(
        wallet_id=wallet.id,
        amount=Decimal("80.00"),
        type="STORE_PURCHASE",
        reference_type="order",
        reference_id="ord_101",
    )
    db.commit()
    db.refresh(wallet)

    assert tx.wallet_sequence == 2
    assert tx.available_delta == Decimal("-80.00")
    assert tx.locked_delta == ZERO
    assert tx.balance_after == Decimal("120.00")

    assert wallet.balance == Decimal("120.00")
    assert wallet.total_spent == Decimal("80.00")
    assert wallet.total_earned == Decimal("200.00")


def test_debit_insufficient_funds_rejected(wallet_service, customer, db):
    """Debiting more than available balance must raise InsufficientFundsError."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    with pytest.raises(InsufficientFundsError):
        wallet_service.debit(
            wallet_id=wallet.id,
            amount=Decimal("10.00"),
            type="STORE_PURCHASE",
            reference_type="order",
            reference_id="ord_fail",
        )


# ===========================================================================
# 4. Escrow Primitives: Lock, Unlock, Settle
# ===========================================================================


def test_escrow_lifecycle_and_invariants(wallet_service, customer, db):
    """Test full withdrawal escrow lifecycle: Lock -> Unlock -> Settle."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("300.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="adm_fund",
    )
    db.commit()

    # 1. Lock funds
    tx_lock = wallet_service.lock_funds(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="WITHDRAWAL_LOCK",
        reference_type="withdrawal",
        reference_id="wdr_001",
    )
    db.commit()
    db.refresh(wallet)

    assert tx_lock.available_delta == Decimal("-100.00")
    assert tx_lock.locked_delta == Decimal("100.00")
    assert wallet.balance == Decimal("200.00")
    assert wallet.locked_balance == Decimal("100.00")
    assert wallet.total_earned == Decimal("300.00")
    assert wallet.total_spent == ZERO
    assert wallet.total_withdrawn == ZERO

    # 2. Unlock partial funds (e.g. user canceled half)
    tx_unlock = wallet_service.unlock_funds(
        wallet_id=wallet.id,
        amount=Decimal("40.00"),
        type="WITHDRAWAL_UNLOCK",
        reference_type="withdrawal",
        reference_id="wdr_001_cancel",
    )
    db.commit()
    db.refresh(wallet)

    assert tx_unlock.available_delta == Decimal("40.00")
    assert tx_unlock.locked_delta == Decimal("-40.00")
    assert wallet.balance == Decimal("240.00")
    assert wallet.locked_balance == Decimal("60.00")

    # 3. Settle remaining locked funds (admin confirmed payout)
    tx_settle = wallet_service.settle_locked(
        wallet_id=wallet.id,
        amount=Decimal("60.00"),
        type="WITHDRAWAL_PAID",
        reference_type="withdrawal",
        reference_id="wdr_001_paid",
    )
    db.commit()
    db.refresh(wallet)

    assert tx_settle.available_delta == ZERO
    assert tx_settle.locked_delta == Decimal("-60.00")
    assert wallet.balance == Decimal("240.00")
    assert wallet.locked_balance == ZERO
    assert wallet.total_withdrawn == Decimal("60.00")
    assert wallet.total_earned == Decimal("300.00")
    assert wallet.total_spent == ZERO


# ===========================================================================
# 5. Transaction Type Sign Matrix Validation
# ===========================================================================


def test_transaction_type_compatibility_enforced(wallet_service, customer, db):
    """Rejecting unapproved type/operation pairings."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    # Credit rejecting debit type
    with pytest.raises(InvalidTransactionTypeError):
        wallet_service.credit(
            wallet_id=wallet.id,
            amount=Decimal("10.00"),
            type="STORE_PURCHASE",
            reference_type="order",
            reference_id="bad_1",
        )

    # Debit rejecting credit type
    with pytest.raises(InvalidTransactionTypeError):
        wallet_service.debit(
            wallet_id=wallet.id,
            amount=Decimal("10.00"),
            type="LUCK_EVENT_WIN",
            reference_type="luck",
            reference_id="bad_2",
        )

    # Lock rejecting settle type
    with pytest.raises(InvalidTransactionTypeError):
        wallet_service.lock_funds(
            wallet_id=wallet.id,
            amount=Decimal("10.00"),
            type="WITHDRAWAL_PAID",
            reference_type="wdr",
            reference_id="bad_3",
        )

    # Settle rejecting lock type
    with pytest.raises(InvalidTransactionTypeError):
        wallet_service.settle_locked(
            wallet_id=wallet.id,
            amount=Decimal("10.00"),
            type="WITHDRAWAL_LOCK",
            reference_type="wdr",
            reference_id="bad_4",
        )


def test_invalid_amounts_rejected(wallet_service, customer, db):
    """Zero, negative, or invalid amounts must be rejected."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    with pytest.raises(InvalidAmountError):
        wallet_service.credit(wallet.id, Decimal("0.00"), "ADMIN_CREDIT", "admin", "1")

    with pytest.raises(InvalidAmountError):
        wallet_service.credit(wallet.id, Decimal("-15.00"), "ADMIN_CREDIT", "admin", "2")


# ===========================================================================
# 6. Idempotency: Exact Replay vs. Semantic Conflict
# ===========================================================================


def test_idempotency_exact_replay(wallet_service, customer, db):
    """Exact duplicate request returns original transaction without duplicate insertion."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    tx1 = wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="ref_idem_1",
        idempotency_key="key_12345",
    )
    db.commit()

    # Replay with identical parameters
    tx2 = wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="ref_idem_1",
        idempotency_key="key_12345",
    )
    db.commit()

    assert tx1.id == tx2.id
    assert tx1.wallet_sequence == tx2.wallet_sequence
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")
    assert wallet.next_sequence == 2  # Only one transaction counted


def test_idempotency_semantic_conflict_raises(wallet_service, customer, db):
    """Same idempotency key with differing parameters raises IdempotencyConflictError."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="ref_idem_1",
        idempotency_key="key_conflict_test",
    )
    db.commit()

    # Attempt with different amount
    with pytest.raises(IdempotencyConflictError):
        wallet_service.credit(
            wallet_id=wallet.id,
            amount=Decimal("150.00"),
            type="ADMIN_CREDIT",
            reference_type="admin",
            reference_id="ref_idem_1",
            idempotency_key="key_conflict_test",
        )

    # Attempt with different type
    with pytest.raises(IdempotencyConflictError):
        wallet_service.credit(
            wallet_id=wallet.id,
            amount=Decimal("100.00"),
            type="ORDER_REFUND",
            reference_type="admin",
            reference_id="ref_idem_1",
            idempotency_key="key_conflict_test",
        )


# ===========================================================================
# 7. Immutability Layers (ORM Hooks & Bulk Execution Interception)
# ===========================================================================


def test_orm_immutability_before_delete(wallet_service, customer, db):
    """ORM session.delete(tx) must be blocked by before_delete hook (Layer 2)."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    tx = wallet_service.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "admin", "del_test")
    db.commit()

    db.delete(tx)
    with pytest.raises(ImmutableLedgerError, match="DELETE is prohibited"):
        db.flush()
    db.rollback()


def test_orm_immutability_before_update(wallet_service, customer, db):
    """ORM mutating attributes on tx must be blocked by before_update hook (Layer 2)."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    tx = wallet_service.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "admin", "upd_test")
    db.commit()

    tx.available_delta = Decimal("999.00")
    with pytest.raises(ImmutableLedgerError, match="UPDATE is prohibited"):
        db.flush()
    db.rollback()


def test_bulk_immutability_execution_hook(wallet_service, customer, db):
    """Bulk update or delete statement targeting wallet_transactions must be blocked (Layer 3)."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    wallet_service.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "admin", "bulk_test")
    db.commit()

    # Bulk UPDATE
    with pytest.raises(ImmutableLedgerError, match="Bulk UPDATE"):
        db.execute(update(WalletTransaction).values(available_delta=Decimal("0.00")))

    # Bulk DELETE
    with pytest.raises(ImmutableLedgerError, match="Bulk DELETE"):
        db.execute(delete(WalletTransaction))


# ===========================================================================
# 8. Financial Ledger Reconciliation Engine (8 Invariants)
# ===========================================================================


def test_reconciliation_clean_ledger(wallet_service, reconciliation_service, customer, db):
    """A cleanly operated wallet passes all 8 financial invariants."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    db.commit()

    # Tx 1: Credit 200
    wallet_service.credit(wallet.id, Decimal("200.00"), "ADMIN_CREDIT", "ref", "1")
    # Tx 2: Debit 50
    wallet_service.debit(wallet.id, Decimal("50.00"), "STORE_PURCHASE", "ref", "2")
    # Tx 3: Lock 30
    wallet_service.lock_funds(wallet.id, Decimal("30.00"), "WITHDRAWAL_LOCK", "ref", "3")
    # Tx 4: Settle 20
    wallet_service.settle_locked(wallet.id, Decimal("20.00"), "WITHDRAWAL_PAID", "ref", "4")
    db.commit()

    report = reconciliation_service.reconcile_wallet(wallet.id)
    assert report.is_valid is True
    assert len(report.errors) == 0
    assert len(report.checks) == 8
    assert all(c.passed for c in report.checks)


def test_reconciliation_detects_tampered_balance(wallet_service, reconciliation_service, customer, db):
    """Reconciliation flags mismatch between wallet.balance and sum(available_delta)."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    wallet_service.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "ref", "1")
    db.commit()

    # Tamper with materialized wallet balance directly
    wallet.balance = Decimal("150.00")
    db.flush()

    report = reconciliation_service.reconcile_wallet(wallet.id)
    assert report.is_valid is False
    assert any("Available Balance Parity" in err for err in report.errors)
    db.rollback()


def test_reconciliation_detects_sequence_gap(wallet_service, reconciliation_service, customer, db):
    """Reconciliation flags sequence gaps or missing counter entries."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    wallet_service.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "ref", "1")
    db.commit()

    # Tamper with next_sequence counter to simulate a lost sequence
    wallet.next_sequence = 5
    db.flush()

    report = reconciliation_service.reconcile_wallet(wallet.id)
    assert report.is_valid is False
    assert any("Sequence Contiguity" in err for err in report.errors)
    db.rollback()


def test_reconciliation_detects_broken_intermediate_chain(wallet_service, reconciliation_service, customer, db):
    """Reconciliation flags broken balance_after continuity even if final sum matches."""
    wallet = wallet_service.get_or_create_wallet(customer.id, currency="EGP")
    wallet_service.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "ref", "1")
    wallet_service.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "ref", "2")
    db.commit()

    # Tamper with intermediate snapshot balance_after on tx 1
    # Bypassing ORM hook using direct table update or setting attribute before commit
    tx1 = db.execute(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.wallet_sequence == 1,
        )
    ).scalar_one()

    # Temporarily update via connection to bypass ORM hook
    db.connection().execute(
        update(WalletTransaction.__table__)
        .where(WalletTransaction.__table__.c.id == tx1.id)
        .values(balance_after=Decimal("80.00"))
    )
    db.expire_all()

    report = reconciliation_service.reconcile_wallet(wallet.id)
    assert report.is_valid is False
    assert any("Financial Ledger Chain Continuity" in err for err in report.errors)
    db.rollback()
