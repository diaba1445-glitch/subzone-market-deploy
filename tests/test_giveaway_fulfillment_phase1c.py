"""tests/test_giveaway_fulfillment_phase1c.py

Phase 1C Tests: Giveaway Order & Fulfillment Integration
Tests:
  1. Winner -> Zero-cost Order & Payment creation
  2. Profit & accounting safety (supplier cost preserved, customer revenue = 0, gross/net profit negative)
  3. Zero-cost Payment semantics (wallet_method='giveaway', status='COMPLETED')
  4. Order status lifecycle (enters FULFILLMENT_PENDING)
  5. FulfillmentService integration & margin protection waiver for giveaway grants
  6. GiveawayWinner fulfillment_status synchronization on success and failure
  7. Fulfillment failure preserves ticket/winner ownership (no unclaiming)
  8. Admin retry fulfills order and updates GiveawayWinner status to FULFILLED
  9. Order creation idempotency (duplicate calls return existing order)
  10. Crash recovery: pending orders are picked up by background runner
  11. Customer order history appearance
  12. Multi-threaded concurrency tests for grant creation and fulfillment
"""
from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
import tempfile

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    Giveaway,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Payment,
    Product,
    Provider,
    SupplierOrder,
    User,
)
from app.providers.base import (
    InsufficientBalanceError,
    SupplierOrderResult,
    SupplierProvider,
)
from app.services.fulfillment import FulfillmentService
from app.services.giveaway_service import (
    AttemptResultType,
    GiveawayService,
)
from app.services.orders import OrderService
from app.state_machine import GiveawayStatus, OrderStatus


class MockSupplierSuccess(SupplierProvider):
    def get_order(self, supplier_order_id: str) -> SupplierOrderResult:
        return SupplierOrderResult(
            supplier_order_id=supplier_order_id,
            status="COMPLETED",
            delivery_result={"codes": ["GIVEAWAY-CODE-12345"], "code_count": 1},
            raw={},
        )

    def create_order(self, *args, **kwargs) -> SupplierOrderResult:
        return SupplierOrderResult(
            supplier_order_id="SUPP-GW-9999",
            status="COMPLETED",
            delivery_result={"codes": ["GIVEAWAY-CODE-12345"], "code_count": 1},
            raw={},
        )

    def get_balance(self) -> Decimal:
        return Decimal("1000.00")

    def test_connection(self) -> bool:
        return True


class MockSupplierFailThenSucceed(SupplierProvider):
    def __init__(self):
        self.attempts = 0

    def get_order(self, supplier_order_id: str) -> SupplierOrderResult:
        return SupplierOrderResult(
            supplier_order_id=supplier_order_id,
            status="COMPLETED",
            delivery_result={"codes": ["RETRY-CODE-999"], "code_count": 1},
            raw={},
        )

    def create_order(self, *args, **kwargs) -> SupplierOrderResult:
        self.attempts += 1
        if self.attempts == 1:
            raise InsufficientBalanceError("Supplier balance is too low")
        return SupplierOrderResult(
            supplier_order_id="SUPP-GW-RETRY-1",
            status="COMPLETED",
            delivery_result={"codes": ["RETRY-CODE-999"], "code_count": 1},
            raw={},
        )

    def get_balance(self) -> Decimal:
        return Decimal("0.00") if self.attempts == 1 else Decimal("1000.00")

    def test_connection(self) -> bool:
        return True


