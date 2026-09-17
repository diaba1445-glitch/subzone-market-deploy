"""tests/test_ticket_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking & Immutability Test Suite.
Validates Dedicated Customer Ticket Architecture (Phase 2) against a real standalone PostgreSQL server:
  - Layer 4 PostgreSQL triggers (rejection of raw SQL UPDATE and DELETE on customer_tickets)
  - True thread/connection isolation: every worker has its own SQLAlchemy Session and DB connection
  - Concurrent ticket earns: zero lost updates, exact final balance, contiguous sequences
  - Concurrent ticket spends: solvency guarantees, zero negative balances, contiguous sequences
  - Mixed earn / spend race: serialized consistency under mixed concurrency
  - Sequence race: zero duplicate sequences under high concurrency
  - Transaction rollback: sequence and balance roll back cleanly
  - Concurrent exact source replay: 10 parallel requests -> 1 insert + 9 exact replays
  - Concurrent different delta conflict: exactly one succeeds, the other raises TicketSourceConflictError
  - Concurrent cross-customer isolation: Customer A cannot claim Customer B's source (one succeeds, other raises TicketSourceConflictError)
  - Complete reconciliation verification under high concurrency (all 7 invariants)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import tempfile
import pytest
import pgserver
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, InternalError
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import CustomerTicket, CustomerTicketBalance, User
from app.services.ticket_reconciliation import TicketReconciliationService
from app.services.ticket_service import (
    InsufficientTicketsError,
    TicketService,
    TicketSourceConflictError,
)


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & triggers."""
    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_ticket_concurrency_test;"))

        test_uri = srv.get_uri("subzone_ticket_concurrency_test")
        test_engine = create_engine(
            test_uri,
            pool_size=30,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables
        Base.metadata.create_all(test_engine)

        # Create Layer 4 PostgreSQL trigger and function for customer_tickets
        with test_engine.begin() as conn:
            conn.execute(
                text(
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
    def _create(telegram_id: int = 888111, username: str = "pg_ticket_user") -> int:
        session = pg_session_factory()
        try:
            user = User(
                telegram_user_id=telegram_id,
                username=username,
                first_name="Postgres",
                last_name="TicketTester",
            )
            session.add(user)
            session.commit()
            return user.id
        finally:
            session.close()

    return _create


# ===========================================================================
# 1. Layer 4 PostgreSQL Trigger Rejection (UPDATE & DELETE)
# ===========================================================================


def test_pg_immutability_trigger_blocks_update(pg_session_factory, create_customer):
    """PostgreSQL trigger must reject raw SQL UPDATE on customer_tickets."""
    customer_id = create_customer(900001, "trigger_upd_user")
    session = pg_session_factory()
    try:
        service = TicketService(session)
        tx = service.earn_tickets(customer_id, 10, "ORDER_REWARD", "ord_trg_1")
        session.commit()
        tx_id = tx.id
    finally:
        session.close()

    raw_session = pg_session_factory()
    try:
        with pytest.raises((DBAPIError, InternalError)) as exc_info:
            raw_session.execute(
                text("UPDATE customer_tickets SET delta = 999 WHERE id = :tx_id"),
                {"tx_id": tx_id},
            )
            raw_session.commit()

        err_msg = str(exc_info.value)
        assert (
            "PERMISSION DENIED" in err_msg
            or "23506" in err_msg
            or "customer_tickets is an immutable append-only ledger" in err_msg
        )
    finally:
        raw_session.rollback()
        raw_session.close()


def test_pg_immutability_trigger_blocks_delete(pg_session_factory, create_customer):
    """PostgreSQL trigger must reject raw SQL DELETE on customer_tickets."""
    customer_id = create_customer(900002, "trigger_del_user")
    session = pg_session_factory()
    try:
        service = TicketService(session)
        tx = service.earn_tickets(customer_id, 10, "ORDER_REWARD", "ord_trg_2")
        session.commit()
        tx_id = tx.id
    finally:
        session.close()

    raw_session = pg_session_factory()
    try:
        with pytest.raises((DBAPIError, InternalError)) as exc_info:
            raw_session.execute(
                text("DELETE FROM customer_tickets WHERE id = :tx_id"),
                {"tx_id": tx_id},
            )
            raw_session.commit()

        err_msg = str(exc_info.value)
        assert (
            "PERMISSION DENIED" in err_msg
            or "23506" in err_msg
            or "customer_tickets is an immutable append-only ledger" in err_msg
        )
    finally:
        raw_session.rollback()
        raw_session.close()


# ===========================================================================
# 2. Concurrent Ticket Earning (No Lost Updates & Contiguous Sequences)
# ===========================================================================


def test_pg_concurrent_earns(pg_session_factory, create_customer):
    """10 threads concurrently earning tickets: zero lost updates, contiguous sequences."""
    customer_id = create_customer(900003, "concurrent_earn_user")
    num_threads = 10
    amount_per_thread = 10

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.earn_tickets(
                customer_id=customer_id,
                amount=amount_per_thread,
                source_type="ORDER_REWARD",
                source_id=f"ord_worker_{worker_id}",
                description=f"Thread {worker_id}",
            )
            session.commit()
            return tx.ticket_sequence
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(_worker, i) for i in range(num_threads)]
        sequences = [f.result() for f in as_completed(futures)]

    # Validate sequences: 1..10 unbroken, no duplicates
    assert sorted(sequences) == list(range(1, num_threads + 1))

    # Validate balance and reconciliation
    check_session = pg_session_factory()
    try:
        service = TicketService(check_session)
        balance = service.get_balance(customer_id)
        assert balance.available_tickets == 100
        assert balance.total_earned_tickets == 100
        assert balance.total_spent_tickets == 0
        assert balance.next_sequence == 11

        reconciliation = TicketReconciliationService(check_session)
        report = reconciliation.reconcile_customer(customer_id)
        assert report.is_valid is True
        assert len(report.errors) == 0
    finally:
        check_session.close()


# ===========================================================================
# 3. Concurrent Ticket Spending (Solvency Guarantee & Zero Negative Balance)
# ===========================================================================


def test_pg_concurrent_spends_solvency(pg_session_factory, create_customer):
    """Initial balance = 50. 10 threads attempt to spend 10 tickets each.

    Proves: exactly 5 succeed, 5 raise InsufficientTicketsError.
    Final balance is strictly 0 (never negative).
    """
    customer_id = create_customer(900004, "concurrent_spend_user")
    init_session = pg_session_factory()
    try:
        service = TicketService(init_session)
        service.earn_tickets(customer_id, 50, "ORDER_REWARD", "init_earn_50")
        init_session.commit()
    finally:
        init_session.close()

    num_threads = 10
    amount_per_spend = 10

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.spend_tickets(
                customer_id=customer_id,
                amount=amount_per_spend,
                source_type="LUCK_EVENT_BURN",
                source_id=f"spend_worker_{worker_id}",
            )
            session.commit()
            return ("SUCCESS", tx.ticket_sequence)
        except InsufficientTicketsError:
            session.rollback()
            return ("INSUFFICIENT", None)
        except Exception as exc:
            session.rollback()
            return ("ERROR", str(exc))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(_worker, i) for i in range(num_threads)]
        results = [f.result() for f in as_completed(futures)]

    successes = [r for r in results if r[0] == "SUCCESS"]
    insufficients = [r for r in results if r[0] == "INSUFFICIENT"]
    errors = [r for r in results if r[0] == "ERROR"]

    assert len(errors) == 0, f"Unexpected errors: {errors}"
    assert len(successes) == 5
    assert len(insufficients) == 5

    check_session = pg_session_factory()
    try:
        service = TicketService(check_session)
        balance = service.get_balance(customer_id)
        assert balance.available_tickets == 0
        assert balance.total_earned_tickets == 50
        assert balance.total_spent_tickets == 50
        assert balance.next_sequence == 7  # initial earn (seq 1) + 5 successful spends (seqs 2..6)

        reconciliation = TicketReconciliationService(check_session)
        report = reconciliation.reconcile_customer(customer_id)
        assert report.is_valid is True
    finally:
        check_session.close()


# ===========================================================================
# 4. Mixed Concurrent Earn & Spend Race
# ===========================================================================


def test_pg_mixed_earn_and_spend_race(pg_session_factory, create_customer):
    """Mixed concurrency: 5 earn threads (+20 each), 5 spend threads (-15 each).

    Starting with 100 tickets.
    Final balance: 100 + 100 - 75 = 125 tickets.
    """
    customer_id = create_customer(900005, "mixed_race_user")
    init_session = pg_session_factory()
    try:
        service = TicketService(init_session)
        service.earn_tickets(customer_id, 100, "ORDER_REWARD", "init_earn_100")
        init_session.commit()
    finally:
        init_session.close()

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            if worker_id % 2 == 0:
                tx = service.earn_tickets(
                    customer_id=customer_id,
                    amount=20,
                    source_type="ORDER_REWARD",
                    source_id=f"mixed_earn_{worker_id}",
                )
            else:
                tx = service.spend_tickets(
                    customer_id=customer_id,
                    amount=15,
                    source_type="LUCK_EVENT_BURN",
                    source_id=f"mixed_spend_{worker_id}",
                )
            session.commit()
            return tx.ticket_sequence
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(_worker, i) for i in range(10)]
        sequences = [f.result() for f in as_completed(futures)]

    assert len(sequences) == 10
    # Sequences must include 2..11
    assert sorted(sequences) == list(range(2, 12))

    check_session = pg_session_factory()
    try:
        service = TicketService(check_session)
        balance = service.get_balance(customer_id)
        assert balance.available_tickets == 125
        assert balance.total_earned_tickets == 200
        assert balance.total_spent_tickets == 75
        assert balance.next_sequence == 12

        reconciliation = TicketReconciliationService(check_session)
        report = reconciliation.reconcile_customer(customer_id)
        assert report.is_valid is True
    finally:
        check_session.close()


