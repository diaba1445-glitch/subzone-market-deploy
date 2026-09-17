"""tests/test_phase6_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Multi-Rank Locking & FIFO Provenance Test Suite (Phase 6).
Validates Phase 6 Ticket Earning, Store Events, and Refund Clawback against a real PostgreSQL 16 server:
  - True thread/connection isolation: each worker has its own SQLAlchemy Session and DB connection.
  - Multi-rank lock hierarchy (Rank 5 Order -> Rank 6.5 Referral -> Rank 8 CustomerTicketBalance).
  - Tests A through J from the approved Phase 6 Architecture (Revision 6):
      * Test A:  Duplicate Order Fulfillment (Idempotency, Safety, Source Attribution)
      * Test B:  Interleaved Earning vs Play (Serializability, Safety, FIFO Attribution)
      * Test C:  Simultaneous Order Fulfillments Racing (Serializability, Safety, Idempotency)
      * Test D1: Concurrent Referral Fulfillment Racing (Serializability, Idempotency, Safety)
      * Test D2: Premature Payment Barrier (Safety, Milestone Boundary Enforcement)
      * Test E:  Refund vs Luck Play Race (Serializability, Safety, Non-Commutative outcome proof)
      * Test F:  Concurrent Refund Workers Racing on Settlement PK (Savepoint PK conflict recovery)
      * Test G:  Refund Then Later Earning (Unrelated Immunity, Zero-clawback durability)
      * Test H:  Spend vs Refund with Mixed Lots (FIFO consumption across multiple order lots)
      * Test I:  Concurrent Earning vs Refund (Referral B Immunity regardless of commit order)
      * Test J:  Refund Replay After Later Earn (No-op retry on existing settlement PK)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
import tempfile
import threading
import uuid

import pgserver
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    CustomerTicket,
    CustomerTicketBalance,
    Order,
    OrderTicketRefundSettlement,
    Product,
    Provider,
    Referral,
    User,
)
from app.services.fulfillment import FulfillmentService
from app.services.order_ticket_refund_service import (
    OrderTicketRefundService,
    reconstruct_fifo_lots,
)
from app.services.referral_service import ReferralService
from app.services.ticket_reconciliation import TicketReconciliationService
from app.services.ticket_service import (
    InsufficientTicketsError,
    TicketService,
)
from app.state_machine import OrderStatus


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & triggers."""
    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_phase6_concurrency_test;"))

        test_uri = srv.get_uri("subzone_phase6_concurrency_test")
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
def phase6_settings():
    return Settings(
        ticket_earning_enabled=True,
        ticket_earning_egp_per_ticket=Decimal("50.00"),
        referral_ticket_reward=2,
    )


def _create_user(session, telegram_id: int, username: str) -> int:
    user = User(
        telegram_user_id=telegram_id,
        username=username,
        first_name="Postgres",
        last_name="Phase6User",
    )
    session.add(user)
    session.commit()
    return user.id


def _create_product(session) -> int:
    cat = session.scalar(select(Category).where(Category.slug == "pg-cat"))
    if not cat:
        cat = Category(name="PG Category", slug="pg-cat")
        session.add(cat)
        session.flush()

    prov = session.scalar(select(Provider).where(Provider.slug == "pg-prov"))
    if not prov:
        prov = Provider(id=20, slug="pg-prov", name="PG Provider", is_active=True)
        session.add(prov)
        session.flush()

    prod = session.scalar(select(Product).where(Product.name == "PG 500 EGP Product"))
    if not prod:
        prod = Product(
            name="PG 500 EGP Product",
            customer_price=Decimal("500.00"),
            supplier_cost=Decimal("300.00"),
            currency="EGP",
            is_active=True,
            store_visible=True,
            provider_id=prov.id,
            category_id=cat.id,
            supplier_product_id="pg_prod_500",
        )
        session.add(prod)
        session.commit()
    return prod.id


def _create_order(
    session,
    user_id: int,
    product_id: int,
    amount: Decimal = Decimal("500.00"),
    status: str = OrderStatus.FULFILLMENT_PROCESSING.value,
) -> int:
    order = Order(
        user_id=user_id,
        product_id=product_id,
        quantity=1,
        currency="EGP",
        customer_price=amount,
        customer_amount=amount,
        supplier_cost=Decimal("300.00"),
        status=status,
        internal_order_id=f"ord_pg_{uuid.uuid4().hex[:12]}",
    )
    session.add(order)
    session.commit()
    return order.id


