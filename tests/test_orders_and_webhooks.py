from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import Category, PaymentEvent, Product, User
from app.providers.base import PaymentCreateResult, PaymentStatusResult, SupplierOrderResult
from app.services.fulfillment import FulfillmentService
from app.services.orders import OrderService
from app.services.payments import PaymentService, PaymentWebhookError


class FakePaymentProvider:
    def __init__(self):
        self.status_calls = 0

    def create_payment(self, **kwargs):
        return PaymentCreateResult("tx-1", "SH-1", "pending", kwargs["amount"], "approve", {"data": {"reference": "SH-1"}})

    def get_payment_status(self, *, reference):
        self.status_calls += 1
        return PaymentStatusResult("tx-1", reference, "completed", Decimal("20.00"), {"status": True})

    def confirm_payment(self, **kwargs):
        raise AssertionError("not used")


class FakeSupplier:
    def __init__(self):
        self.create_calls = 0

    def create_order(self, product_id, quantity, idempotency_key, **kwargs):
        self.create_calls += 1
        return SupplierOrderResult("supplier-1", "completed", {"code": "DELIVERED"}, {"id": "supplier-1", "status": "completed"})

    def get_order(self, order_id):
        return SupplierOrderResult(order_id, "completed", {"code": "DELIVERED"}, {"id": order_id, "status": "completed"})


def seed_checkout(db, settings):
    user = User(telegram_user_id=123, first_name="Test", registered_at=__import__("datetime").datetime.now(__import__("datetime").UTC), last_activity_at=__import__("datetime").datetime.now(__import__("datetime").UTC))
    category = Category(slug="apps", name="Apps")
    product = Product(supplier_product_id="p-1", name="Test Product", category=category, supplier_cost=Decimal("5"), customer_price=Decimal("20"), currency="EGP", availability=True, is_active=True)
    db.add_all([user, category, product])
    db.commit()
    orders = OrderService(db, settings)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    orders.set_checkout_payment_details(session.id, "vf_cash")
    order = orders.create_order_from_checkout(session.id, "01012345678")
    order, payment, _ = orders.create_payment_request(order.id, "01012345678", FakePaymentProvider())
    return order, payment


def test_successful_webhook_fulfills_once(db, settings):
    order, payment = seed_checkout(db, settings)
    payment_provider = FakePaymentProvider()
    supplier = FakeSupplier()
    fulfillment = FulfillmentService(db, supplier, settings)
    service = PaymentService(db, payment_provider, settings, fulfillment)
    # V2 webhook body shape
    payload = {"event": "transaction.completed", "data": {"reference": "SH-1", "order_id": order.internal_order_id, "transaction_id": "tx-1", "status": "completed", "amount": "20.00"}}
    result = service.process_webhook(payload, b"payload", {})
    assert result["ok"] is True
    db.refresh(order)
    assert order.status == "FULFILLED"
    assert supplier.create_calls == 1
    duplicate = service.process_webhook(payload, b"payload", {})
    assert duplicate["duplicate"] is True
    assert payment_provider.status_calls == 1
    # V2 event_id is "SH-1:transaction.completed" (no X-Sha7nawy-Delivery header)
    assert db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == "SH-1:transaction.completed")).processed_at is not None


def test_wrong_amount_is_rejected(db, settings):
    order, payment = seed_checkout(db, settings)
    service = PaymentService(db, FakePaymentProvider(), settings, FulfillmentService(db, FakeSupplier(), settings))
    # V2 webhook — wrong amount
    payload = {"event": "transaction.completed", "data": {"reference": "SH-1", "order_id": order.internal_order_id, "transaction_id": "tx-1", "status": "completed", "amount": "21.00"}}
    with pytest.raises(PaymentWebhookError, match="amount"):
        service.process_webhook(payload, b"different", {})


def test_duplicate_fulfillment_does_not_create_supplier_order_twice(db, settings):
    order, payment = seed_checkout(db, settings)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = __import__("datetime").datetime.now(__import__("datetime").UTC)
    db.commit()
    supplier = FakeSupplier()
    service = FulfillmentService(db, supplier, settings)
    service.fulfill_order(order.id)
    service.fulfill_order(order.id)
    assert supplier.create_calls == 1
    db.refresh(order)
    assert order.status == "FULFILLED"


def test_repeated_checkout_submission_reuses_same_order(db, settings):
    order, _ = seed_checkout(db, settings)
    # The checkout session is consumed and its unique order link makes a second
    # rapid Buy submission return the original financial transaction.
    from app.models import CheckoutSession

    session = db.get(CheckoutSession, order.checkout_session_id)
    assert session is not None
    second = OrderService(db, settings).create_order_from_checkout(session.id, "01012345678")
    assert second.id == order.id