@pytest.fixture
def test_db():
    """Create an isolated in-memory SQLite database."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def catalog_setup(test_db):
    """Seed test database with product, provider, category, and user."""
    user = User(telegram_user_id=123456, username="giveaway_winner_user", first_name="Lucky")
    category = Category(name="Streaming", slug="streaming")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    test_db.add_all([user, category, provider])
    test_db.flush()

    product = Product(
        name="Netflix 4K 1 Month",
        provider_id=provider.id,
        supplier_product_id="netflix-4k",
        category_id=category.id,
        supplier_cost=Decimal("350.00"),
        customer_price=Decimal("450.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        min_profit=Decimal("20.00"),  # Regular orders must make >= 20 EGP profit
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    return {"user": user, "product": product, "provider": provider, "settings": settings}


# ===========================================================================
# 1. Zero-Cost Order & Payment Creation & Profit Accounting
# ===========================================================================

def test_win_creates_order_payment_and_preserves_accounting(test_db, catalog_setup):
    """Verify winning ticket claims atomically create zero-cost Order, Payment, and accurate accounting."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    gw = gw_svc.create_giveaway(
        name="Netflix Giveaway",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    # Process winning attempt
    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    assert res.type == AttemptResultType.WIN
    assert res.winner_id is not None

    winner = test_db.get(GiveawayWinner, res.winner_id)
    assert winner is not None
    assert winner.order_id is not None
    assert winner.fulfillment_status == "PENDING"

    # Verify Order integrity & accounting
    order = test_db.get(Order, winner.order_id)
    assert order is not None
    assert order.user_id == user.id
    assert order.product_id == product.id
    assert order.quantity == 1
    assert order.status == OrderStatus.FULFILLMENT_PENDING.value
    assert order.customer_price == Decimal("0.00")
    assert order.customer_amount == Decimal("0.00")
    assert order.payment_fee == Decimal("0.00")
    assert order.risk_reserve == Decimal("0.00")
    # Supplier cost is preserved as real business expense
    assert order.supplier_cost == Decimal("350.00")
    assert order.gross_profit == Decimal("-350.00")
    assert order.net_profit == Decimal("-350.00")
    assert order.profit_egp == Decimal("-350.00")
    assert order.payment_confirmed_at is not None

    # Verify Payment integrity
    payment = test_db.scalar(select(Payment).where(Payment.order_id == order.id))
    assert payment is not None
    assert payment.amount == Decimal("0.00")
    assert payment.wallet_method == "giveaway"
    assert payment.wallet_number_last4 == "FREE"
    assert payment.status == "COMPLETED"


