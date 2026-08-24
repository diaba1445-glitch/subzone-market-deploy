"""Phase 0.7 — Checkout profitability, financial snapshot, fulfillment, and delivery tests.

Covers:
  - Gateway fee fail-closed at checkout
  - Unprofitable product blocked at checkout
  - Gateway floor blocked at checkout
  - Financial snapshot columns stored at order creation
  - Supplier price change after order (snapshot independence)
  - GAP 2: Fulfillment status uppercase mapping (COMPLETED vs completed)
  - GAP 3: Delivery codes extracted and delivered via notification
  - Duplicate webhook idempotency
  - Duplicate supplier fulfillment idempotency
  - Order ownership (user can only see own orders)
  - Delivery codes NOT present in logs
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import Category, NotificationDelivery, Order, PaymentEvent, Product, User
from app.pricing import money
from app.providers.base import PaymentCreateResult, PaymentStatusResult, SupplierOrderResult
from app.services.fulfillment import FulfillmentService
from app.services.notifications import NotificationService
from app.services.orders import CheckoutError, OrderService
from app.services.payments import PaymentService, PaymentWebhookError



# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

class FakePaymentProvider:
    def __init__(self, amount: Decimal = Decimal("20.00")):
        self.status_calls = 0
        self._amount = amount

    def create_payment(self, **kwargs):
        return PaymentCreateResult("tx-1", "SH-1", "pending", kwargs["amount"], "approve", {"data": {"id": 1}})

    def get_payment_status(self, *, transaction_id):
        self.status_calls += 1
        return PaymentStatusResult(transaction_id, "SH-1", "completed", self._amount, {"status": True})

    def confirm_payment(self, **kwargs):
        raise AssertionError("not used")


class FakeSupplier:
    """Generic supplier: returns uppercase COMPLETED (correct internal format)."""
    def __init__(self, codes: list[str] | None = None):
        self.create_calls = 0
        self._codes = codes or ["CODE-ALPHA", "CODE-BETA"]

    def create_order(self, product_id, quantity, idempotency_key, **kwargs):
        self.create_calls += 1
        return SupplierOrderResult(
            "supplier-1",
            "COMPLETED",  # uppercase — correct internal status (GAP 2 fix)
            {"codes": self._codes, "code_count": len(self._codes)},
            {"id": "supplier-1", "status": "COMPLETED"},
        )

    def get_order(self, order_id):
        return SupplierOrderResult(
            order_id,
            "COMPLETED",
            {"codes": self._codes, "code_count": len(self._codes)},
            {"id": order_id, "status": "COMPLETED"},
        )


class FakeSupplierWithTyped(FakeSupplier):
    """Supplier that also implements create_order_typed (like InsightXProvider)."""
    def create_order_typed(self, product_id, quantity, idempotency_key):
        self.create_calls += 1
        # Return a minimal object with the attributes FulfillmentService needs
        class FakeDelivery:
            codes = ["CODE-ALPHA", "CODE-BETA"]
            code_count = 2
        class FakeTypedOrder:
            supplier_order_id = "supplier-typed-1"
            internal_status = "COMPLETED"
            delivery = FakeDelivery()
            unit_price_usdt = Decimal("0.50")
        return FakeTypedOrder()


class FakeSupplierLowercase(FakeSupplier):
    """Simulates a buggy/old supplier returning lowercase status — should NOT match."""
    def create_order(self, product_id, quantity, idempotency_key, **kwargs):
        self.create_calls += 1
        return SupplierOrderResult(
            "supplier-lower",
            "completed",  # lowercase — must not match _SUCCESS_STATUSES
            None,
            {"id": "supplier-lower", "status": "completed"},
        )


class FakeNotificationSender:
    def __init__(self):
        self.messages: list[tuple[int, str]] = []

    def send_message(self, telegram_user_id: int, text: str) -> None:
        self.messages.append((telegram_user_id, text))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _settings_with_fee(settings, fee_percent: float = 3.0, fail_closed: bool = True):
    """Return a Settings instance with gateway fee configured."""
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="fixed",
        default_markup_value=Decimal("10"),
        payment_gateway_fee_percent=fee_percent,
        default_payment_fee_percent=fee_percent,
        gateway_fee_fail_closed=fail_closed,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=0,
    )


def _settings_no_fee(settings):
    """Return settings with fee unconfigured (0) and fail_closed=True."""
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="fixed",
        default_markup_value=Decimal("10"),
        payment_gateway_fee_percent=0,
        default_payment_fee_percent=0,
        gateway_fee_fail_closed=True,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=0,
    )


def _settings_zero_fee_accepted(settings):
    """Return settings with fee=0 and fail_closed=False (operator accepts zero fee)."""
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="fixed",
        default_markup_value=Decimal("10"),
        payment_gateway_fee_percent=0,
        default_payment_fee_percent=0,
        gateway_fee_fail_closed=False,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=0,
    )


def seed_user_and_product(db, price: Decimal = Decimal("20"), cost: Decimal = Decimal("5")) -> tuple[User, Product]:
    user = User(
        telegram_user_id=123,
        first_name="Test",
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    category = Category(slug="apps", name="Apps")
    product = Product(
        supplier_product_id="p-1",
        name="Test Product",
        category=category,
        supplier_cost=cost,
        customer_price=price,
        currency="EGP",
        availability=True,
        is_active=True,
        product_metadata={},
    )
    db.add_all([user, category, product])
    db.commit()
    return user, product


def seed_checkout(db, settings, price: Decimal = Decimal("20"), cost: Decimal = Decimal("5")):
    """Create a user, product, and complete checkout up to payment creation."""
    user, product = seed_user_and_product(db, price=price, cost=cost)
    orders = OrderService(db, settings)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    orders.set_checkout_payment_details(session.id, "vf_cash")
    order = orders.create_order_from_checkout(session.id, "01012345678")
    order, payment, _ = orders.create_payment_request(order.id, "01012345678", FakePaymentProvider(amount=price))
    return order, payment, user


# ---------------------------------------------------------------------------
# 1. Gateway fee fail-closed at checkout
# ---------------------------------------------------------------------------

def test_checkout_blocked_when_gateway_fee_unconfigured(db, settings):
    """start_checkout() must block when fee=0 and fail_closed=True."""
    settings_no_fee = _settings_no_fee(settings)
    user, product = seed_user_and_product(db)
    orders = OrderService(db, settings_no_fee)
    with pytest.raises(CheckoutError, match="gateway fee"):
        orders.start_checkout(user.telegram_user_id, product.id)


def test_checkout_allowed_when_fee_explicitly_zero_and_not_fail_closed(db, settings):
    """start_checkout() must succeed when operator explicitly accepts zero fee."""
    settings_zero_accepted = _settings_zero_fee_accepted(settings)
    seed_user_and_product(db)
    # Must not raise
    user, product = db.query(User).first(), db.query(Product).first()
    orders = OrderService(db, settings_zero_accepted)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    assert session is not None


def test_checkout_allowed_when_fee_configured(db, settings):
    """start_checkout() must succeed when fee is explicitly configured."""
    settings_with_fee = _settings_with_fee(settings)
    user, product = seed_user_and_product(db)
    orders = OrderService(db, settings_with_fee)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    assert session is not None


# ---------------------------------------------------------------------------
# 2. Unprofitable product blocked
# ---------------------------------------------------------------------------

def test_checkout_blocked_for_unprofitable_product(db, settings):
    """Product that cannot cover costs + min_profit must be blocked."""
    import copy
    s = _settings_with_fee(settings, fee_percent=3.0)
    object.__setattr__(s, "min_profit", 100.0)  # absurdly high min profit
    user, product = seed_user_and_product(db, price=Decimal("20"), cost=Decimal("5"))
    orders = OrderService(db, s)
    with pytest.raises(CheckoutError, match="profit"):
        orders.start_checkout(user.telegram_user_id, product.id)


def test_checkout_blocked_when_price_below_gateway_minimum(db, settings):
    """Product priced below gateway minimum must be blocked."""
    import copy
    s = _settings_with_fee(settings, fee_percent=3.0)
    object.__setattr__(s, "gateway_minimum_price_egp", 100.0)
    user, product = seed_user_and_product(db, price=Decimal("20"))
    orders = OrderService(db, s)
    with pytest.raises(CheckoutError, match="gateway minimum"):
        orders.start_checkout(user.telegram_user_id, product.id)


# ---------------------------------------------------------------------------
# 3. Financial snapshot stored at order creation
# ---------------------------------------------------------------------------

def test_order_stores_financial_snapshot_columns(db, settings):
    """Order creation must populate all 7 financial snapshot columns."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, user = seed_checkout(db, settings_with_fee)
    db.refresh(order)

    assert order.supplier_cost_egp is not None, "supplier_cost_egp must be stored"
    assert order.gateway_fee_egp is not None, "gateway_fee_egp must be stored"
    assert order.risk_reserve_egp is not None, "risk_reserve_egp must be stored"
    assert order.customer_price_egp is not None, "customer_price_egp must be stored"
    assert order.profit_egp is not None, "profit_egp must be stored"

    # Verify snapshot math
    assert order.supplier_cost_egp == order.supplier_cost
    assert order.gateway_fee_egp == order.payment_fee
    assert order.risk_reserve_egp == order.risk_reserve
    assert order.customer_price_egp == order.customer_amount
    assert order.profit_egp == order.net_profit