# ===========================================================================
# 5. Sequence Race: Zero Duplicate Sequences
# ===========================================================================


def test_pg_sequence_race_no_duplicates(pg_session_factory, create_customer):
    """20 threads concurrently mutate tickets; proves zero sequence collisions."""
    customer_id = create_customer(900006, "seq_race_user")
    init_session = pg_session_factory()
    try:
        service = TicketService(init_session)
        service.get_or_create_balance(customer_id)
        init_session.commit()
    finally:
        init_session.close()

    num_threads = 20

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.earn_tickets(
                customer_id=customer_id,
                amount=1,
                source_type="ORDER_REWARD",
                source_id=f"seq_race_ord_{worker_id}",
            )
            session.commit()
            return tx.ticket_sequence
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(_worker, i) for i in range(num_threads)]
        seqs = [f.result() for f in as_completed(futures)]

    assert len(set(seqs)) == num_threads
    assert sorted(seqs) == list(range(1, num_threads + 1))


# ===========================================================================
# 6. Transaction Rollback Restores Sequence & Balance
# ===========================================================================


def test_pg_transaction_rollback_restores_sequence_and_balance(pg_session_factory, create_customer):
    """A rolled-back mutation does not leave gaps or orphan increments in next_sequence."""
    customer_id = create_customer(900007, "rollback_test_user")

    # Step 1: Successful earn
    s1 = pg_session_factory()
    try:
        service = TicketService(s1)
        service.earn_tickets(customer_id, 10, "ORDER_REWARD", "rb_ord_1")
        s1.commit()
    finally:
        s1.close()

    # Step 2: Attempt earn and roll back
    s2 = pg_session_factory()
    try:
        service = TicketService(s2)
        service.earn_tickets(customer_id, 20, "ORDER_REWARD", "rb_ord_2")
        s2.rollback()
    finally:
        s2.close()

    # Step 3: Next earn must receive sequence 2, NOT 3
    s3 = pg_session_factory()
    try:
        service = TicketService(s3)
        tx = service.earn_tickets(customer_id, 5, "ORDER_REWARD", "rb_ord_3")
        s3.commit()
        assert tx.ticket_sequence == 2

        balance = service.get_balance(customer_id)
        assert balance.available_tickets == 15
        assert balance.next_sequence == 3
    finally:
        s3.close()