# ===========================================================================
# Test A: Duplicate Order Fulfillment (Idempotency, Safety, Source Attribution)
# ===========================================================================

def test_pg_test_a_duplicate_order_fulfillment(pg_session_factory, phase6_settings):
    """Test A: Concurrent or repeated fulfillment requests for the same order produce exactly one credit."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800001, "pg_user_a")
        pid = _create_product(session)
        oid = _create_order(session, uid, pid, amount=Decimal("500.00"))

    def _worker():
        s = pg_session_factory()
        try:
            order = s.get(Order, oid)
            ful_svc = FulfillmentService(s, settings=phase6_settings)
            ful_svc._transition(order, OrderStatus.FULFILLED)
            s.commit()
            return True
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_worker) for _ in range(2)]
        for f in as_completed(futures):
            f.result()

    with pg_session_factory() as s:
        # Exactly 1 CustomerTicket row: delta=10, sequence=1
        tickets = list(s.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == uid)))
        assert len(tickets) == 1
        assert tickets[0].ticket_sequence == 1
        assert tickets[0].delta == 10
        assert tickets[0].source_type == "ORDER_PURCHASE"
        assert tickets[0].source_id == str(oid)

        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 10
        assert bal.total_earned_tickets == 10
        assert bal.total_spent_tickets == 0

        # Reconciliation Invariants 1-10 pass
        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test B: Interleaved Earning vs Play (Serializability, Safety, FIFO Attribution)
# ===========================================================================

def test_pg_test_b_interleaved_earning_vs_play(pg_session_factory, phase6_settings):
    """Test B: Interleaved Order A earn, burn 3, Order B earn, burn 5 preserves exact FIFO provenance."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800002, "pg_user_b")
        pid = _create_product(session)
        oid_a = _create_order(session, uid, pid, amount=Decimal("500.00"))
        oid_b = _create_order(session, uid, pid, amount=Decimal("500.00"))

    # Step 1: Order A fulfills (+10)
    with pg_session_factory() as s:
        ord_a = s.get(Order, oid_a)
        FulfillmentService(s, settings=phase6_settings)._transition(ord_a, OrderStatus.FULFILLED)
        s.commit()

    # Step 2: Burn 3 tickets
    with pg_session_factory() as s:
        TicketService(s).spend_tickets(uid, 3, "LUCK_EVENT_BURN", "att_b_1")
        s.commit()

    # Step 3: Order B fulfills (+10)
    with pg_session_factory() as s:
        ord_b = s.get(Order, oid_b)
        FulfillmentService(s, settings=phase6_settings)._transition(ord_b, OrderStatus.FULFILLED)
        s.commit()

    # Step 4: Burn 5 tickets
    with pg_session_factory() as s:
        TicketService(s).spend_tickets(uid, 5, "LUCK_EVENT_BURN", "att_b_2")
        s.commit()

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 12  # 10 - 3 + 10 - 5 = 12
        assert bal.total_earned_tickets == 20
        assert bal.total_spent_tickets == 8

        # Verify exact FIFO lot attribution
        refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
        active_lots, lot_index = refund_svc.reconstruct_fifo_lots(uid)
        assert len(active_lots) == 2

        lot_a = lot_index[("ORDER_PURCHASE", str(oid_a))]
        lot_b = lot_index[("ORDER_PURCHASE", str(oid_b))]

        assert lot_a.earned == 10
        assert lot_a.burned == 8  # 3 from first burn + 5 from second burn = 8
        assert lot_a.remaining == 2

        assert lot_b.earned == 10
        assert lot_b.burned == 0  # untouched by FIFO
        assert lot_b.remaining == 10

        assert lot_a.remaining + lot_b.remaining == bal.available_tickets == 12

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test C: Simultaneous Order Fulfillments Racing (Serializability, Safety, Idempotency)
# ===========================================================================

