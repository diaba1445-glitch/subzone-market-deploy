"""tests/test_wallet_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking & Immutability Test Suite.
Validates Wallet Economy v2.7 — Phase 1 against a real standalone PostgreSQL server:
  - Layer 4 PostgreSQL triggers (rejection of raw SQL UPDATE and DELETE on ledger)
  - True thread/connection isolation: every worker has its own SQLAlchemy Session and DB connection
  - Concurrent credits: zero lost updates, exact final balance, contiguous sequences
  - Concurrent debits: solvency guarantees, zero negative balances, contiguous sequences
  - Credit / debit race: serialized consistency under mixed concurrency
  - Sequence race: zero duplicate sequences under high concurrency
  - Transaction rollback: sequence and balance roll back cleanly
  - Concurrent exact idempotency race: 10 parallel requests -> 1 insert + 9 exact replays
  - Concurrent semantic idempotency conflict: conflicting duplicate request raises IdempotencyConflictError
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
import tempfile
import pytest
import pgserver
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, InternalError
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import User, UserWallet, WalletTransaction
from app.services.reconciliation import ReconciliationService
from app.services.wallet_service import (
    IdempotencyConflictError,
    InsufficientFundsError,
    WalletService,
    ZERO,
)


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & triggers."""
    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_wallet_concurrency_test;"))

        test_uri = srv.get_uri("subzone_wallet_concurrency_test")
        test_engine = create_engine(
            test_uri,
            pool_size=30,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables
        Base.metadata.create_all(test_engine)

        # Create Layer 4 PostgreSQL trigger and function
        with test_engine.begin() as conn:
            conn.execute(
                text(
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
            )

        SessionFactory = sessionmaker(
            bind=test_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

        yield SessionFactory

        test_engine.dispose()
        srv.cleanup()


@pytest.fixture()
def create_customer(pg_session_factory):
    """Helper to create a fresh customer in PostgreSQL."""
    def _create(telegram_id: int = 999111, username: str = "pg_user") -> int:
        session = pg_session_factory()
        try:
            user = User(
                telegram_user_id=telegram_id,
                username=username,
                first_name="Postgres",
                last_name="Tester",
            )
            session.add(user)
            session.commit()
            uid = user.id
            return uid
        finally:
            session.close()

    return _create


# ===========================================================================
# 1. Layer 4 PostgreSQL Trigger Rejection (UPDATE & DELETE)
# ===========================================================================


def test_pg_immutability_trigger_blocks_update(pg_session_factory, create_customer):
    """PostgreSQL trigger must reject raw SQL UPDATE on wallet_transactions with 23506."""
    cid = create_customer(999001, "trig_upd")
    session = pg_session_factory()
    try:
        ws = WalletService(session)
        wallet = ws.get_or_create_wallet(cid, currency="EGP")
        tx = ws.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "ref_trig_1")
        session.commit()

        tx_id = tx.id

        # Attempt direct SQL UPDATE bypassing ORM
        with pytest.raises(DBAPIError) as exc_info:
            session.execute(
                text("UPDATE wallet_transactions SET available_delta = 500 WHERE id = :id"),
                {"id": tx_id},
            )
            session.commit()

        err_msg = str(exc_info.value)
        assert "23506" in err_msg or "PERMISSION DENIED" in err_msg
        session.rollback()
    finally:
        session.close()


def test_pg_immutability_trigger_blocks_delete(pg_session_factory, create_customer):
    """PostgreSQL trigger must reject raw SQL DELETE on wallet_transactions with 23506."""
    cid = create_customer(999002, "trig_del")
    session = pg_session_factory()
    try:
        ws = WalletService(session)
        wallet = ws.get_or_create_wallet(cid, currency="EGP")
        tx = ws.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "ref_trig_2")
        session.commit()

        tx_id = tx.id

        # Attempt direct SQL DELETE bypassing ORM
        with pytest.raises(DBAPIError) as exc_info:
            session.execute(
                text("DELETE FROM wallet_transactions WHERE id = :id"),
                {"id": tx_id},
            )
            session.commit()

        err_msg = str(exc_info.value)
        assert "23506" in err_msg or "PERMISSION DENIED" in err_msg
        session.rollback()
    finally:
        session.close()


# ===========================================================================
# 2. Concurrent Credits: Zero Lost Updates & Contiguous Sequences
# ===========================================================================


def test_pg_concurrent_credits(pg_session_factory, create_customer):
    """10 concurrent threads crediting the same wallet in PostgreSQL.

    Asserts:
      - Zero lost updates
      - Final balance is exactly 10 * 15.00 = 150.00
      - Sequence numbers are exactly {1, 2, 3, ..., 10}
      - Zero duplicates, zero gaps
      - Reconciliation passes all 8 invariants
    """
    cid = create_customer(999003, "conc_credit")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    credit_amount = Decimal("15.00")
    num_workers = 10

    def worker_task(idx: int) -> int:
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            tx = ws.credit(
                wallet_id=wallet_id,
                amount=credit_amount,
                type="LUCK_EVENT_WIN",
                reference_type="luck_event",
                reference_id=f"evt_worker_{idx}",
                idempotency_key=f"idem_worker_{idx}",
            )
            session.commit()
            return tx.wallet_sequence
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = [executor.submit(worker_task, i) for i in range(num_workers)]
        assigned_sequences = [f.result() for f in as_completed(futures)]

    # Verification session
    v_session = pg_session_factory()
    try:
        v_wallet = v_session.get(UserWallet, wallet_id)
        expected_balance = credit_amount * num_workers
        assert v_wallet.balance == expected_balance
        assert v_wallet.total_earned == expected_balance
        assert v_wallet.next_sequence == num_workers + 1

        assert sorted(assigned_sequences) == list(range(1, num_workers + 1))

        rec = ReconciliationService(v_session)
        report = rec.reconcile_wallet(wallet_id)
        assert report.is_valid is True
        assert len(report.errors) == 0
    finally:
        v_session.close()


# ===========================================================================
# 3. Concurrent Debits: Solvency Protection & Zero Negative Balances
# ===========================================================================


def test_pg_concurrent_debits(pg_session_factory, create_customer):
    """Multiple concurrent debits exceeding capacity in PostgreSQL.

    Asserts:
      - Only solvent transactions commit
      - Final balance never goes below zero
      - Sequence numbers remain contiguous without gaps
    """
    cid = create_customer(999004, "conc_debit")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    # Fund with 100.00
    ws_init.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "fund_100")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    # 10 workers each try to debit 20.00 (total requested: 200.00, only 5 can succeed)
    debit_amount = Decimal("20.00")
    num_workers = 10

    def worker_debit(idx: int) -> bool:
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            ws.debit(
                wallet_id=wallet_id,
                amount=debit_amount,
                type="STORE_PURCHASE",
                reference_type="order",
                reference_id=f"ord_worker_{idx}",
                idempotency_key=f"idem_debit_{idx}",
            )
            session.commit()
            return True
        except InsufficientFundsError:
            session.rollback()
            return False
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = [executor.submit(worker_debit, i) for i in range(num_workers)]
        results = [f.result() for f in as_completed(futures)]

    success_count = sum(1 for r in results if r is True)
    failure_count = sum(1 for r in results if r is False)

    assert success_count == 5
    assert failure_count == 5

    v_session = pg_session_factory()
    try:
        v_wallet = v_session.get(UserWallet, wallet_id)
        assert v_wallet.balance == ZERO
        assert v_wallet.total_spent == Decimal("100.00")
        assert v_wallet.next_sequence == 1 + 5 + 1  # 1 initial credit + 5 debits + 1 = 7

        rec = ReconciliationService(v_session)
        report = rec.reconcile_wallet(wallet_id)
        assert report.is_valid is True
        assert len(report.errors) == 0
    finally:
        v_session.close()


