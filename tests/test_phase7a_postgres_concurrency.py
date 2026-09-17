"""tests/test_phase7a_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking & Cross-Domain Integrity Test Suite.
Validates Phase 7A against a real standalone PostgreSQL server:
  - Concurrent Wallet Checkout (Overdraft Prevention):
      * 5 concurrent threads attempt to purchase 100.00 EGP orders against a 100.00 EGP wallet
      * Exact solvency guarantee: exactly 1 checkout succeeds, 4 fail with InsufficientFundsError
      * Zero negative balance, contiguous sequences, 0 ledger drift
  - Concurrent Order Refund & Ticket Clawback:
      * 5 concurrent threads attempt to refund an order paid via wallet with earned tickets
      * Idempotency guarantee: wallet is credited exactly once (+100.00 EGP), not 5 times
      * Atomic ticket clawback executes exactly once, settlement PK is unique
  - Independent Concurrent Checkouts:
      * 5 distinct customers check out simultaneously without deadlock or lock contention
  - Full Cross-Domain Reconciliation verification across all tests
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import tempfile
import threading
import uuid
import pytest
import pgserver
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    CheckoutSession,
    CustomerTicket,
    CustomerTicketBalance,
    Order,
    OrderTicketRefundSettlement,
    Payment,
    Product,
    Provider,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.fulfillment import FulfillmentService
from app.services.orders import OrderService
from app.services.reconciliation import ReconciliationService
from app.services.ticket_service import TicketService
from app.services.wallet_service import InsufficientFundsError, WalletService
from app.state_machine import InvalidTransition, OrderStatus


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & immutability triggers."""
    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_phase7a_concurrency_test;"))

        test_uri = srv.get_uri("subzone_phase7a_concurrency_test")
        test_engine = create_engine(
            test_uri,
            pool_size=30,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables
        Base.metadata.create_all(test_engine)

        # Create Layer 4 PostgreSQL triggers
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

                    CREATE OR REPLACE FUNCTION prevent_order_ticket_refund_settlements_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: order_ticket_refund_settlements is an immutable record of refund settlements. Row mutations and deletions are prohibited.'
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
def phase7a_settings():
    return Settings(
        app_env="test",
        default_currency="EGP",
        min_profit=Decimal("0"),
        default_risk_reserve=Decimal("0"),
        payment_gateway_fee_percent=3.0,
        default_payment_fee_percent=3.0,
        gateway_fee_fail_closed=False,
        ticket_earning_enabled=True,
        ticket_earning_egp_per_ticket=Decimal("50.00"),
        referral_ticket_reward=2,
    )


@pytest.fixture()
def shared_catalog(pg_session_factory):
    """Seed catalog for concurrency tests."""
    session = pg_session_factory()
    try:
        provider = session.scalar(select(Provider).where(Provider.id == 80))
        if not provider:
            provider = Provider(id=80, slug="insightx_pg", name="InsightX PG", is_active=True)
            session.add(provider)

        category = session.scalar(select(Category).where(Category.id == 80))
        if not category:
            category = Category(id=80, slug="pg_cat", name="PG Category", is_active=True)
            session.add(category)

        product = session.scalar(select(Product).where(Product.id == 801))
        if not product:
            product = Product(
                id=801,
                provider_id=80,
                supplier_product_id="pg-prod-100",
                name="PG Test 100 EGP Product",
                category_id=80,
                supplier_cost=Decimal("50.00"),
                customer_price=Decimal("100.00"),
                customer_price_override_egp=Decimal("100.00"),
                currency="EGP",
                availability=True,
                store_visible=True,
                is_active=True,
            )
            session.add(product)

        session.commit()
    finally:
        session.close()


def test_pg_concurrent_wallet_checkouts_prevent_overdraft(
    pg_session_factory,
    shared_catalog,
    phase7a_settings: Settings,
):
    """5 concurrent checkout attempts against a 100 EGP wallet balance result in exactly 1 success and 4 rejections."""
    # 1. Setup customer with 100.00 EGP in PostgreSQL
    setup_session = pg_session_factory()
    try:
        user = User(
            telegram_user_id=100101,
            username="pg_overdraft_target",
            first_name="Overdraft",
        )
        setup_session.add(user)
        setup_session.commit()
        setup_session.refresh(user)

        user_id = user.id
        tg_id = user.telegram_user_id

        wallet_svc = WalletService(setup_session)
        wallet = wallet_svc.get_or_create_wallet(user_id)
        wallet_svc.credit(
            wallet_id=wallet.id,
            amount=Decimal("100.00"),
            type="ADMIN_CREDIT",
            reference_type="admin",
            reference_id="pg_overdraft_init",
        )
        setup_session.commit()
        wallet_id = wallet.id

        # Seed 5 distinct active checkout sessions for this customer
        session_ids = []
        for _ in range(5):
            s = CheckoutSession(
                id=uuid.uuid4().hex,
                telegram_user_id=tg_id,
                product_id=801,
                quantity=1,
                state="ACTIVE",
                wallet_method="subzone_wallet",
                expires_at=datetime.now(UTC) + timedelta(minutes=20),
            )
            setup_session.add(s)
            session_ids.append(s.id)
        setup_session.commit()
    finally:
        setup_session.close()

    # 2. Race 5 threads simultaneously with barrier synchronization
    barrier = threading.Barrier(5)
    results = []

    def _worker(sess_id: str):
        worker_session = pg_session_factory()
        try:
            worker_order_svc = OrderService(worker_session, phase7a_settings)
            barrier.wait(timeout=10.0)
            order, pmt = worker_order_svc.checkout_with_wallet(sess_id)
            return ("SUCCESS", order.id)
        except InsufficientFundsError as exc:
            return ("INSUFFICIENT_FUNDS", str(exc))
        except Exception as exc:
            return ("ERROR", type(exc).__name__, str(exc))
        finally:
            worker_session.close()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(_worker, sid) for sid in session_ids]
        for f in as_completed(futures):
            results.append(f.result())

    # 3. Solvency & Multi-Thread Isolation Invariants
    successes = [r for r in results if r[0] == "SUCCESS"]
    insufficient = [r for r in results if r[0] == "INSUFFICIENT_FUNDS"]

    assert len(successes) == 1, f"Expected exactly 1 success, got: {results}"
    assert len(insufficient) == 4, f"Expected 4 insufficient funds rejections, got: {results}"

    # 4. Invariant & Reconciliation verification on PostgreSQL
    verify_session = pg_session_factory()
    try:
        wallet = verify_session.get(UserWallet, wallet_id)
        assert wallet.balance == Decimal("0.00")
        assert wallet.total_spent == Decimal("100.00")
        assert wallet.total_earned == Decimal("100.00")

        # Check contiguous sequences: Tx 1 (credit 100), Tx 2 (debit 100)
        txs = list(
            verify_session.scalars(
                select(WalletTransaction)
                .where(WalletTransaction.wallet_id == wallet_id)
                .order_by(WalletTransaction.wallet_sequence.asc())
            )
        )
        assert len(txs) == 2
        assert [tx.wallet_sequence for tx in txs] == [1, 2]
        assert txs[0].type == "ADMIN_CREDIT"
        assert txs[0].available_delta == Decimal("100.00")
        assert txs[1].type == "STORE_PURCHASE"
        assert txs[1].available_delta == Decimal("-100.00")

        # Run full cross-domain reconciliation
        recon = ReconciliationService(verify_session)
        report = recon.reconcile_cross_domain(wallet_id)
        assert report.is_valid is True, f"Reconciliation failed: {report.errors}"
    finally:
        verify_session.close()