def test_pg_test_c_simultaneous_order_fulfillments(pg_session_factory, phase6_settings):
    """Test C: Two simultaneous fulfillments racing for the same customer serialize cleanly at Rank 8."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800003, "pg_user_c")
        pid = _create_product(session)
        oid_1 = _create_order(session, uid, pid, amount=Decimal("500.00"))
        oid_2 = _create_order(session, uid, pid, amount=Decimal("500.00"))

    barrier = threading.Barrier(2)

    def _worker(order_id: int):
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            order = s.get(Order, order_id)
            ful_svc = FulfillmentService(s, settings=phase6_settings)
            ful_svc._transition(order, OrderStatus.FULFILLED)
            s.commit()
            return True
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(_worker, oid_1)
        f2 = executor.submit(_worker, oid_2)
        f1.result()
        f2.result()

    with pg_session_factory() as s:
        tickets = list(s.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == uid).order_by(CustomerTicket.ticket_sequence.asc())))
        assert len(tickets) == 2
        assert [t.ticket_sequence for t in tickets] == [1, 2]
        assert [t.balance_after for t in tickets] == [10, 20]

        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 20
        assert bal.total_earned_tickets == 20
        assert bal.total_spent_tickets == 0

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test D1: Concurrent Referral Fulfillment Racing (Serializability, Idempotency, Safety)
# ===========================================================================

def test_pg_test_d1_concurrent_referral_fulfillment(pg_session_factory, phase6_settings):
    """Test D1: Concurrent workers fulfilling referee's order serialize on Rank 6.5 lock."""
    with pg_session_factory() as session:
        referrer_id = _create_user(session, 800004, "pg_referrer_d1")
        referee_id = _create_user(session, 800005, "pg_referee_d1")
        pid = _create_product(session)
        oid = _create_order(session, referee_id, pid, amount=Decimal("500.00"))

        ref = Referral(referrer_id=referrer_id, referee_id=referee_id, status="PENDING")
        session.add(ref)
        session.commit()

    barrier = threading.Barrier(2)

    def _worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            ref_svc = ReferralService(s, phase6_settings)
            order = s.get(Order, oid)
            ref_svc.settle_referral_ticket_reward(order)
            s.commit()
            return True
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_worker) for _ in range(2)]
        for f in as_completed(futures):
            f.result()

    with pg_session_factory() as s:
        # Exactly one referral reward (+2) granted to referrer
        ref_tickets = list(s.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == referrer_id)))
        assert len(ref_tickets) == 1
        assert ref_tickets[0].delta == 2
        assert ref_tickets[0].source_type == "REFERRAL_FULFILLED"

        ref_bal = TicketService(s).get_or_create_balance(referrer_id)
        assert ref_bal.available_tickets == 2
        assert ref_bal.total_earned_tickets == 2

        recon = TicketReconciliationService(s).reconcile_customer(referrer_id)
        assert recon.is_valid is True


# ===========================================================================
# Test D2: Premature Payment Barrier (Safety, Milestone Boundary Enforcement)
# ===========================================================================