# ===========================================================================
# 7. Concurrent Same-Source Exact Replay (Option A)
# ===========================================================================


def test_pg_concurrent_same_source_exact_replay(pg_session_factory, create_customer):
    """10 parallel threads race with identical (source_type, source_id, amount).

    Proves:
      - Exactly ONE ledger row is inserted in PostgreSQL.
      - 9 threads safely recover from the uniqueness collision and receive exact replays.
      - Zero unhandled IntegrityError or transaction aborts.
      - Final balance is 10 (NOT 100), sequence is 2.
    """
    customer_id = create_customer(900008, "concurrent_replay_user")
    num_threads = 10
    target_source_type = "ORDER_REWARD"
    target_source_id = "order_parallel_replay_101"

    def _worker():
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.earn_tickets(
                customer_id=customer_id,
                amount=10,
                source_type=target_source_type,
                source_id=target_source_id,
                description="Parallel replay race",
            )
            session.commit()
            return tx.id
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(_worker) for _ in range(num_threads)]
        tx_ids = [f.result() for f in as_completed(futures)]

    # All 10 threads must return the exact same transaction ID
    assert len(set(tx_ids)) == 1

    check_session = pg_session_factory()
    try:
        # Check DB row count directly
        count = check_session.execute(
            text(
                "SELECT COUNT(*) FROM customer_tickets WHERE source_type = :st AND source_id = :si"
            ),
            {"st": target_source_type, "si": target_source_id},
        ).scalar()
        assert count == 1

        service = TicketService(check_session)
        balance = service.get_balance(customer_id)
        assert balance.available_tickets == 10
        assert balance.total_earned_tickets == 10
        assert balance.next_sequence == 2
    finally:
        check_session.close()