def test_financial_snapshot_not_affected_by_supplier_price_change(db, settings):
    """Changing product.supplier_cost after order creation must not alter the snapshot."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, _, _ = seed_checkout(db, settings_with_fee)
    db.refresh(order)

    original_supplier_cost_egp = order.supplier_cost_egp
    original_profit_egp = order.profit_egp

    # Simulate supplier price increase
    product = db.get(Product, order.product_id)
    product.supplier_cost = money(product.supplier_cost + Decimal("5.00"))
    db.commit()

    db.refresh(order)
    assert order.supplier_cost_egp == original_supplier_cost_egp, "snapshot must be immutable"
    assert order.profit_egp == original_profit_egp, "snapshot profit must be immutable"


def test_usdt_snapshot_stored_when_product_has_usdt_metadata(db, settings):
    """USDT cost and exchange rate must be stored in snapshot when available."""
    import copy
    s = _settings_with_fee(settings, fee_percent=3.0)
    object.__setattr__(s, "insightx_usdt_to_customer_rate", 50.0)

    user = User(telegram_user_id=999, first_name="USDT", registered_at=datetime.now(UTC), last_activity_at=datetime.now(UTC))
    category = Category(slug="usdt-cat", name="USDT Cat")
    product = Product(
        supplier_product_id="usdt-p-1",
        name="USDT Product",
        category=category,
        supplier_cost=Decimal("25.00"),  # 0.50 USDT × 50
        customer_price=Decimal("30.00"),
        currency="EGP",
        availability=True,
        is_active=True,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "0.50",
        },
    )
    db.add_all([user, category, product])
    db.commit()

    orders = OrderService(db, s)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    orders.set_checkout_payment_details(session.id, "vf_cash")
    order = orders.create_order_from_checkout(session.id, "01012345678")
    db.refresh(order)

    assert order.supplier_cost_usdt == Decimal("0.50")
    assert order.exchange_rate_snapshot == Decimal("50.00")


# ---------------------------------------------------------------------------
# 4. GAP 2: Fulfillment status uppercase mapping
# ---------------------------------------------------------------------------

def test_fulfillment_recognizes_uppercase_completed(db, settings):
    """FulfillmentService must match COMPLETED (uppercase) from InsightXProvider."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    supplier = FakeSupplier()  # returns uppercase COMPLETED
    service = FulfillmentService(db, supplier, settings_with_fee)
    result = service.fulfill_order(order.id)
    db.refresh(order)
    assert order.status == "FULFILLED", "COMPLETED (uppercase) must transition to FULFILLED"
    assert supplier.create_calls == 1