def test_pg_concurrent_refund_idempotency_and_clawback(
    pg_session_factory,
    shared_catalog,
    phase7a_settings: Settings,
):
    """5 concurrent refund workers racing on the same order result in exactly 1 refund and 1 ticket clawback."""
    # 1. Setup order fulfilled via wallet with earned tickets
    setup_session = pg_session_factory()
    try:
        user = User(
            telegram_user_id=100202,
            username="pg_refund_target",
            first_name="RefundTarget",
        )
        setup_session.add(user)
        setup_session.commit()
        setup_session.refresh(user)

        user_id = user.id
        tg_id = user.telegram_user_id

        wallet_svc = WalletService(setup_session)
        wallet = wallet_svc.get_or_create_wallet(user_id)
        wallet_svc.credit(
            wallet_id=wallet.id,
            amount=Decimal("100.00"),
            type="ADMIN_CREDIT",
            reference_type="admin",
            reference_id="pg_refund_init",
        )
        setup_session.commit()
        wallet_id = wallet.id

        order_svc = OrderService(setup_session, phase7a_settings)
        checkout_sess = order_svc.start_checkout(
            telegram_user_id=tg_id,
            product_id=801,
            quantity=1,
        )
        order_svc.set_checkout_payment_details(checkout_sess.id, "subzone_wallet")
        order, payment = order_svc.checkout_with_wallet(checkout_sess.id)

        # Transition order to FULFILLED (earns 2 tickets)
        fulfillment_svc = FulfillmentService(setup_session, phase7a_settings)
        fulfillment_svc._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "sys", "delivering")
        fulfillment_svc._transition(order, OrderStatus.FULFILLED, "sys", "delivered")

        # Customer requests refund: FULFILLED -> REFUND_PENDING
        fulfillment_svc._transition(order, OrderStatus.REFUND_PENDING, "sys", "refund requested")
        setup_session.commit()
        order_id = order.id

        # Verify tickets before refund
        ticket_svc = TicketService(setup_session)
        bal = ticket_svc.get_balance(user_id)
        assert bal.available_tickets == 2
    finally:
        setup_session.close()

    # 2. Race 5 parallel threads calling admin_transition_order to REFUNDED
    barrier = threading.Barrier(5)
    results = []

    def _worker():
        worker_session = pg_session_factory()
        try:
            worker_fulfillment = FulfillmentService(worker_session, phase7a_settings)
            barrier.wait(timeout=10.0)
            res_order = worker_fulfillment.admin_transition_order(
                order_id=order_id,
                target=OrderStatus.REFUNDED,
                actor_id="admin:99",
                reason="Concurrent refund test",
            )
            return ("SUCCESS", res_order.status)
        except InvalidTransition as exc:
            return ("INVALID_TRANSITION", str(exc))
        except Exception as exc:
            return ("ERROR", type(exc).__name__, str(exc))
        finally:
            worker_session.close()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(_worker) for _ in range(5)]
        for f in as_completed(futures):
            results.append(f.result())

    # 3. All 5 return SUCCESS idempotently (admin_transition_order is idempotent when target status is reached)
    successes = [r for r in results if r[0] == "SUCCESS"]
    assert len(successes) == 5, f"Expected all 5 workers to succeed idempotently, got: {results}"

    # 4. Verify DB state on PostgreSQL
    verify_session = pg_session_factory()
    try:
        # Wallet refunded exactly once (+100.00 EGP, final balance is 100.00 EGP)
        wallet = verify_session.get(UserWallet, wallet_id)
        assert wallet.balance == Decimal("100.00")

        refund_txs = list(
            verify_session.scalars(
                select(WalletTransaction).where(
                    WalletTransaction.wallet_id == wallet_id,
                    WalletTransaction.type == "ORDER_REFUND",
                )
            )
        )
        assert len(refund_txs) == 1, f"Expected 1 ORDER_REFUND transaction, got {len(refund_txs)}"
        assert refund_txs[0].available_delta == Decimal("100.00")

        # Ticket clawback executed exactly once: available tickets = 0
        ticket_svc = TicketService(verify_session)
        bal = ticket_svc.get_balance(user_id)
        assert bal.available_tickets == 0

        settlement = verify_session.get(OrderTicketRefundSettlement, order_id)
        assert settlement is not None
        assert settlement.status == "SETTLED"
        assert settlement.clawback_tickets == 2

        # Full cross-domain reconciliation
        recon = ReconciliationService(verify_session)
        report = recon.reconcile_cross_domain(wallet_id)
        assert report.is_valid is True, f"Reconciliation failed: {report.errors}"
    finally:
        verify_session.close()