def test_pg_test_d2_premature_payment_barrier(pg_session_factory, phase6_settings):
    """Test D2: Order moving to PAYMENT_CONFIRMED awards zero spendable tickets."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800006, "pg_user_d2")
        pid = _create_product(session)
        oid = _create_order(session, uid, pid, amount=Decimal("500.00"), status=OrderStatus.PAYMENT_PENDING.value)

        order = session.get(Order, oid)
        ful_svc = FulfillmentService(session, settings=phase6_settings)
        ful_svc._transition(order, OrderStatus.PAYMENT_CONFIRMED)
        session.commit()

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 0
        assert bal.total_earned_tickets == 0
        assert len(list(s.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == uid)))) == 0


# ===========================================================================
# Test E: Refund vs Luck Play Race (Serializability, Non-Commutativity)
# ===========================================================================

def test_pg_test_e_refund_vs_luck_play_race(pg_session_factory, phase6_settings):
    """Test E: Concurrent Spend(8) vs Refund(10) proves serializability and non-commutativity."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800007, "pg_user_e")
        pid = _create_product(session)
        oid = _create_order(session, uid, pid, amount=Decimal("500.00"))

        order = session.get(Order, oid)
        FulfillmentService(session, settings=phase6_settings)._transition(order, OrderStatus.FULFILLED)
        session.commit()

    barrier = threading.Barrier(2)

    spend_result = {"status": None}
    refund_result = {"status": None}

    def _spend_worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            TicketService(s).spend_tickets(uid, 8, "LUCK_EVENT_BURN", "att_e_1")
            s.commit()
            spend_result["status"] = "SUCCESS"
        except InsufficientTicketsError:
            s.rollback()
            spend_result["status"] = "INSUFFICIENT_TICKETS"
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def _refund_worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
            settlement = refund_svc.process_order_refund_clawback(oid)
            s.commit()
            refund_result["status"] = "SUCCESS"
            refund_result["clawback"] = settlement.clawback_tickets
            refund_result["unrecovered"] = settlement.unrecovered_tickets
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_s = executor.submit(_spend_worker)
        f_r = executor.submit(_refund_worker)
        f_s.result()
        f_r.result()

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        # In both serializations, available_tickets must be 0 and non-negative
        assert bal.available_tickets == 0

        if spend_result["status"] == "SUCCESS":
            # Serialization 1: Spend committed first -> burned 8, clawed back 2
            assert refund_result["clawback"] == 2
            assert refund_result["unrecovered"] == 8
            assert bal.total_spent_tickets == 10
        else:
            # Serialization 2: Refund committed first -> clawed back 10, spend rejected
            assert refund_result["clawback"] == 10
            assert refund_result["unrecovered"] == 0
            assert bal.total_spent_tickets == 10

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test F: Concurrent Refund Workers Racing on Settlement PK
# ===========================================================================