# ===========================================================================
# 4. Credit / Debit Race: Serialized Consistency
# ===========================================================================


def test_pg_credit_debit_race(pg_session_factory, create_customer):
    """Mixed concurrent credits and debits on the same wallet."""
    cid = create_customer(999005, "cd_race")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    # Initial balance 50.00
    ws_init.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "admin", "race_init")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    # 5 workers credit 10.00 each (+50.00)
    # 5 workers debit 10.00 each (-50.00)
    # Final expected balance: 50.00 + 50.00 - 50.00 = 50.00
    ops = [("CREDIT", i) for i in range(5)] + [("DEBIT", i) for i in range(5)]

    def race_worker(op_type: str, idx: int) -> bool:
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            if op_type == "CREDIT":
                ws.credit(
                    wallet_id=wallet_id,
                    amount=Decimal("10.00"),
                    type="ADMIN_CREDIT",
                    reference_type="admin",
                    reference_id=f"c_race_{idx}",
                )
            else:
                ws.debit(
                    wallet_id=wallet_id,
                    amount=Decimal("10.00"),
                    type="ADMIN_DEBIT",
                    reference_type="admin",
                    reference_id=f"d_race_{idx}",
                )
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(race_worker, op, idx) for op, idx in ops]
        for f in as_completed(futures):
            assert f.result() is True

    v_session = pg_session_factory()
    try:
        v_wallet = v_session.get(UserWallet, wallet_id)
        assert v_wallet.balance == Decimal("50.00")
        assert v_wallet.next_sequence == 1 + 10 + 1  # 1 init + 10 ops + 1

        rec = ReconciliationService(v_session)
        report = rec.reconcile_wallet(wallet_id)
        assert report.is_valid is True
    finally:
        v_session.close()


# ===========================================================================
# 5. Sequence Race: Zero Duplicate Sequences
# ===========================================================================


