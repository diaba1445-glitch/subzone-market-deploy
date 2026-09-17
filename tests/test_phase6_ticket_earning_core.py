"""tests/test_phase6_ticket_earning_core.py

Unit & Domain Logic Test Suite for Phase 6 (Ticket Earning & Store Events Integration):
  1. Fulfilled-order ticket earning (OrderStatus.FULFILLED milestone, floor formula, zero amounts, config toggles).
  2. Fulfillment-time referral ticket reward (REFERRAL_FULFILLED, idempotency, anti-fraud, giveaway preservation).
  3. Source-specific order refund clawback & Derived FIFO Provenance (full, partial, zero clawback, unrelated immunity, later earning isolation).
  4. Fail-closed replay classification (unknown mutation types, invalid deltas).
  5. Independent ticket reconciliation (Invariants 1-10, failure triggers).
  6. Customer ticket history & Admin economy observability APIs.
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AdminUser,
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
    ProvenanceReplayError,
    reconstruct_fifo_lots,
)
from app.services.referral_service import ReferralService
from app.services.ticket_reconciliation import TicketReconciliationService
from app.services.ticket_service import TicketService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------

@pytest.fixture()
def settings():
    return Settings(
        ticket_earning_enabled=True,
        ticket_earning_egp_per_ticket=Decimal("50.00"),
        referral_ticket_reward=2,
        secret_key="test-secret-key-phase6",
    )


@pytest.fixture()
def provider(db: Session) -> Provider:
    prov = db.scalar(select(Provider).where(Provider.slug == "test-provider"))
    if not prov:
        prov = Provider(id=10, slug="test-provider", name="Test Provider", is_active=True)
        db.add(prov)
        db.flush()
    return prov


@pytest.fixture()
def category(db: Session) -> Category:
    cat = db.scalar(select(Category).where(Category.slug == "test-cat"))
    if not cat:
        cat = Category(name="Test Category", slug="test-cat")
        db.add(cat)
        db.flush()
    return cat


@pytest.fixture()
def product(db: Session, provider: Provider, category: Category) -> Product:
    prod = Product(
        name="Test 100 EGP Product",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
        provider_id=provider.id,
        category_id=category.id,
        supplier_product_id="prod_100",
    )
    db.add(prod)
    db.flush()
    return prod


@pytest.fixture()
def customer(db: Session) -> User:
    user = User(
        telegram_user_id=11223344,
        first_name="CustomerOne",
        username="cust_one",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def referrer(db: Session) -> User:
    user = User(
        telegram_user_id=55667788,
        first_name="ReferrerUser",
        username="referrer_user",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _create_order(
    db: Session,
    customer: User,
    product: Product,
    amount: Decimal = Decimal("100.00"),
    status: str = OrderStatus.PAYMENT_CONFIRMED.value,
) -> Order:
    order = Order(
        user_id=customer.id,
        product_id=product.id,
        quantity=1,
        currency="EGP",
        customer_price=amount,
        customer_amount=amount,
        supplier_cost=Decimal("70.00"),
        status=status,
        internal_order_id=f"ord_{customer.id}_{db.scalar(select(Order.id).order_by(Order.id.desc())) or 1}_{int(amount)}",
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


# ---------------------------------------------------------------------------
# 1. Fulfilled-Order Ticket Earning Tests
# ---------------------------------------------------------------------------

def test_ticket_earning_at_fulfillment_milestone(db: Session, settings: Settings, customer: User, product: Product):
    """OrderStatus.FULFILLED milestone awards floor(customer_amount / egp_per_ticket)."""
    # Order for 150 EGP with 50 EGP/ticket -> 3 tickets
    order = _create_order(db, customer, product, amount=Decimal("150.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    assert balance.available_tickets == 3
    assert balance.total_earned_tickets == 3
    assert balance.total_spent_tickets == 0

    tickets = list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id)))
    assert len(tickets) == 1
    assert tickets[0].delta == 3
    assert tickets[0].source_type == "ORDER_PURCHASE"
    assert tickets[0].source_id == str(order.id)


def test_ticket_earning_floor_division_and_zero_amount(db: Session, settings: Settings, customer: User, product: Product):
    """Small amounts below threshold (< 50 EGP) award 0 tickets and write no row."""
    order = _create_order(db, customer, product, amount=Decimal("49.99"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    assert balance.available_tickets == 0
    assert balance.total_earned_tickets == 0

    # Ensure no CustomerTicket row written (protects chk_customer_ticket_nonzero_delta)
    tickets = list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id)))
    assert len(tickets) == 0


def test_ticket_earning_uses_customer_amount_post_discount(db: Session, settings: Settings, customer: User, product: Product):
    """Authoritative ticket earning uses customer_amount (paid post-discount), not pre-discount original_amount.

    Boundary check:
      original_amount = 200.00 EGP (would be 4 tickets @ 50 EGP/ticket)
      discount_amount = 50.00 EGP
      customer_amount = 150.00 EGP
      Earned tickets = floor(150.00 / 50.00) = 3 tickets (not 4).
    """
    order = Order(
        user_id=customer.id,
        product_id=product.id,
        quantity=1,
        currency="EGP",
        customer_price=Decimal("150.00"),
        customer_amount=Decimal("150.00"),
        original_amount=Decimal("200.00"),
        discount_amount=Decimal("50.00"),
        supplier_cost=Decimal("70.00"),
        status=OrderStatus.FULFILLMENT_PROCESSING.value,
        internal_order_id=f"ord_disc_{customer.id}_150",
    )
    db.add(order)
    db.commit()

    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    # Exactly 3 tickets awarded based on customer_amount=150.00, proving pre-discount amount is NOT used
    assert balance.available_tickets == 3
    assert balance.total_earned_tickets == 3

    ticket = db.scalar(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id))
    assert ticket is not None
    assert ticket.delta == 3
    assert ticket.source_type == "ORDER_PURCHASE"
    assert ticket.source_id == str(order.id)


def test_ticket_earning_disabled_setting(db: Session, customer: User, product: Product):
    """When ticket_earning_enabled is False, 0 tickets are awarded."""
    off_settings = Settings(ticket_earning_enabled=False)
    order = _create_order(db, customer, product, amount=Decimal("500.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    
    ful_svc = FulfillmentService(db, settings=off_settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    assert balance.available_tickets == 0
    assert balance.total_earned_tickets == 0


def test_no_ticket_earning_at_payment_milestone(db: Session, settings: Settings, customer: User, product: Product):
    """Order moving to PAYMENT_CONFIRMED awards 0 tickets."""
    order = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.PAYMENT_PENDING.value)
    
    ful_svc = FulfillmentService(db, settings=settings)
    ful_svc._transition(order, OrderStatus.PAYMENT_CONFIRMED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    assert balance.available_tickets == 0
    assert len(list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id)))) == 0


def test_duplicate_fulfillment_earning_idempotency(db: Session, settings: Settings, customer: User, product: Product):
    """Re-executing transition to FULFILLED does not double-credit tickets."""
    order = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    
    ful_svc = FulfillmentService(db, settings=settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    # Second transition call
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    balance = ticket_svc.get_or_create_balance(customer.id)
    assert balance.available_tickets == 2
    assert balance.total_earned_tickets == 2
    assert len(list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id)))) == 1


# ---------------------------------------------------------------------------
# 2. Fulfillment-Time Referral Ticket Reward Tests
# ---------------------------------------------------------------------------

def test_referral_ticket_settlement_on_fulfillment(
    db: Session, settings: Settings, customer: User, referrer: User, product: Product
):
    """Referral settlement awards REFERRAL_FULFILLED tickets to referrer on friend's order fulfillment."""
    ref = Referral(
        referrer_id=referrer.id,
        referee_id=customer.id,
        status="PENDING",
    )
    db.add(ref)
    db.commit()

    order = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    
    ful_svc = FulfillmentService(db, settings=settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    # Referrer got configured 2 tickets
    ticket_svc = TicketService(db)
    ref_balance = ticket_svc.get_or_create_balance(referrer.id)
    assert ref_balance.available_tickets == 2
    assert ref_balance.total_earned_tickets == 2

    ref_ticket = db.scalar(select(CustomerTicket).where(CustomerTicket.customer_id == referrer.id))
    assert ref_ticket is not None
    assert ref_ticket.source_type == "REFERRAL_FULFILLED"
    assert ref_ticket.source_id == f"ref_order_{order.id}"

    # Customer got order purchase tickets (2 tickets for 100 EGP)
    cust_balance = ticket_svc.get_or_create_balance(customer.id)
    assert cust_balance.available_tickets == 2


def test_referral_ticket_settlement_idempotency(
    db: Session, settings: Settings, customer: User, referrer: User, product: Product
):
    """Calling settle_referral_ticket_reward repeatedly does not award multiple times."""
    ref = Referral(
        referrer_id=referrer.id,
        referee_id=customer.id,
        status="PENDING",
    )
    db.add(ref)
    db.commit()

    order = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLED.value)

    ref_svc = ReferralService(db, settings)
    ref_svc.settle_referral_ticket_reward(order)
    db.commit()

    # Re-call
    ref_svc.settle_referral_ticket_reward(order)
    db.commit()

    ticket_svc = TicketService(db)
    ref_balance = ticket_svc.get_or_create_balance(referrer.id)
    assert ref_balance.available_tickets == 2
    assert len(list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == referrer.id)))) == 1