def test_pg_concurrent_wallet_checkouts_independent_customers(
    pg_session_factory,
    shared_catalog,
    phase7a_settings: Settings,
):
    """5 distinct customers checking out simultaneously all succeed without contention."""
    setup_session = pg_session_factory()
    customer_info = []
    try:
        for i in range(1, 6):
            user = User(
                telegram_user_id=100300 + i,
                username=f"pg_indep_user_{i}",
                first_name=f"IndepUser{i}",
            )
            setup_session.add(user)
            setup_session.commit()
            setup_session.refresh(user)

            wallet_svc = WalletService(setup_session)
            wallet = wallet_svc.get_or_create_wallet(user.id)
            wallet_svc.credit(
                wallet_id=wallet.id,
                amount=Decimal("100.00"),
                type="ADMIN_CREDIT",
                reference_type="admin",
                reference_id=f"pg_indep_init_{i}",
            )
            setup_session.commit()

            order_svc = OrderService(setup_session, phase7a_settings)
            sess = order_svc.start_checkout(
                telegram_user_id=user.telegram_user_id,
                product_id=801,
                quantity=1,
            )
            order_svc.set_checkout_payment_details(sess.id, "subzone_wallet")
            setup_session.commit()

            customer_info.append((user.id, wallet.id, sess.id))
    finally:
        setup_session.close()

    # Race 5 workers simultaneously
    barrier = threading.Barrier(5)
    results = []

    def _worker(sess_id: str):
        worker_session = pg_session_factory()
        try:
            worker_order_svc = OrderService(worker_session, phase7a_settings)
            barrier.wait(timeout=10.0)
            order, pmt = worker_order_svc.checkout_with_wallet(sess_id)
            return ("SUCCESS", order.id)
        except Exception as exc:
            return ("ERROR", type(exc).__name__, str(exc))
        finally:
            worker_session.close()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(_worker, c[2]) for c in customer_info]
        for f in as_completed(futures):
            results.append(f.result())

    assert all(r[0] == "SUCCESS" for r in results), f"All checkouts should succeed: {results}"

    # Verify all 5 wallets in PostgreSQL
    verify_session = pg_session_factory()
    try:
        recon = ReconciliationService(verify_session)
        for uid, wid, _ in customer_info:
            wallet = verify_session.get(UserWallet, wid)
            assert wallet.balance == Decimal("0.00")
            assert wallet.total_spent == Decimal("100.00")
            rep = recon.reconcile_cross_domain(wid)
            assert rep.is_valid is True, f"Reconciliation failed for wallet {wid}: {rep.errors}"
    finally:
        verify_session.close()