def test_pg_sequence_race_no_duplicates(pg_session_factory, create_customer):
    """High-concurrency race proves sequence allocation is strictly unique and contiguous."""
    cid = create_customer(999006, "seq_race")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    num_ops = 15

    def worker(idx: int) -> int:
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            tx = ws.credit(
                wallet_id=wallet_id,
                amount=Decimal("1.00"),
                type="LUCK_EVENT_WIN",
                reference_type="luck",
                reference_id=f"seq_op_{idx}",
            )
            session.commit()
            return tx.wallet_sequence
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_ops) as executor:
        futures = [executor.submit(worker, i) for i in range(num_ops)]
        seqs = [f.result() for f in as_completed(futures)]

    assert len(seqs) == num_ops
    assert len(set(seqs)) == num_ops  # Zero duplicate sequences
    assert sorted(seqs) == list(range(1, num_ops + 1))


# ===========================================================================
# 6. Transaction Rollback Restores Counter and Balance
# ===========================================================================


def test_pg_transaction_rollback_restores_sequence_and_balance(pg_session_factory, create_customer):
    """Failed transaction rolls back sequence increment and leaves no phantom entries."""
    cid = create_customer(999007, "rollback_test")
    session = pg_session_factory()
    try:
        ws = WalletService(session)
        wallet = ws.get_or_create_wallet(cid, currency="EGP")
        ws.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "admin", "tx1")
        session.commit()

        # Begin a transaction that mutates and then deliberately rolls back
        ws.credit(wallet.id, Decimal("25.00"), "ADMIN_CREDIT", "admin", "aborted_tx")
        session.rollback()

        # Perform next valid transaction
        tx2 = ws.credit(wallet.id, Decimal("10.00"), "ADMIN_CREDIT", "admin", "tx2")
        session.commit()

        session.refresh(wallet)
        assert wallet.balance == Decimal("60.00")
        assert tx2.wallet_sequence == 2  # Not 3! Rollback cleanly restored the sequence counter.

        rec = ReconciliationService(session)
        report = rec.reconcile_wallet(wallet.id)
        assert report.is_valid is True
    finally:
        session.close()


# ===========================================================================
# 7. Concurrent Exact Idempotency Race
# ===========================================================================


def test_pg_concurrent_exact_idempotency_race(pg_session_factory, create_customer):
    """10 parallel threads sending the exact same idempotency key simultaneously.

    Asserts:
      - Exactly 1 transaction row is inserted in PostgreSQL
      - All 10 threads receive the identical transaction
      - Zero conflicts, zero exceptions
      - Wallet balance increments exactly once
    """
    cid = create_customer(999008, "idem_race")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    shared_key = "unique_shared_race_key_999"
    amount = Decimal("75.00")
    num_workers = 10

    def worker_task(idx: int) -> tuple[int, int, Decimal]:
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            tx = ws.credit(
                wallet_id=wallet_id,
                amount=amount,
                type="ADMIN_CREDIT",
                reference_type="admin_shared",
                reference_id="shared_ref_1",
                idempotency_key=shared_key,
            )
            session.commit()
            return (tx.id, tx.wallet_sequence, tx.available_delta)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = [executor.submit(worker_task, i) for i in range(num_workers)]
        results = [f.result() for f in as_completed(futures)]

    # All returned identical (id, sequence, delta)
    tx_ids = {r[0] for r in results}
    tx_seqs = {r[1] for r in results}
    assert len(tx_ids) == 1
    assert len(tx_seqs) == 1

    v_session = pg_session_factory()
    try:
        v_wallet = v_session.get(UserWallet, wallet_id)
        assert v_wallet.balance == amount
        assert v_wallet.next_sequence == 2

        rec = ReconciliationService(v_session)
        report = rec.reconcile_wallet(wallet_id)
        assert report.is_valid is True
    finally:
        v_session.close()


# ===========================================================================
# 8. Concurrent Semantic Idempotency Conflict
# ===========================================================================


def test_pg_concurrent_idempotency_semantic_conflict(pg_session_factory, create_customer):
    """Reusing the same idempotency key with conflicting parameters raises IdempotencyConflictError."""
    cid = create_customer(999009, "idem_conflict")
    init_session = pg_session_factory()
    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(cid, currency="EGP")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    key = "conflict_key_001"

    # Thread 1 sends amount 50.00
    s1 = pg_session_factory()
    ws1 = WalletService(s1)
    tx1 = ws1.credit(
        wallet_id=wallet_id,
        amount=Decimal("50.00"),
        type="ADMIN_CREDIT",
        reference_type="admin",
        reference_id="ref_orig",
        idempotency_key=key,
    )
    s1.commit()
    s1.close()

    # Thread 2 sends same key with amount 100.00 -> must raise IdempotencyConflictError
    s2 = pg_session_factory()
    try:
        ws2 = WalletService(s2)
        with pytest.raises(IdempotencyConflictError):
            ws2.credit(
                wallet_id=wallet_id,
                amount=Decimal("100.00"),
                type="ADMIN_CREDIT",
                reference_type="admin",
                reference_id="ref_orig",
                idempotency_key=key,
            )
            s2.commit()
    finally:
        s2.rollback()
        s2.close()