def test_pg_test_f_concurrent_refund_workers_savepoint_recovery(pg_session_factory, phase6_settings):
    """Test F: Two workers racing to refund Order A. Nested savepoint recovers from PK conflict."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800008, "pg_user_f")
        pid = _create_product(session)
        oid = _create_order(session, uid, pid, amount=Decimal("500.00"))

        order = session.get(Order, oid)
        FulfillmentService(session, settings=phase6_settings)._transition(order, OrderStatus.FULFILLED)
        session.commit()

    barrier = threading.Barrier(2)

    def _refund_worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
            settlement = refund_svc.process_order_refund_clawback(oid)
            s.commit()
            return settlement.status, settlement.clawback_tickets
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(_refund_worker)
        f2 = executor.submit(_refund_worker)
        res1 = f1.result()
        res2 = f2.result()

    assert res1[0] == "SETTLED"
    assert res2[0] == "SETTLED"

    with pg_session_factory() as s:
        settlements = list(s.scalars(select(OrderTicketRefundSettlement).where(OrderTicketRefundSettlement.order_id == oid)))
        assert len(settlements) == 1
        assert settlements[0].clawback_tickets == 10
        assert settlements[0].unrecovered_tickets == 0

        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 0
        assert bal.total_spent_tickets == 10

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test G: Refund Then Later Earning (Unrelated Immunity)
# ===========================================================================

def test_pg_test_g_refund_then_later_earning(pg_session_factory, phase6_settings):
    """Test G: Order A refunded with 0 clawback (all burned). Later, Referral B fulfills (+5).
    Referral B retains all 5 tickets.
    """
    with pg_session_factory() as session:
        uid = _create_user(session, 800009, "pg_user_g")
        pid = _create_product(session)
        oid_a = _create_order(session, uid, pid, amount=Decimal("500.00"))

        order_a = session.get(Order, oid_a)
        FulfillmentService(session, settings=phase6_settings)._transition(order_a, OrderStatus.FULFILLED)
        # Burn all 10 tickets
        TicketService(session).spend_tickets(uid, 10, "LUCK_EVENT_BURN", "att_g_all")
        session.commit()

    # Refund Order A -> 0 clawback
    with pg_session_factory() as s:
        refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
        settlement = refund_svc.process_order_refund_clawback(oid_a)
        s.commit()
        assert settlement.clawback_tickets == 0
        assert settlement.unrecovered_tickets == 10

    # Later: Customer earns 5 tickets from Referral
    with pg_session_factory() as s:
        TicketService(s).earn_tickets(uid, 5, "REFERRAL_FULFILLED", "ref_grant_g")
        s.commit()

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        assert bal.available_tickets == 5
        assert bal.total_earned_tickets == 15
        assert bal.total_spent_tickets == 10

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test H: Spend vs Refund with Mixed Lots
# ===========================================================================

def test_pg_test_h_spend_vs_refund_mixed_lots(pg_session_factory, phase6_settings):
    """Test H: Order A (+10), Order B (+10), Burn 5 (consumed from A).
    Refund Order A claws back 5 from A. Lot B retains all 10 tickets.
    """
    with pg_session_factory() as session:
        uid = _create_user(session, 800010, "pg_user_h")
        pid = _create_product(session)
        oid_a = _create_order(session, uid, pid, amount=Decimal("500.00"))
        oid_b = _create_order(session, uid, pid, amount=Decimal("500.00"))

        # Fulfill Order A (+10)
        ord_a = session.get(Order, oid_a)
        FulfillmentService(session, settings=phase6_settings)._transition(ord_a, OrderStatus.FULFILLED)

        # Fulfill Order B (+10)
        ord_b = session.get(Order, oid_b)
        FulfillmentService(session, settings=phase6_settings)._transition(ord_b, OrderStatus.FULFILLED)

        # Burn 5 (consumed from oldest Lot A)
        TicketService(session).spend_tickets(uid, 5, "LUCK_EVENT_BURN", "att_h_1")
        session.commit()

    # Refund Order A
    with pg_session_factory() as s:
        refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
        settlement = refund_svc.process_order_refund_clawback(oid_a)
        s.commit()
        assert settlement.clawback_tickets == 5
        assert settlement.unrecovered_tickets == 5

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        # Lot B retains all 10 tickets!
        assert bal.available_tickets == 10
        assert bal.total_earned_tickets == 20
        assert bal.total_spent_tickets == 10  # 5 burned + 5 clawed back

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test I: Concurrent Earning vs Refund (Referral B Immunity)
# ===========================================================================

def test_pg_test_i_concurrent_earning_vs_refund(pg_session_factory, phase6_settings):
    """Test I: Concurrent Order A refund and Referral B earning preserves Referral B immunity."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800011, "pg_user_i")
        pid = _create_product(session)
        oid_a = _create_order(session, uid, pid, amount=Decimal("500.00"))

        ord_a = session.get(Order, oid_a)
        FulfillmentService(session, settings=phase6_settings)._transition(ord_a, OrderStatus.FULFILLED)
        # Burn 8 (leaving 2 in Lot A)
        TicketService(session).spend_tickets(uid, 8, "LUCK_EVENT_BURN", "att_i_burn")
        session.commit()

    barrier = threading.Barrier(2)

    def _refund_worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            refund_svc = OrderTicketRefundService(s, settings=phase6_settings)
            settlement = refund_svc.process_order_refund_clawback(oid_a)
            s.commit()
            return settlement.clawback_tickets
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def _earn_worker():
        s = pg_session_factory()
        try:
            barrier.wait(timeout=5)
            TicketService(s).earn_tickets(uid, 5, "REFERRAL_FULFILLED", "ref_grant_i")
            s.commit()
            return 5
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_r = executor.submit(_refund_worker)
        f_e = executor.submit(_earn_worker)
        clawback = f_r.result()
        earned = f_e.result()

    # Order A must only claw back its remaining 2 tickets
    assert clawback == 2
    assert earned == 5

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        # Referral B retains full 5 tickets
        assert bal.available_tickets == 5
        assert bal.total_earned_tickets == 15
        assert bal.total_spent_tickets == 10

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Test J: Refund Replay After Later Earn
# ===========================================================================

