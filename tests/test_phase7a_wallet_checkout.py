"""tests/test_phase7a_wallet_checkout.py

Comprehensive test suite for Phase 7A Full Wallet Checkout:
  - Atomic single DB transaction
  - Lock hierarchy: Rank 1 CheckoutSession -> Rank 2 PromoCode -> Rank 5 Order -> Rank 9 UserWallet
  - Zero external calls under wallet lock
  - Direct state transition to FULFILLMENT_PENDING
  - Immediate Payment creation with status COMPLETED and method 'subzone_wallet'
  - Solvency check & atomic rollback on insufficient funds
  - Replay prevention on completed checkout sessions
  - Integration with promo codes and customer market API
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import (
    Category,
    CheckoutSession,
    NotificationDelivery,
    Order,
    Payment,
    Product,
    PromoCode,
    Provider,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.customer_auth import create_customer_session_token
from app.services.orders import OrderService, CheckoutError
from app.services.wallet_service import WalletService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def customer(db: Session) -> User:
    user = User(
        telegram_user_id=777101,
        username="checkout_customer",
        first_name="Wallet",
        last_name="Shopper",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def provider(db: Session) -> Provider:
    prov = db.scalar(select(Provider).where(Provider.slug == "p7a-provider"))
    if not prov:
        prov = Provider(id=710, slug="p7a-provider", name="Phase 7A Provider", is_active=True)
        db.add(prov)
        db.flush()
    return prov


@pytest.fixture()
def category(db: Session) -> Category:
    cat = db.scalar(select(Category).where(Category.slug == "p7a-cat"))
    if not cat:
        cat = Category(id=710, slug="p7a-cat", name="Phase 7A Category", is_active=True)
        db.add(cat)
        db.flush()
    return cat


@pytest.fixture()
def product(db: Session, provider: Provider, category: Category) -> Product:
    prod = Product(
        name="Wallet Subscription 30D",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id="sub-30d",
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
        preflight_supplier_balance_check=False,
    )


@pytest.fixture()
def order_service(db: Session, settings: Settings) -> OrderService:
    return OrderService(db, settings)


@pytest.fixture()
def wallet_service(db: Session) -> WalletService:
    return WalletService(db)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_wallet_checkout_success(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
):
    """Test standard successful checkout using Subzone Wallet."""
    # 1. Credit customer wallet with 250.00 EGP
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("250.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_01",
    )
    db.refresh(wallet)
    assert wallet.balance == Decimal("250.00")

    # 2. Start checkout session
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    assert session.state == "ACTIVE"

    # 3. Set payment details as subzone_wallet
    session = order_service.set_checkout_payment_details(
        session_id=session.id,
        method="subzone_wallet",
    )
    assert session.wallet_method == "subzone_wallet"

    # 4. Execute wallet checkout
    order, payment = order_service.checkout_with_wallet(session.id)

    # 5. Verify order properties
    assert order.id is not None
    assert order.status == OrderStatus.FULFILLMENT_PENDING
    assert order.customer_amount == Decimal("100.00")
    assert order.user_id == customer.id

    # 6. Verify payment record
    assert payment is not None
    assert payment.status == "COMPLETED"
    assert payment.wallet_method == "subzone_wallet"
    assert payment.wallet_number_last4 == "WLLT"
    assert payment.amount == Decimal("100.00")

    # 7. Verify wallet debited atomically
    db.refresh(wallet)
    assert wallet.balance == Decimal("150.00")
    assert wallet.total_spent == Decimal("100.00")

    # 8. Verify ledger transaction
    tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.type == "STORE_PURCHASE",
            WalletTransaction.reference_type == "order",
            WalletTransaction.reference_id == str(order.id),
        )
    )
    assert tx is not None
    assert tx.available_delta == Decimal("-100.00")
    assert tx.balance_after == Decimal("150.00")

    # 9. Verify notification delivery item enqueued
    delivery = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.order_id == order.id,
        )
    )
    assert delivery is not None


def test_wallet_checkout_insufficient_funds_rollback(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
):
    """Test that checkout fails closed and rolls back atomically when wallet balance is insufficient."""
    # 1. Credit wallet with only 40.00 EGP (product requires 100.00 EGP)
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("40.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_02",
    )

    # 2. Start checkout session
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    session = order_service.set_checkout_payment_details(
        session_id=session.id,
        method="subzone_wallet",
    )

    # 3. Attempt wallet checkout -> must raise InsufficientFundsError or CheckoutError
    from app.services.wallet_service import InsufficientFundsError
    with pytest.raises((CheckoutError, InsufficientFundsError)) as exc_info:
        order_service.checkout_with_wallet(session.id)
    assert "Insufficient wallet balance" in str(exc_info.value)

    # 4. Verify atomic rollback: no order created, wallet balance unchanged
    orders = db.scalars(select(Order).where(Order.user_id == customer.id)).all()
    assert len(orders) == 0

    db.refresh(wallet)
    assert wallet.balance == Decimal("40.00")
    assert wallet.total_spent == Decimal("0.00")


def test_wallet_checkout_duplicate_replay_blocked(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
):
    """Test that a completed checkout session idempotently returns the order and does not debit again."""
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("500.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_03",
    )
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(
        session_id=session.id,
        method="subzone_wallet",
    )

    # 1. First checkout succeeds
    order1, payment1 = order_service.checkout_with_wallet(session.id)
    assert order1 is not None

    db.refresh(wallet)
    assert wallet.balance == Decimal("400.00")

    # 2. Repeated checkout call on the same session returns existing order without re-debiting
    order2, payment2 = order_service.checkout_with_wallet(session.id)
    assert order2.id == order1.id

    # 3. Verify wallet was NOT debited a second time
    db.refresh(wallet)
    assert wallet.balance == Decimal("400.00")


def test_wallet_checkout_with_promo_code(
    db: Session,
    customer: User,
    product: Product,
    order_service: OrderService,
    wallet_service: WalletService,
):
    """Test wallet checkout with promo code correctly debits only the discounted final amount."""
    # 1. Credit wallet with 100.00 EGP
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_04",
    )

    # 2. Create promo code: 30.00 EGP discount on 100.00 EGP product -> final 70.00 EGP
    promo = PromoCode(
        code="SAVE30",
        discount_type="FIXED_AMOUNT",
        discount_value=Decimal("30.00"),
        is_active=True,
        max_uses=10,
        used_count=0,
    )
    db.add(promo)
    db.commit()

    # 3. Start checkout session and attach promocode_id
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    session.promocode_id = promo.id
    db.commit()

    session = order_service.set_checkout_payment_details(
        session_id=session.id,
        method="subzone_wallet",
    )

    # 4. Execute wallet checkout
    order, payment = order_service.checkout_with_wallet(session.id)
    assert order.customer_amount == Decimal("70.00")
    assert order.discount_amount == Decimal("30.00")

    # 5. Verify wallet balance: 100.00 - 70.00 = 30.00 EGP remaining
    db.refresh(wallet)
    assert wallet.balance == Decimal("30.00")

    # 6. Verify promo code used_count incremented
    db.refresh(promo)
    assert promo.used_count == 1


def test_customer_api_wallet_checkout_endpoint(
    db: Session,
    customer: User,
    product: Product,
    wallet_service: WalletService,
    settings: Settings,
):
    """Test the full customer market checkout API endpoint with subzone_wallet."""
    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("200.00"),
        type="ADMIN_CREDIT",
        reference_type="admin_test",
        reference_id="credit_05",
    )

    from app.config import get_settings
    from app.services.customer_auth import get_token_secret

    secret = get_token_secret(settings)
    token = create_customer_session_token(
        telegram_user_id=customer.telegram_user_id,
        user_id=customer.id,
        secret_key=secret,
    )

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/market/checkout",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "product_id": product.id,
                "quantity": 1,
                "wallet_method": "subzone_wallet",
                "wallet_number": "WLLT",
                "collected_inputs": {},
            },
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert "order_id" in data
        assert data["status"] == OrderStatus.FULFILLMENT_PENDING.value

        # Verify wallet balance decreased
        db.refresh(wallet)
        assert wallet.balance == Decimal("100.00")
    finally:
        app.dependency_overrides.pop(get_db, None)