# ---------------------------------------------------------------------------
# 3. Source-Specific Order Refund Clawback & Provenance Tests
# ---------------------------------------------------------------------------

def test_refund_full_clawback(db: Session, settings: Settings, customer: User, product: Product):
    """Order earned 4 tickets, no burns -> full clawback 4, unrecovered 0, balance 0."""
    order = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    refund_svc = OrderTicketRefundService(db, settings)
    settlement = refund_svc.process_order_refund_clawback(order.id)
    db.commit()

    assert settlement.status == "SETTLED"
    assert settlement.original_earned_tickets == 4
    assert settlement.clawback_tickets == 4
    assert settlement.unrecovered_tickets == 0

    ticket_svc = TicketService(db)
    bal = ticket_svc.get_or_create_balance(customer.id)
    assert bal.available_tickets == 0
    assert bal.total_earned_tickets == 4
    assert bal.total_spent_tickets == 4

    # Explicitly verify refund mutation source identity
    refund_ticket = db.scalar(
        select(CustomerTicket)
        .where(
            CustomerTicket.customer_id == customer.id,
            CustomerTicket.source_type == "ORDER_REFUND_CLAWBACK",
        )
    )
    assert refund_ticket is not None
    assert refund_ticket.source_type == "ORDER_REFUND_CLAWBACK"
    assert refund_ticket.source_id == str(order.id)
    assert refund_ticket.delta == -4


