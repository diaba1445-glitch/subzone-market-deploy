"""tests/test_phase7a_refund_integration.py

Comprehensive test suite for Phase 7A Full Wallet Refund & Atomic Ticket Clawback:
  - Exact order.customer_amount refund for orders paid via 'subzone_wallet'
  - Idempotency guard: duplicate refund attempts never double credit
  - Atomic coordination: Rank 8 Ticket Clawback + Rank 9 Wallet Credit in single DB transaction
  - Non-wallet payment methods (vf_cash, etc.) safely skipped by wallet refund processor
  - State machine transition safety: FULFILLED -> REFUND_PENDING -> REFUNDED
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Category,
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
from app.services.order_ticket_refund_service import OrderTicketRefundService
from app.services.orders import OrderService
from app.services.ticket_service import TicketService
from app.services.wallet_service import WalletService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def customer(db: Session) -> User:
    user = User(
        telegram_user_id=777201,
        username="refund_customer",
        first_name="Refund",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def provider(db: Session) -> Provider:
    prov = db.scalar(select(Provider).where(Provider.slug == "refund-provider"))
    if not prov:
        prov = Provider(id=720, slug="refund-provider", name="Refund Provider", is_active=True)
        db.add(prov)
        db.flush()
    return prov


@pytest.fixture()
def category(db: Session) -> Category:
    cat = db.scalar(select(Category).where(Category.slug == "refund-cat"))
    if not cat:
        cat = Category(id=720, slug="refund-cat", name="Refund Category", is_active=True)
        db.add(cat)
        db.flush()
    return cat


@pytest.fixture()
def product(db: Session, provider: Provider, category: Category) -> Product:
    prod = Product(
        name="Refundable Subscription 30D",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id="ref-30d",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("100.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        store_visible=True,
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return prod


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        secret_key="test-secret-phase7a",
        payment_gateway_fee_percent=Decimal("2.5"),
        gateway_minimum_price_egp=Decimal("5.0"),
        min_profit=Decimal("10.0"),
        support_group_chat_id="-100123456789",
        ticket_earning_enabled=True,
        ticket_earning_egp_per_ticket=Decimal("50.00"),
    )


@pytest.fixture()
def order_service(db: Session, settings: Settings) -> OrderService:
    return OrderService(db, settings)


@pytest.fixture()
def wallet_service(db: Session) -> WalletService:
    return WalletService(db)


@pytest.fixture()
def fulfillment_service(db: Session, settings: Settings) -> FulfillmentService:
    return FulfillmentService(db, settings)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_full_wallet_refund_on_cancellation(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
    fulfillment_service: FulfillmentService,
):
    """Test that cancelling an order paid via subzone_wallet automatically refunds customer wallet."""
    # 1. Credit wallet with 200.00 EGP
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("200.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_ref_01",
    )
    db.refresh(wallet)
    assert wallet.balance == Decimal("200.00")

    # 2. Checkout order via subzone_wallet (100.00 EGP)
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)

    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")
    assert order.status == OrderStatus.FULFILLMENT_PENDING

    # 3. Fail/Cancel the order through fulfillment service
    # FULFILLMENT_PENDING -> FAILED -> CANCELLED
    fulfillment_service._transition(order, OrderStatus.FAILED, "system", "Supplier out of stock")
    fulfillment_service._transition(order, OrderStatus.CANCELLED, "admin_user", "Order cancelled by admin")
    db.commit()

    # 4. Verify wallet was credited back 100.00 EGP
    db.refresh(wallet)
    assert wallet.balance == Decimal("200.00")

    # 5. Verify ORDER_REFUND ledger transaction
    ref_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.type == "ORDER_REFUND",
            WalletTransaction.reference_type == "order",
            WalletTransaction.reference_id == str(order.id),
        )
    )
    assert ref_tx is not None
    assert ref_tx.available_delta == Decimal("100.00")
    assert ref_tx.balance_after == Decimal("200.00")


def test_wallet_refund_idempotency(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
    fulfillment_service: FulfillmentService,
):
    """Test that duplicate refund attempts are idempotent and do not duplicate wallet credits."""
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("150.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_ref_02",
    )
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)

    db.refresh(wallet)
    assert wallet.balance == Decimal("50.00")

    # Cancel order -> triggers refund
    fulfillment_service._transition(order, OrderStatus.FAILED, "system", "Error")
    fulfillment_service._transition(order, OrderStatus.CANCELLED, "admin_user", "Cancelled")
    db.commit()

    db.refresh(wallet)
    assert wallet.balance == Decimal("150.00")

    # Attempt to invoke wallet refund a second time directly on the same order
    fulfillment_service._process_wallet_refund_if_eligible(order, target=OrderStatus.CANCELLED)
    db.commit()

    # Balance must remain exactly 150.00 EGP (no double credit)
    db.refresh(wallet)
    assert wallet.balance == Decimal("150.00")

    refund_txs = db.scalars(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.type == "ORDER_REFUND",
            WalletTransaction.reference_id == str(order.id),
        )
    ).all()
    assert len(refund_txs) == 1


def test_atomic_ticket_clawback_and_wallet_refund(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
    fulfillment_service: FulfillmentService,
    settings: Settings,
):
    """Test that order refund atomically claws back earned tickets and credits wallet."""
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_ref_03",
    )

    # 1. Purchase order via wallet (100.00 EGP)
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)

    # 2. Transition through to FULFILLED
    # FULFILLMENT_PENDING -> FULFILLMENT_PROCESSING -> FULFILLED
    fulfillment_service._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "supplier", "Processing")
    fulfillment_service._transition(order, OrderStatus.FULFILLED, "supplier", "Delivered")
    db.commit()

    # Verify customer earned tickets for the 100.00 EGP fulfilled purchase (2 tickets at 50 EGP each)
    ticket_service = TicketService(db)
    ticket_balance = ticket_service.get_balance(customer.id)
    assert ticket_balance.available_tickets == 2
    assert ticket_balance.total_earned_tickets == 2

    # 3. Customer requests refund: FULFILLED -> REFUND_PENDING -> REFUNDED
    fulfillment_service._transition(order, OrderStatus.REFUND_PENDING, "customer_support", "Defective key")
    fulfillment_service._transition(order, OrderStatus.REFUNDED, "admin_user", "Refund approved")
    db.commit()

    # 4. Verify tickets clawed back atomically
    db.refresh(ticket_balance)
    assert ticket_balance.available_tickets == 0

    settlement = db.get(OrderTicketRefundSettlement, order.id)
    assert settlement is not None
    assert settlement.status == "SETTLED"
    assert settlement.clawback_tickets == 2
    assert settlement.original_earned_tickets == 2

    clawback_ticket = db.scalar(
        select(CustomerTicket).where(
            CustomerTicket.customer_id == customer.id,
            CustomerTicket.source_type == "ORDER_REFUND_CLAWBACK",
            CustomerTicket.source_id == str(order.id),
        )
    )
    assert clawback_ticket is not None
    assert clawback_ticket.delta == -2

    # 5. Verify wallet refunded atomically
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")


def test_non_wallet_payment_skipped_by_wallet_refund(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    fulfillment_service: FulfillmentService,
    wallet_service: WalletService,
):
    """Test that orders paid via non-wallet methods (e.g. vf_cash) do not create wallet refund entries."""
    wallet = wallet_service.get_or_create_wallet(customer.id)
    initial_balance = wallet.balance

    # Create order directly with vf_cash
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "vf_cash")

    # Manually create order with vf_cash payment
    order = order_service.create_order_from_checkout(
        session_id=session.id,
        wallet_number="01012345678",
    )
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id))
    if payment:
        payment.status = "COMPLETED"
    db.commit()

    # Transition order directly to CANCELLED (PENDING_PAYMENT -> CANCELLED)
    fulfillment_service._transition(order, OrderStatus.CANCELLED, "admin", "Cancelled")
    db.commit()

    # Wallet balance should remain untouched
    db.refresh(wallet)
    assert wallet.balance == initial_balance

    # Zero ORDER_REFUND transactions
    tx_count = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.type == "ORDER_REFUND",
        )
    )
    assert tx_count is None