def test_pg_concurrent_admin_transition_populate_existing(
    pg_session_factory,
    phase7a_settings: Settings,
):
    """FIND-03B: Multi-threaded PostgreSQL 16 test proving ORM cache refresh via populate_existing=True.

    Sequence:
      1. Setup: User with wallet, Order paid via wallet in FULFILLMENT_PENDING.
      2. Session B loads Order (status='FULFILLMENT_PENDING') into its identity map.
      3. Session B signals b_loaded event.
      4. Session A loads Order, acquires lock (with_for_update), transitions to CANCELLED, and commits.
      5. Session A signals a_committed event.
      6. Meanwhile, Session B was waiting, unblocks, and calls admin_transition_order(target=CANCELLED).
      7. Session B acquires the lock, refreshes the Order from the newly committed PostgreSQL row,
         observes old_status == CANCELLED == target, and returns idempotently without raising InvalidTransition.
      8. Asserts: exactly 1 state transition, exactly 1 financial refund credited, exactly 1 refund transaction.
    """
    setup_session = pg_session_factory()
    try:
        user = User(telegram_user_id=888001, username="admin_race_user", first_name="RaceUser")
        setup_session.add(user)
        setup_session.flush()

        wallet_svc = WalletService(setup_session)
        wallet = wallet_svc.get_or_create_wallet(user.id)
        wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "pg_admin_init")
        setup_session.commit()

        order_svc = OrderService(setup_session, phase7a_settings)
        sess = order_svc.start_checkout(user.telegram_user_id, product_id=801, quantity=1)
        order_svc.set_checkout_payment_details(sess.id, "subzone_wallet")
        order, pmt = order_svc.checkout_with_wallet(sess.id)
        setup_session.commit()

        # Move order to FULFILLMENT_REVIEW so CANCELLED is a valid transition per ALLOWED_TRANSITIONS
        fulfillment_svc = FulfillmentService(setup_session, settings=phase7a_settings)
        fulfillment_svc._transition(order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "Stock check needed")
        setup_session.commit()

        order_id = order.id
        user_id = user.id
        wallet_id = wallet.id
    finally:
        setup_session.close()

    b_loaded = threading.Event()
    a_committed = threading.Event()
    results = {}

    def _worker_b():
        b_session = pg_session_factory()
        try:
            # Step 1: Pre-load order into identity map (status is FULFILLMENT_REVIEW)
            cached_order = b_session.get(Order, order_id)
            assert cached_order.status == OrderStatus.FULFILLMENT_REVIEW.value
            b_loaded.set()

            # Wait for Session A to commit the CANCELLED transition
            assert a_committed.wait(timeout=10.0), "Session A failed to commit in time"

            # Step 2: Attempt admin transition to CANCELLED
            b_fulfillment = FulfillmentService(b_session, settings=phase7a_settings)
            res_order = b_fulfillment.admin_transition_order(
                order_id=order_id,
                target=OrderStatus.CANCELLED,
                actor_id="admin:worker_b",
                reason="Cancellation attempt B",
            )
            results["b"] = ("SUCCESS", res_order.status)
        except Exception as exc:
            results["b"] = ("ERROR", type(exc).__name__, str(exc))
        finally:
            b_session.close()

    def _worker_a():
        a_session = pg_session_factory()
        try:
            # Wait until Session B has cached the order
            assert b_loaded.wait(timeout=10.0), "Session B failed to load order in time"

            a_fulfillment = FulfillmentService(a_session, settings=phase7a_settings)
            res_order = a_fulfillment.admin_transition_order(
                order_id=order_id,
                target=OrderStatus.CANCELLED,
                actor_id="admin:worker_a",
                reason="Cancellation attempt A",
            )
            results["a"] = ("SUCCESS", res_order.status)
            a_committed.set()
        except Exception as exc:
            results["a"] = ("ERROR", type(exc).__name__, str(exc))
            a_committed.set()
        finally:
            a_session.close()

    t_b = threading.Thread(target=_worker_b)
    t_a = threading.Thread(target=_worker_a)

    t_b.start()
    t_a.start()

    t_a.join(timeout=15.0)
    t_b.join(timeout=15.0)

    assert results.get("a") == ("SUCCESS", "CANCELLED"), f"Worker A failed: {results.get('a')}"
    assert results.get("b") == ("SUCCESS", "CANCELLED"), f"Worker B failed: {results.get('b')}"

    # Verify exactly 1 refund in PostgreSQL
    verify_session = pg_session_factory()
    try:
        final_wallet = verify_session.get(UserWallet, wallet_id)
        assert final_wallet.balance == Decimal("100.00"), f"Expected 100.00 EGP after single refund, got {final_wallet.balance}"

        refund_txs = list(
            verify_session.scalars(
                select(WalletTransaction).where(
                    WalletTransaction.reference_type == "order",
                    WalletTransaction.reference_id == str(order_id),
                    WalletTransaction.type == "ORDER_REFUND",
                )
            ).all()
        )
        assert len(refund_txs) == 1, f"Expected exactly 1 ORDER_REFUND transaction, found {len(refund_txs)}"

        recon = ReconciliationService(verify_session)
        report = recon.reconcile_cross_domain(wallet_id)
        assert report.is_valid is True, f"Cross-domain reconciliation failed: {report.errors}"
    finally:
        verify_session.close()
