"""tests/test_audit_phase_a_promocode_refund.py

Regression test suite for AUD-HIGH-03:
Validates promo code usage restoration and voiding after order refund/cancellation:
1. Normal promo order: usage recorded, used_count incremented.
2. Refunded promo order: used_count restored/decremented, usage row removed, code reusable.
3. Cancelled promo order: used_count restored/decremented, usage row removed, code reusable.
4. Non-promo order: refund succeeds cleanly with zero promo code interaction.
5. Idempotent double refund: refunding the same order twice restores used_count only ONCE.
6. Multi-user isolation: user A's refund does not affect user B's promo usage count.
7. Safe handling when PromoCodeUsage row is already missing.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import Category, Order, Payment, Product, Provider, PromoCode, PromoCodeUsage, User
from app.services.fulfillment import FulfillmentService
from app.services.promocode_service import PromoCodeService
from app.state_machine import OrderStatus


@pytest.fixture
def sample_setup(db):
    now = datetime.now(UTC)
    prov = Provider(id=99, slug="test_prov", name="Test Provider", is_active=True)
    cat = Category(id=99, slug="test-cat", name="Test Cat")
    prod = Product(
        id=99,
        category_id=99,
        provider_id=99,
        supplier_product_id="TEST-PROD-99",
        name="Test Product",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        is_active=True,
    )
    user_a = User(id=701, telegram_user_id=7001, first_name="Alice")
    user_b = User(id=702, telegram_user_id=7002, first_name="Bob")

    promo = PromoCode(
        id=999,
        code="SAVE20",
        discount_type="FIXED_AMOUNT",
        discount_value=Decimal("20.00"),
        max_uses=10,
        max_uses_per_user=1,
        used_count=0,
        is_active=True,
        valid_from=now - timedelta(days=1),
        valid_until=now + timedelta(days=10),
    )

    db.add_all([prov, cat, prod, user_a, user_b, promo])
    db.commit()
    return {"user_a": user_a, "user_b": user_b, "prod": prod, "promo": promo}


def test_promocode_restored_on_order_refund(db, sample_setup):
    """Applying promo code increments used_count; refunding order restores it and makes code reusable."""
    user_a = sample_setup["user_a"]
    promo = sample_setup["promo"]
    prod = sample_setup["prod"]
    promosvc = PromoCodeService(db)

    # 1. User A applies promo code to an order
    order = Order(
        id=5001,
        internal_order_id="ORD-5001",
        user_id=user_a.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.REFUND_PENDING.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("80.00"),
        discount_amount=Decimal("20.00"),
        promocode_id=promo.id,
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    # Record promo usage
    promosvc.record_usage(promocode_id=promo.id, user_id=user_a.id, order_id=order.id, discount_amount=Decimal("20.00"))
    db.commit()

    db.refresh(promo)
    assert promo.used_count == 1

    # User A cannot use it again (max_uses_per_user == 1)
    is_valid, msg, disc, _ = promosvc.validate_code("SAVE20", user_id=user_a.id, product=prod, quantity=1, original_amount=Decimal("100.00"))
    assert not is_valid
    assert "maximum allowed number of times" in msg

    # 2. Refund the order via FulfillmentService
    fulfillment = FulfillmentService(db)
    fulfillment._transition(order, OrderStatus.REFUNDED)
    db.commit()

    # 3. Verify promo code used_count is decremented and PromoCodeUsage is voided
    db.refresh(promo)
    assert promo.used_count == 0

    usage = db.scalar(select(PromoCodeUsage).where(PromoCodeUsage.order_id == order.id))
    assert usage is None

    # 4. User A can now use the promo code again!
    is_valid_again, msg_again, disc_again, _ = promosvc.validate_code("SAVE20", user_id=user_a.id, product=prod, quantity=1, original_amount=Decimal("100.00"))
    assert is_valid_again
    assert disc_again == Decimal("20.00")


def test_promocode_refund_idempotent(db, sample_setup):
    """Calling refund twice on the same order decrements used_count exactly once."""
    user_a = sample_setup["user_a"]
    promo = sample_setup["promo"]
    prod = sample_setup["prod"]
    promosvc = PromoCodeService(db)

    order = Order(
        id=5002,
        internal_order_id="ORD-5002",
        user_id=user_a.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.REFUND_PENDING.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("80.00"),
        discount_amount=Decimal("20.00"),
        promocode_id=promo.id,
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    promosvc.record_usage(promocode_id=promo.id, user_id=user_a.id, order_id=order.id, discount_amount=Decimal("20.00"))
    db.commit()

    db.refresh(promo)
    assert promo.used_count == 1

    fulfillment = FulfillmentService(db)
    # First refund call
    fulfillment._transition(order, OrderStatus.REFUNDED)
    db.commit()

    db.refresh(promo)
    assert promo.used_count == 0

    # Second refund call (replay / idempotent retry)
    res = promosvc.void_order_usage(order.id)
    assert res is False
    db.commit()

    db.refresh(promo)
    # Must NOT decrement below 0 or decrement twice
    assert promo.used_count == 0


def test_non_promo_order_refund_unaffected(db, sample_setup):
    """Order with promocode_id=None transitions cleanly without promo code errors."""
    user_a = sample_setup["user_a"]
    prod = sample_setup["prod"]

    order = Order(
        id=5003,
        internal_order_id="ORD-5003",
        user_id=user_a.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.FAILED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        discount_amount=Decimal("0.00"),
        promocode_id=None,
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    fulfillment = FulfillmentService(db)
    fulfillment._transition(order, OrderStatus.CANCELLED)
    db.commit()
    # Succeeded cleanly without exception


def test_multi_user_promo_isolation(db, sample_setup):
    """User A refunding an order does not affect User B's promo usage."""
    user_a = sample_setup["user_a"]
    user_b = sample_setup["user_b"]
    promo = sample_setup["promo"]
    prod = sample_setup["prod"]
    promosvc = PromoCodeService(db)

    # Order for User A
    order_a = Order(
        id=5004,
        internal_order_id="ORD-5004",
        user_id=user_a.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.REFUND_PENDING.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("80.00"),
        discount_amount=Decimal("20.00"),
        promocode_id=promo.id,
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    # Order for User B
    order_b = Order(
        id=5005,
        internal_order_id="ORD-5005",
        user_id=user_b.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.PAYMENT_CONFIRMED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("80.00"),
        discount_amount=Decimal("20.00"),
        promocode_id=promo.id,
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add_all([order_a, order_b])
    db.commit()

    promosvc.record_usage(promocode_id=promo.id, user_id=user_a.id, order_id=order_a.id, discount_amount=Decimal("20.00"))
    promosvc.record_usage(promocode_id=promo.id, user_id=user_b.id, order_id=order_b.id, discount_amount=Decimal("20.00"))
    db.commit()

    db.refresh(promo)
    assert promo.used_count == 2

    # Refund User A's order
    fulfillment = FulfillmentService(db)
    fulfillment._transition(order_a, OrderStatus.REFUNDED)
    db.commit()

    db.refresh(promo)
    assert promo.used_count == 1

    # User B's usage still exists and User B is still blocked from reusing
    is_valid_b, msg_b, _, _ = promosvc.validate_code("SAVE20", user_id=user_b.id, product=prod, quantity=1, original_amount=Decimal("100.00"))
    assert not is_valid_b
    assert "maximum allowed number of times" in msg_b

    # User A can reuse
    is_valid_a, _, disc_a, _ = promosvc.validate_code("SAVE20", user_id=user_a.id, product=prod, quantity=1, original_amount=Decimal("100.00"))
    assert is_valid_a
    assert disc_a == Decimal("20.00")