def test_refund_partial_clawback(db: Session, settings: Settings, customer: User, product: Product):
    """Order earned 4 tickets, burned 3 -> clawback 1, unrecovered 3, balance 0."""
    order = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    ticket_svc.spend_tickets(customer.id, 3, "LUCK_EVENT_BURN", "attempt_1")
    db.commit()

    refund_svc = OrderTicketRefundService(db, settings)
    settlement = refund_svc.process_order_refund_clawback(order.id)
    db.commit()

    assert settlement.status == "SETTLED"
    assert settlement.original_earned_tickets == 4
    assert settlement.clawback_tickets == 1
    assert settlement.unrecovered_tickets == 3

    bal = ticket_svc.get_or_create_balance(customer.id)
    assert bal.available_tickets == 0
    assert bal.total_earned_tickets == 4
    assert bal.total_spent_tickets == 4  # 3 burned + 1 clawed back

    # Explicitly verify refund mutation source identity
    refund_ticket = db.scalar(
        select(CustomerTicket)
        .where(
            CustomerTicket.customer_id == customer.id,
            CustomerTicket.source_type == "ORDER_REFUND_CLAWBACK",
        )
    )
    assert refund_ticket is not None
    assert refund_ticket.source_type == "ORDER_REFUND_CLAWBACK"
    assert refund_ticket.source_id == str(order.id)
    assert refund_ticket.delta == -1