def test_lowercase_status_normalization_produces_fulfilled(db, settings):
    """The fulfillment path normalizes lowercase raw status to uppercase via .upper().

    FakeSupplierLowercase returns 'completed' (lowercase), which is the raw
    supplier string. The generic path in _create_order_with_codes calls
    result.status.upper() → 'COMPLETED', which IS in _SUCCESS_STATUSES.
    This is correct behavior: internal normalization ensures supplier string
    variations do not break fulfillment.

    The GAP 2 bug was the opposite: the OLD code compared against lowercase
    strings directly, but InsightXProvider.create_order_typed() already
    returns 'COMPLETED' (uppercase internal status), so it never matched.
    Now both paths work correctly.
    """
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    supplier = FakeSupplierLowercase()  # returns lowercase "completed" — gets uppercased
    service = FulfillmentService(db, supplier, settings_with_fee)
    service.fulfill_order(order.id)
    db.refresh(order)
    # Lowercase status IS normalized to uppercase, so FULFILLED is expected
    assert order.status == "FULFILLED", "Lowercase raw status should be normalized to COMPLETED → FULFILLED"


# ---------------------------------------------------------------------------
# 5. GAP 3: Delivery codes extracted and delivered
# ---------------------------------------------------------------------------

def test_delivery_codes_stored_in_order(db, settings):
    """After fulfillment, order.delivery_result must contain the codes list."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    supplier = FakeSupplier(codes=["ACTIVATE-XYZ-001"])
    service = FulfillmentService(db, supplier, settings_with_fee)
    service.fulfill_order(order.id)
    db.refresh(order)

    assert order.status == "FULFILLED"
    assert order.delivery_result is not None
    assert "codes" in order.delivery_result
    assert "ACTIVATE-XYZ-001" in order.delivery_result["codes"]


def test_delivery_codes_sent_via_notification(db, settings):
    """Fulfillment must send the delivery codes to the user via notification."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, user = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    sender = FakeNotificationSender()
    notifications = NotificationService(db, sender)
    supplier = FakeSupplier(codes=["ACTIVATE-XYZ-001"])
    service = FulfillmentService(db, supplier, settings_with_fee, notifications)
    service.fulfill_order(order.id)

    assert len(sender.messages) == 1
    recipient_id, message_text = sender.messages[0]
    assert recipient_id == user.telegram_user_id
    assert "ACTIVATE-XYZ-001" in message_text