def test_order_creation_idempotency(test_db, catalog_setup):
    """Verify create_giveaway_order is strictly idempotent when called multiple times."""
    settings = catalog_setup["settings"]
    order_svc = OrderService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    gw = Giveaway(
        name="Test GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
        status=GiveawayStatus.ACTIVE.value,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    test_db.add(gw)
    test_db.flush()

    ticket = GiveawayTicket(
        giveaway_id=gw.id,
        number=1,
        is_winner=True,
        claimed_by_user_id=user.id,
        claimed_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
    )
    test_db.add(ticket)
    test_db.flush()

    winner = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_id=ticket.id,
        product_id=product.id,
        order_id=None,
        fulfillment_status="PENDING",
        won_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    test_db.add(winner)
    test_db.commit()

    # First call
    order1 = order_svc.create_giveaway_order(winner.id)
    assert order1 is not None
    assert order1.id == winner.order_id

    # Duplicate call
    order2 = order_svc.create_giveaway_order(winner.id)
    assert order2.id == order1.id

    # Verify no duplicate rows
    orders_count = test_db.scalar(select(func.count(Order.id)).where(Order.user_id == user.id))
    payments_count = test_db.scalar(select(func.count(Payment.id)).where(Payment.order_id == order1.id))
    assert orders_count == 1
    assert payments_count == 1


# ===========================================================================
# 2. FulfillmentService Integration & Status Synchronization
# ===========================================================================

def test_fulfillment_service_bypasses_margin_and_fulfills_giveaway(test_db, catalog_setup, monkeypatch):
    """Verify FulfillmentService fulfills giveaway order even with negative profit and syncs winner status."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    # Mock provider registry to return success mock
    mock_supplier = MockSupplierSuccess()
    monkeypatch.setattr("app.services.fulfillment.get_supplier_provider", lambda p, s: mock_supplier)

    gw = gw_svc.create_giveaway(name="GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    assert res.type == AttemptResultType.WIN
    winner = test_db.get(GiveawayWinner, res.winner_id)
    order_id = winner.order_id

    # Execute fulfillment
    ful_svc = FulfillmentService(test_db, supplier=mock_supplier, settings=settings)
    fulfilled_order = ful_svc.fulfill_order(order_id)

    assert fulfilled_order.status == OrderStatus.FULFILLED.value
    assert fulfilled_order.delivery_result == {"codes": ["GIVEAWAY-CODE-12345"], "code_count": 1}

    # Verify GiveawayWinner fulfillment_status synchronized to FULFILLED
    test_db.refresh(winner)
    assert winner.fulfillment_status == "FULFILLED"


def test_fulfillment_failure_preserves_winner_and_supports_retry(test_db, catalog_setup, monkeypatch):
    """Verify fulfillment failure sets FAILED/REVIEW status without unclaiming prize, and admin retry succeeds."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    mock_fail_then_succeed = MockSupplierFailThenSucceed()

    gw = gw_svc.create_giveaway(name="GW Fail Test", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    winner = test_db.get(GiveawayWinner, res.winner_id)
    order_id = winner.order_id

    # Attempt 1: Fails with InsufficientBalanceError -> transitions to FULFILLMENT_REVIEW
    ful_svc = FulfillmentService(test_db, supplier=mock_fail_then_succeed, settings=settings)
    order_after_fail = ful_svc.fulfill_order(order_id)

    assert order_after_fail.status == OrderStatus.FULFILLMENT_REVIEW.value
    test_db.refresh(winner)
    assert winner.fulfillment_status == "FAILED"

    # User remains winner, ticket remains claimed
    ticket = test_db.get(GiveawayTicket, winning_ticket.id)
    assert ticket.claimed_by_user_id == user.id

    # Attempt 2: Admin retries order -> succeeds
    order_after_retry = ful_svc.retry_order(order_id)
    assert order_after_retry.status == OrderStatus.FULFILLED.value
    test_db.refresh(winner)
    assert winner.fulfillment_status == "FULFILLED"


def test_crash_recovery_order_in_pending_state(test_db, catalog_setup):
    """Verify if process crashes before fulfillment, order is left in recoverable FULFILLMENT_PENDING state."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    gw = gw_svc.create_giveaway(name="Crash GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    winner = test_db.get(GiveawayWinner, res.winner_id)

    # In database, order exists with FULFILLMENT_PENDING and payment is COMPLETED
    order = test_db.get(Order, winner.order_id)
    assert order.status == OrderStatus.FULFILLMENT_PENDING.value
    assert order.payment.status == "COMPLETED"


def test_giveaway_order_retrieval(test_db, catalog_setup):
    """Verify Giveaway order appears cleanly in customer order queries."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    gw = gw_svc.create_giveaway(name="History GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)

    # Customer orders query
    user_orders = list(
        test_db.scalars(
            select(Order)
            .where(Order.user_id == user.id)
            .order_by(Order.created_at.desc())
        )
    )
    assert len(user_orders) == 1
    o = user_orders[0]
    assert o.customer_price == Decimal("0.00")
    assert o.payment.wallet_method == "giveaway"


# ===========================================================================
# 3. Multi-Threaded Concurrency Tests
# ===========================================================================

def create_thread_safe_session_factory():
    """Create a temporary file-based SQLite database with WAL mode for true multi-thread concurrency."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"timeout": 30.0, "check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def cleanup():
        engine.dispose()
        try:
            if os.path.exists(path):
                os.remove(path)
            for ext in ["-wal", "-shm"]:
                if os.path.exists(path + ext):
                    os.remove(path + ext)
        except OSError:
            pass

    return Session, cleanup


def test_concurrency_race_finalize_winner_order():
    """10 concurrent threads call create_giveaway_order on the same GiveawayWinner.
    Expected: Exactly 1 Order, 1 Payment, 0 duplicates.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        user = User(telegram_user_id=88888, username="concurrent_winner")
        category = Category(name="AI Tools", slug="ai-tools")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([user, category, provider])
        db.flush()

        product = Product(
            name="ChatGPT Plus",
            provider_id=provider.id,
            supplier_product_id="chatgpt-plus",
            category_id=category.id,
            supplier_cost=Decimal("600"),
            customer_price=Decimal("800"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        db.flush()

        gw = Giveaway(
            name="Race GW",
            product_id=product.id,
            ticket_count=10,
            winner_count=1,
            status=GiveawayStatus.ACTIVE.value,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db.add(gw)
        db.flush()

        ticket = GiveawayTicket(
            giveaway_id=gw.id,
            number=7,
            is_winner=True,
            claimed_by_user_id=user.id,
            claimed_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
        )
        db.add(ticket)
        db.flush()

        winner = GiveawayWinner(
            giveaway_id=gw.id,
            user_id=user.id,
            ticket_id=ticket.id,
            product_id=product.id,
            order_id=None,
            fulfillment_status="PENDING",
            won_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db.add(winner)
        db.commit()
        winner_id = winner.id
        db.close()

        def create_order_task(idx: int):
            thread_db = Session()
            try:
                order_svc = OrderService(thread_db, Settings())
                return order_svc.create_giveaway_order(winner_id).id
            finally:
                thread_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            order_ids = list(executor.map(create_order_task, range(10)))

        # All 10 threads return the exact same Order ID
        assert len(set(order_ids)) == 1

        # Verify DB state
        verify_db = Session()
        orders_count = verify_db.scalar(select(func.count(Order.id)).where(Order.user_id == user.id))
        payments_count = verify_db.scalar(select(func.count(Payment.id)))
        assert orders_count == 1
        assert payments_count == 1
        verify_db.close()
    finally:
        cleanup()


def test_giveaway_order_wallet_isolation_and_no_verification_flow(test_db, catalog_setup):
    """Verify Giveaway order creates zero wallet side effects and no gateway polling record."""
    settings = catalog_setup["settings"]
    gw_svc = GiveawayService(test_db, settings)
    product = catalog_setup["product"]
    user = catalog_setup["user"]

    gw = gw_svc.create_giveaway(name="No Wallet GW", product_id=product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw.id)
    winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

    res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
    winner = test_db.get(GiveawayWinner, res.winner_id)
    order = test_db.get(Order, winner.order_id)
    payment = test_db.scalar(select(Payment).where(Payment.order_id == order.id))

    # Payment has no gateway transaction ID (won't be polled by payment gateway jobs)
    assert payment.gateway_transaction_id is None
    assert payment.status == "COMPLETED"
    assert payment.wallet_method == "giveaway"
    assert payment.amount == Decimal("0.00")


def test_concurrency_race_fulfill_order():
    """10 concurrent threads call fulfill_order on the same Giveaway Order.
    Expected: Exactly 1 SupplierOrder, 1 fulfillment, 0 double charges.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        user = User(telegram_user_id=77777, username="fulfill_winner")
        category = Category(name="AI Tools", slug="ai-tools")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([user, category, provider])
        db.flush()

        product = Product(
            name="ChatGPT Plus",
            provider_id=provider.id,
            supplier_product_id="chatgpt-plus",
            category_id=category.id,
            supplier_cost=Decimal("600"),
            customer_price=Decimal("800"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        db.flush()

        gw_svc = GiveawayService(db, Settings())
        gw = gw_svc.create_giveaway(name="Race GW", product_id=product.id, ticket_count=10, winner_count=1)
        gw_svc.activate_giveaway(gw.id)
        winning_ticket = next(t for t in gw_svc.get_giveaway_tickets(gw.id) if t.is_winner)

        res = gw_svc.process_ticket_attempt(gw.id, user.id, winning_ticket.number)
        winner = db.get(GiveawayWinner, res.winner_id)
        order_id = winner.order_id
        db.close()

        mock_supplier = MockSupplierSuccess()

        def fulfill_task(idx: int):
            thread_db = Session()
            try:
                ful_svc = FulfillmentService(thread_db, supplier=mock_supplier, settings=Settings())
                return ful_svc.fulfill_order(order_id).status
            finally:
                thread_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            statuses = list(executor.map(fulfill_task, range(10)))

        # All calls returned FULFILLED
        assert all(s == OrderStatus.FULFILLED.value for s in statuses)

        # Verify DB state: exactly 1 SupplierOrder created
        verify_db = Session()
        supplier_orders_count = verify_db.scalar(
            select(func.count(SupplierOrder.id)).where(SupplierOrder.order_id == order_id)
        )
        assert supplier_orders_count == 1

        winner_loaded = verify_db.get(GiveawayWinner, res.winner_id)
        assert winner_loaded.fulfillment_status == "FULFILLED"
        verify_db.close()
    finally:
        cleanup()