# ---------------------------------------------------------------------------
# Regression: PostgreSQL FOR UPDATE + LEFT OUTER JOIN incompatibility
# ---------------------------------------------------------------------------
# SQLite silently accepted:
#   SELECT ... LEFT OUTER JOIN payment ... FOR UPDATE
# PostgreSQL raises:
#   psycopg2.errors.FeatureNotSupported: FOR UPDATE cannot be applied to the
#   nullable side of an outer join
#
# The fix uses a two-step approach:
#   Step 1: SELECT Order WHERE id=X FOR UPDATE  (no joins)
#   Step 2: SELECT Order WHERE id=X + joinedload(...)  (no FOR UPDATE)
#
# The tests below exercise fulfill_order() on orders with optional
# relationships absent (payment.status != COMPLETED, no supplier_order yet)
# — the exact case that caused the PostgreSQL error in production.
# ---------------------------------------------------------------------------


def test_fulfill_order_two_step_lock_no_completed_payment(db, settings):
    """fulfill_order on an order without a completed payment exits early safely.

    Exercises the new two-step locking query path without crashing,
    reproducing the optional-relationship scenario that broke on PostgreSQL.
    """
    import datetime as dt

    order, payment = seed_checkout(db, settings)
    # payment exists but is still PENDING — fulfillment should exit early
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = dt.datetime.now(dt.UTC)
    db.commit()

    supplier = FakeSupplier()
    service = FulfillmentService(db, supplier, settings)
    result = service.fulfill_order(order.id)

    # Exits early because payment.status != "COMPLETED"
    assert result.id == order.id
    assert supplier.create_calls == 0
    db.refresh(order)
    assert order.status == "FULFILLMENT_PENDING"


def test_fulfill_order_two_step_lock_with_completed_payment(db, settings):
    """fulfill_order two-step lock correctly fulfills an order end-to-end.

    Validates that the lock-then-reload pattern works for the happy path,
    including optional relationship loading (payment, supplier_order).
    """
    import datetime as dt

    order, payment = seed_checkout(db, settings)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = dt.datetime.now(dt.UTC)
    db.commit()

    supplier = FakeSupplier()
    service = FulfillmentService(db, supplier, settings)
    result = service.fulfill_order(order.id)

    db.refresh(order)
    assert order.status == "FULFILLED"
    assert supplier.create_calls == 1
    assert result.id == order.id


def test_fulfill_order_idempotent_after_two_step_lock(db, settings):
    """Calling fulfill_order twice on an already-FULFILLED order is idempotent.

    Ensures the two-step lock path returns early on the second call without
    creating a second supplier order.
    """
    import datetime as dt

    order, payment = seed_checkout(db, settings)
    payment.status = "COMPLETED"
    order.status = "FULFILLMENT_PENDING"
    order.payment_confirmed_at = dt.datetime.now(dt.UTC)
    db.commit()

    supplier = FakeSupplier()
    service = FulfillmentService(db, supplier, settings)
    service.fulfill_order(order.id)
    service.fulfill_order(order.id)  # second call — must be idempotent

    db.refresh(order)
    assert order.status == "FULFILLED"
    assert supplier.create_calls == 1


def test_order_payment_request_without_transaction_id_stores_null(db, settings):
    """Verify that order payment creation when provider returns transaction_id='' stores NULL instead of empty string."""
    from app.models import Category, Product, User
    from app.services.orders import OrderService
    import datetime as dt

    user = User(
        telegram_user_id=888999,
        first_name="OrderTester",
        registered_at=dt.datetime.now(dt.UTC),
        last_activity_at=dt.datetime.now(dt.UTC),
    )
    category = Category(slug="order-apps", name="Order Apps")
    product = Product(
        supplier_product_id="p-order-1",
        name="Test Order Product",
        category=category,
        supplier_cost=Decimal("5"),
        customer_price=Decimal("20"),
        currency="EGP",
        availability=True,
        is_active=True,
    )
    db.add_all([user, category, product])
    db.commit()

    orders = OrderService(db, settings)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    orders.set_checkout_payment_details(session.id, "vf_cash")
    order = orders.create_order_from_checkout(session.id, "01012345678")

    class EmptyTxProvider(FakePaymentProvider):
        def create_payment(self, **kwargs):
            return PaymentCreateResult(
                transaction_id="",
                reference="SH-ORDER-REF-1",
                status="pending",
                amount=kwargs["amount"],
                message="approve",
                raw={"data": {"reference": "SH-ORDER-REF-1"}},
            )

    order, payment, _ = orders.create_payment_request(order.id, "01012345678", EmptyTxProvider())
    assert payment.gateway_transaction_id is None
    db.refresh(payment)
    assert payment.gateway_transaction_id is None
    assert payment.gateway_reference == "SH-ORDER-REF-1"