def test_refund_zero_clawback_idempotency(db: Session, settings: Settings, customer: User, product: Product):
    """Order earned 2 tickets, burned 2 -> clawback 0, unrecovered 2. No zero-delta ticket written."""
    order = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order, OrderStatus.FULFILLED)
    db.commit()

    ticket_svc = TicketService(db)
    ticket_svc.spend_tickets(customer.id, 2, "LUCK_EVENT_BURN", "attempt_1")
    db.commit()

    refund_svc = OrderTicketRefundService(db, settings)
    settlement = refund_svc.process_order_refund_clawback(order.id)
    db.commit()

    assert settlement.status == "SETTLED"
    assert settlement.original_earned_tickets == 2
    assert settlement.clawback_tickets == 0
    assert settlement.unrecovered_tickets == 2

    # Exactly 2 CustomerTicket rows: earn (+2) and burn (-2). NO zero-delta row!
    rows = list(db.scalars(select(CustomerTicket).where(CustomerTicket.customer_id == customer.id)))
    assert len(rows) == 2

    # Replay is an idempotent no-op returning same settlement
    settlement_retry = refund_svc.process_order_refund_clawback(order.id)
    assert settlement_retry.clawback_tickets == 0
    assert settlement_retry.unrecovered_tickets == 2


def test_unrelated_ticket_immunity(db: Session, settings: Settings, customer: User, product: Product):
    """Order A (+10), Referral B (+5). Customer burns 8 (FIFO consumes from A).
    Refund Order A claws back 2 from A. Referral B retains all 5 tickets! Final balance = 5.
    """
    ticket_svc = TicketService(db)
    # Order A earns 10
    order_a = _create_order(db, customer, product, amount=Decimal("500.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc = FulfillmentService(db, settings)
    ful_svc._transition(order_a, OrderStatus.FULFILLED)
    db.commit()

    # Referral B earns 5
    ticket_svc.earn_tickets(customer.id, 5, "REFERRAL_FULFILLED", "ref_order_999")
    db.commit()

    # Burn 8 tickets (FIFO consumes from Order A)
    ticket_svc.spend_tickets(customer.id, 8, "LUCK_EVENT_BURN", "attempt_burn_1")
    db.commit()

    # Available before refund: 15 - 8 = 7
    bal = ticket_svc.get_or_create_balance(customer.id)
    assert bal.available_tickets == 7

    # Refund Order A
    refund_svc = OrderTicketRefundService(db, settings)
    settlement = refund_svc.process_order_refund_clawback(order_a.id)
    db.commit()

    assert settlement.original_earned_tickets == 10
    assert settlement.clawback_tickets == 2  # exactly the 2 unconsumed tickets from Order A
    assert settlement.unrecovered_tickets == 8

    bal = ticket_svc.get_or_create_balance(customer.id)
    # 7 - 2 = 5 tickets remaining, belonging entirely to Referral B!
    assert bal.available_tickets == 5
    assert bal.total_earned_tickets == 15
    assert bal.total_spent_tickets == 10  # 8 burned + 2 clawed back


def test_later_earning_isolation(db: Session, settings: Settings, customer: User, product: Product):
    """Order A earned 2, burned 2 -> refunded (clawback 0).
    Later, Order B earns 4 tickets.
    Order B must remain completely immune to Order A's settlement.
    """
    ticket_svc = TicketService(db)
    ful_svc = FulfillmentService(db, settings)

    # Order A
    order_a = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc._transition(order_a, OrderStatus.FULFILLED)
    ticket_svc.spend_tickets(customer.id, 2, "LUCK_EVENT_BURN", "attempt_a")
    db.commit()

    # Refund Order A
    refund_svc = OrderTicketRefundService(db, settings)
    settlement_a = refund_svc.process_order_refund_clawback(order_a.id)
    db.commit()
    assert settlement_a.clawback_tickets == 0
    assert settlement_a.unrecovered_tickets == 2

    # Later Order B fulfills
    order_b = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc._transition(order_b, OrderStatus.FULFILLED)
    db.commit()

    bal = ticket_svc.get_or_create_balance(customer.id)
    assert bal.available_tickets == 4  # Order B's 4 tickets are fully intact

    # Re-running Order A refund does NOT touch Order B
    settlement_retry = refund_svc.process_order_refund_clawback(order_a.id)
    assert settlement_retry.clawback_tickets == 0

    bal = ticket_svc.get_or_create_balance(customer.id)
    assert bal.available_tickets == 4


# ---------------------------------------------------------------------------
# 4. Fail-Closed Replay Classification Tests
# ---------------------------------------------------------------------------

def test_fail_closed_on_unknown_source_type():
    """An unrecognized mutation source_type raises ProvenanceReplayError."""
    fake_ticket = CustomerTicket(
        customer_id=1,
        ticket_sequence=1,
        delta=10,
        balance_after=10,
        source_type="MAGIC_UNKNOWN_BONUS",
        source_id="magic_1",
    )
    with pytest.raises(ProvenanceReplayError, match="FAIL-CLOSED: Unrecognized positive earning source_type"):
        reconstruct_fifo_lots([fake_ticket])


def test_fail_closed_on_invalid_delta_direction():
    """Class 1 mutation with delta <= 0 or Class 2/3 with delta >= 0 raises ProvenanceReplayError."""
    bad_credit = CustomerTicket(
        customer_id=1,
        ticket_sequence=1,
        delta=-5,
        balance_after=0,
        source_type="ORDER_PURCHASE",
        source_id="ord_1",
    )
    with pytest.raises(ProvenanceReplayError, match="FAIL-CLOSED: Unrecognized negative ticket mutation"):
        reconstruct_fifo_lots([bad_credit])

    bad_burn = CustomerTicket(
        customer_id=1,
        ticket_sequence=1,
        delta=5,
        balance_after=5,
        source_type="LUCK_EVENT_BURN",
        source_id="att_1",
    )
    with pytest.raises(ProvenanceReplayError, match="FAIL-CLOSED: Unrecognized positive earning source_type"):
        reconstruct_fifo_lots([bad_burn])


# ---------------------------------------------------------------------------
# 5. Independent Ticket Reconciliation Tests (Invariants 1-10)
# ---------------------------------------------------------------------------

def test_ticket_reconciliation_all_invariants_pass(db: Session, settings: Settings, customer: User, product: Product):
    """A full lifecycle customer satisfies all 10 reconciliation invariants."""
    ticket_svc = TicketService(db)
    ful_svc = FulfillmentService(db, settings)

    # Order 1 -> +4
    ord1 = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc._transition(ord1, OrderStatus.FULFILLED)

    # Referral -> +2
    ticket_svc.earn_tickets(customer.id, 2, "REFERRAL_FULFILLED", "ref_test_1")

    # Burn -> -3
    ticket_svc.spend_tickets(customer.id, 3, "LUCK_EVENT_BURN", "att_recon_1")

    # Refund Ord 1 -> claws back 1 (original 4, unrecovered 3, remaining from ord 1 was 1)
    refund_svc = OrderTicketRefundService(db, settings)
    refund_svc.process_order_refund_clawback(ord1.id)
    db.commit()

    recon_svc = TicketReconciliationService(db)
    res = recon_svc.reconcile_customer(customer.id)
    assert res.is_valid is True
    assert len(res.errors) == 0


def test_ticket_reconciliation_detects_lot_tampering(db: Session, settings: Settings, customer: User, product: Product):
    """Tampering with balance table to violate Invariant 8 triggers reconciliation failure."""
    ticket_svc = TicketService(db)
    ful_svc = FulfillmentService(db, settings)

    ord1 = _create_order(db, customer, product, amount=Decimal("100.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
    ful_svc._transition(ord1, OrderStatus.FULFILLED)
    db.commit()

    # Manually tamper with balance available_tickets and total_earned_tickets without ledger row
    # (Satisfies DB CheckConstraint available = earned - spent, but violates Invariant 8 lot conservation)
    bal = db.get(CustomerTicketBalance, customer.id)
    bal.available_tickets += 10
    bal.total_earned_tickets += 10
    db.flush()

    recon_svc = TicketReconciliationService(db)
    res = recon_svc.reconcile_customer(customer.id)
    assert res.is_valid is False
    assert any("Invariant 8" in err for err in res.errors)


# ---------------------------------------------------------------------------
# 6. Customer & Admin Ticket APIs
# ---------------------------------------------------------------------------

def test_customer_ticket_history_api(db: Session, settings: Settings, customer: User, product: Product):
    """Customer ticket history endpoint returns paginated ticket items in descending order."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.config import get_settings
    from app.services.customer_auth import create_customer_session_token, get_token_secret

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        ticket_svc = TicketService(db)
        ticket_svc.earn_tickets(customer.id, 5, "ORDER_PURCHASE", "ord_api_1")
        ticket_svc.spend_tickets(customer.id, 2, "LUCK_EVENT_BURN", "att_api_1")
        db.commit()

        secret = get_token_secret(settings)
        token = create_customer_session_token(customer.telegram_user_id, customer.id, secret)
        client = TestClient(app)

        # Test GET /api/v1/market/tickets/history
        resp = client.get("/api/v1/market/tickets/history", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2
        assert data["items"][0]["sequence"] == 2
        assert data["items"][0]["delta"] == -2
        assert data["items"][0]["source_type"] == "LUCK_EVENT_BURN"
        assert data["items"][1]["sequence"] == 1
        assert data["items"][1]["delta"] == 5

        # Test GET /api/v1/market/me/tickets/history
        resp2 = client.get("/api/v1/market/me/tickets/history", headers={"Authorization": f"Bearer {token}"})
        assert resp2.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_admin_customer_tickets_observability_api(db: Session, settings: Settings, customer: User, product: Product):
    """Admin customer tickets endpoint returns economy breakdown and recent ledger."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.config import get_settings
    from app.services.admin_auth import hash_password

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        ticket_svc = TicketService(db)
        ful_svc = FulfillmentService(db, settings)

        ord1 = _create_order(db, customer, product, amount=Decimal("200.00"), status=OrderStatus.FULFILLMENT_PROCESSING.value)
        ful_svc._transition(ord1, OrderStatus.FULFILLED)
        ticket_svc.spend_tickets(customer.id, 1, "LUCK_EVENT_BURN", "att_adm_1")

        refund_svc = OrderTicketRefundService(db, settings)
        refund_svc.process_order_refund_clawback(ord1.id)
        db.commit()

        # Admin user
        admin = AdminUser(username="admin_obs", password_hash=hash_password("Pass123!"), role="superadmin", is_active=True)
        db.add(admin)
        db.commit()

        client = TestClient(app)
        client.get("/api/v1/admin/auth/csrf")
        login_resp = client.post(
            "/api/v1/admin/auth/login",
            json={"username": "admin_obs", "password": "Pass123!"},
        )
        assert login_resp.status_code == 200
        csrf = client.cookies.get("subzone_csrf_token", "")

        resp = client.get(
            f"/api/v1/admin/customers/{customer.id}/tickets",
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 200
        data = resp.json()
        summary = data["summary"]
        assert summary["total_earned_tickets"] == 4
        assert summary["gameplay_consumed"] == 1
        assert summary["revoked_tickets"] == 3
        assert summary["total_spent_tickets"] == 4
        assert summary["available_tickets"] == 0
        assert len(data["recent_tickets"]) == 3
    finally:
        app.dependency_overrides.clear()