# ===========================================================================
# 8. Concurrent Same-Source Different-Delta Conflict (Option A)
# ===========================================================================


def test_pg_concurrent_same_source_different_delta_conflict(pg_session_factory, create_customer):
    """Two concurrent requests race with same source but conflicting deltas (+10 vs +25).

    Proves:
      - Exactly ONE request succeeds.
      - The other request raises TicketSourceConflictError.
      - Exactly ONE ledger row commits in PostgreSQL.
    """
    customer_id = create_customer(900009, "conflict_delta_user")
    source_type = "ORDER_REWARD"
    source_id = "order_diff_delta_909"

    def _worker(amount: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.earn_tickets(
                customer_id=customer_id,
                amount=amount,
                source_type=source_type,
                source_id=source_id,
            )
            session.commit()
            return ("SUCCESS", tx.delta)
        except TicketSourceConflictError:
            session.rollback()
            return ("CONFLICT", amount)
        except Exception as e:
            session.rollback()
            return ("ERROR", str(e))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(_worker, 10)
        f2 = executor.submit(_worker, 25)
        results = [f1.result(), f2.result()]

    successes = [r for r in results if r[0] == "SUCCESS"]
    conflicts = [r for r in results if r[0] == "CONFLICT"]
    errors = [r for r in results if r[0] == "ERROR"]

    assert len(errors) == 0, f"Unexpected errors: {errors}"
    assert len(successes) == 1
    assert len(conflicts) == 1

    check_session = pg_session_factory()
    try:
        count = check_session.execute(
            text(
                "SELECT COUNT(*) FROM customer_tickets WHERE source_type = :st AND source_id = :si"
            ),
            {"st": source_type, "si": source_id},
        ).scalar()
        assert count == 1
    finally:
        check_session.close()


# ===========================================================================
# 9. Concurrent Cross-Customer Source Isolation (Option A)
# ===========================================================================


def test_pg_concurrent_cross_customer_source_isolation(pg_session_factory, create_customer):
    """Customer A and Customer B concurrently attempt to claim the same source.

    Proves:
      - Customer A cannot claim Customer B's source.
      - UNIQUE(source_type, source_id) guarantees exactly ONE customer can claim the event.
      - The losing customer receives TicketSourceConflictError.
      - Exactly ONE ledger row is inserted into PostgreSQL.
    """
    cust_a = create_customer(900010, "cust_a_isolate")
    cust_b = create_customer(900011, "cust_b_isolate")
    source_type = "ORDER_REWARD"
    source_id = "order_shared_race_999"

    def _worker(customer_id: int):
        session = pg_session_factory()
        try:
            service = TicketService(session)
            tx = service.earn_tickets(
                customer_id=customer_id,
                amount=15,
                source_type=source_type,
                source_id=source_id,
            )
            session.commit()
            return ("SUCCESS", customer_id, tx.id)
        except TicketSourceConflictError:
            session.rollback()
            return ("CONFLICT", customer_id, None)
        except Exception as exc:
            session.rollback()
            return ("ERROR", customer_id, str(exc))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_a = executor.submit(_worker, cust_a)
        f_b = executor.submit(_worker, cust_b)
        results = [f_a.result(), f_b.result()]

    successes = [r for r in results if r[0] == "SUCCESS"]
    conflicts = [r for r in results if r[0] == "CONFLICT"]
    errors = [r for r in results if r[0] == "ERROR"]

    assert len(errors) == 0, f"Unexpected errors: {errors}"
    assert len(successes) == 1
    assert len(conflicts) == 1

    winner_cust = successes[0][1]
    loser_cust = conflicts[0][1]
    assert winner_cust != loser_cust

    check_session = pg_session_factory()
    try:
        # Verify exactly one ledger row exists in PostgreSQL
        tickets = list(
            check_session.execute(
                select(CustomerTicket).where(
                    CustomerTicket.source_type == source_type,
                    CustomerTicket.source_id == source_id,
                )
            ).scalars().all()
        )
        assert len(tickets) == 1
        assert tickets[0].customer_id == winner_cust

        # Re-attempt by losing customer sequentially must also fail with conflict
        service = TicketService(check_session)
        with pytest.raises(TicketSourceConflictError) as exc_info:
            service.earn_tickets(
                customer_id=loser_cust,
                amount=15,
                source_type=source_type,
                source_id=source_id,
            )
        assert f"already been claimed by customer {winner_cust}" in str(exc_info.value)
    finally:
        check_session.close()