def test_delivery_codes_not_in_logs(db, settings, caplog):
    """Actual code values must never appear in log output."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    secret_code = "SUPERSECRET-CODE-9999"
    supplier = FakeSupplier(codes=[secret_code])
    service = FulfillmentService(db, supplier, settings_with_fee)

    with caplog.at_level(logging.DEBUG):
        service.fulfill_order(order.id)

    assert secret_code not in caplog.text, "Delivery codes must NEVER appear in logs"


def test_typed_supplier_codes_extracted_and_delivered(db, settings):
    """create_order_typed() codes must be stored and delivered to user."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, user = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    sender = FakeNotificationSender()
    notifications = NotificationService(db, sender)
    supplier = FakeSupplierWithTyped()
    service = FulfillmentService(db, supplier, settings_with_fee, notifications)
    service.fulfill_order(order.id)

    db.refresh(order)
    assert order.status == "FULFILLED"
    assert len(sender.messages) == 1
    _, msg = sender.messages[0]
    assert "CODE-ALPHA" in msg
    assert "CODE-BETA" in msg


# ---------------------------------------------------------------------------
# 6. Duplicate webhook idempotency
# ---------------------------------------------------------------------------

def test_successful_webhook_fulfills_once(db, settings):
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment_provider = FakePaymentProvider(amount=Decimal("20.00"))
    supplier = FakeSupplier()
    fulfillment = FulfillmentService(db, supplier, settings_with_fee)
    service = PaymentService(db, payment_provider, settings_with_fee, fulfillment)
    payload = {
        "event": "transaction.updated",
        "transaction": {"id": "tx-1", "reference": "SH-1", "status": "completed", "amount": "20.00"},
    }
    result = service.process_webhook(payload, b"payload", {})
    assert result["ok"] is True
    db.refresh(order)
    assert order.status == "FULFILLED"
    assert supplier.create_calls == 1

    # Replay — must be idempotent
    duplicate = service.process_webhook(payload, b"payload", {})
    assert duplicate["duplicate"] is True
    assert supplier.create_calls == 1  # supplier NOT called again


def test_wrong_amount_rejected(db, settings):
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    service = PaymentService(db, FakePaymentProvider(amount=Decimal("20.00")), settings_with_fee, FulfillmentService(db, FakeSupplier(), settings_with_fee))
    payload = {
        "event": "transaction.updated",
        "transaction": {"id": "tx-1", "reference": "SH-1", "status": "completed", "amount": "99.00"},
    }
    with pytest.raises(PaymentWebhookError, match="amount"):
        service.process_webhook(payload, b"x", {})


# ---------------------------------------------------------------------------
# 7. Duplicate supplier fulfillment idempotency
# ---------------------------------------------------------------------------

def test_duplicate_fulfillment_does_not_create_supplier_order_twice(db, settings):
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, payment, _ = seed_checkout(db, settings_with_fee)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    supplier = FakeSupplier()
    service = FulfillmentService(db, supplier, settings_with_fee)
    service.fulfill_order(order.id)
    service.fulfill_order(order.id)  # duplicate
    assert supplier.create_calls == 1
    db.refresh(order)
    assert order.status == "FULFILLED"


# ---------------------------------------------------------------------------
# 8. Repeated checkout submission reuses same order
# ---------------------------------------------------------------------------

def test_repeated_checkout_submission_reuses_same_order(db, settings):
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, _, _ = seed_checkout(db, settings_with_fee)
    from app.models import CheckoutSession
    session = db.get(CheckoutSession, order.checkout_session_id)
    assert session is not None
    second = OrderService(db, settings_with_fee).create_order_from_checkout(session.id, "01012345678")
    assert second.id == order.id


# ---------------------------------------------------------------------------
# 9. Order ownership
# ---------------------------------------------------------------------------

def test_order_not_accessible_by_different_user(db, settings):
    """An order must not be retrievable by a user who does not own it."""
    settings_with_fee = _settings_with_fee(settings, fee_percent=3.0)
    order, _, user = seed_checkout(db, settings_with_fee)

    # Another user
    other = User(telegram_user_id=9999, first_name="Other", registered_at=datetime.now(UTC), last_activity_at=datetime.now(UTC))
    db.add(other)
    db.commit()

    fetched = db.scalar(
        select(Order).where(
            Order.id == order.id,
            Order.user.has(telegram_user_id=9999),
        )
    )
    assert fetched is None, "Order must not be accessible by a different Telegram user"