def test_pg_test_j_refund_replay_after_later_earn(pg_session_factory, phase6_settings):
    """Test J: Re-running refund after subsequent earnings is a durable no-op."""
    with pg_session_factory() as session:
        uid = _create_user(session, 800012, "pg_user_j")
        pid = _create_product(session)
        oid_a = _create_order(session, uid, pid, amount=Decimal("500.00"))
        oid_b = _create_order(session, uid, pid, amount=Decimal("500.00"))

        # Order A fulfills (+10)
        ord_a = session.get(Order, oid_a)
        FulfillmentService(session, settings=phase6_settings)._transition(ord_a, OrderStatus.FULFILLED)
        session.commit()

    # Refund Order A (claws back 10)
    with pg_session_factory() as s:
        settlement = OrderTicketRefundService(s, settings=phase6_settings).process_order_refund_clawback(oid_a)
        s.commit()
        assert settlement.clawback_tickets == 10

    # Later: Order B fulfills (+10)
    with pg_session_factory() as s:
        ord_b = s.get(Order, oid_b)
        FulfillmentService(s, settings=phase6_settings)._transition(ord_b, OrderStatus.FULFILLED)
        s.commit()

    # Re-running Order A refund must be an idempotent no-op
    with pg_session_factory() as s:
        settlement_retry = OrderTicketRefundService(s, settings=phase6_settings).process_order_refund_clawback(oid_a)
        s.commit()
        assert settlement_retry.clawback_tickets == 10

    with pg_session_factory() as s:
        bal = TicketService(s).get_or_create_balance(uid)
        # Order B's 10 tickets must be completely untouched
        assert bal.available_tickets == 10
        assert bal.total_earned_tickets == 20
        assert bal.total_spent_tickets == 10

        recon = TicketReconciliationService(s).reconcile_customer(uid)
        assert recon.is_valid is True


# ===========================================================================
# Migration 0035 Upgrade & Downgrade Verification on PostgreSQL 16
# ===========================================================================

def test_pg_migration_0035_upgrade_downgrade(pg_session_factory):
    """Verify migration 0035 upgrade and downgrade execute cleanly on PostgreSQL 16."""
    from importlib import import_module
    from alembic.operations import Operations
    from alembic.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect

    mig_0035 = import_module("migrations.versions.0035_order_ticket_refund_settlement")

    engine = pg_session_factory().bind
    with engine.connect() as conn:
        inspector = sa_inspect(conn)
        tables = inspector.get_table_names()
        assert "order_ticket_refund_settlements" in tables

        ctx = MigrationContext.configure(conn)
        op = Operations(ctx)
        orig_op = mig_0035.op
        try:
            mig_0035.op = op

            # Test downgrade
            mig_0035.downgrade()
            conn.commit()

            inspector_down = sa_inspect(conn)
            assert "order_ticket_refund_settlements" not in inspector_down.get_table_names()

            # Test upgrade
            mig_0035.upgrade()
            conn.commit()

            inspector_up = sa_inspect(conn)
            assert "order_ticket_refund_settlements" in inspector_up.get_table_names()
        finally:
            mig_0035.op = orig_op


# ===========================================================================
# PostgreSQL Immutability Trigger Verification
# ===========================================================================

def test_pg_immutability_trigger_enforcement(pg_session_factory, phase6_settings):
    """Direct raw SQL UPDATE and DELETE on order_ticket_refund_settlements are prohibited with SQLSTATE 23506."""
    from sqlalchemy.exc import DBAPIError

    with pg_session_factory() as session:
        uid = _create_user(session, 800099, "pg_user_trg")
        pid = _create_product(session)
        oid = _create_order(session, uid, pid, amount=Decimal("500.00"))

        order = session.get(Order, oid)
        FulfillmentService(session, settings=phase6_settings)._transition(order, OrderStatus.FULFILLED)
        session.commit()

        refund_svc = OrderTicketRefundService(session, settings=phase6_settings)
        refund_svc.process_order_refund_clawback(oid)
        session.commit()

    engine = pg_session_factory().bind
    with engine.connect() as conn:
        # Test direct raw SQL UPDATE
        with pytest.raises(DBAPIError) as exc_update:
            conn.execute(
                text("UPDATE order_ticket_refund_settlements SET clawback_tickets = 999 WHERE order_id = :oid"),
                {"oid": oid},
            )
        assert "23506" in str(exc_update.value) or "PERMISSION DENIED" in str(exc_update.value)
        conn.rollback()

        # Test direct raw SQL DELETE
        with pytest.raises(DBAPIError) as exc_delete:
            conn.execute(
                text("DELETE FROM order_ticket_refund_settlements WHERE order_id = :oid"),
                {"oid": oid},
            )
        assert "23506" in str(exc_delete.value) or "PERMISSION DENIED" in str(exc_delete.value)
        conn.rollback()

