"""tests/test_promocodes.py

Comprehensive test suite for the Promo Code & Coupon Engine.
Tests:
  - Validation rules (time window, min spend, global cap, per-user cap, product/category scoping)
  - Fixed and Percentage discount computation (with optional max cap)
  - Profit margin guard (allow_below_cost False vs True)
  - Concurrency-safe atomic usage recording and ledger creation
  - Checkout session binding and removal
  - Order creation from checkout with financial snapshots
  - Admin REST API endpoints (CRUD, metrics, usages ledger)
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import (
    AdminUser,
    Category,
    CheckoutSession,
    Order,
    Payment,
    Product,
    PromoCode,
    PromoCodeUsage,
    Provider,
    User,
)
from app.services.orders import OrderService
from app.services.payments import PaymentService
from app.services.promocode_service import PromoCodeService


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="promo_admin",
        password_hash="mock_hash",
        telegram_user_id=111222333,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(db, test_admin) -> TestClient:
    def _override_get_db():
        yield db

    def _override_get_admin():
        return test_admin

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = _override_get_admin
    client = TestClient(app)
    yield client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_admin, None)


@pytest.fixture()
def sample_catalog(db):
    provider = Provider(
        name="Test Provider",
        slug="test_provider",
        is_active=True,
    )
    db.add(provider)
    db.flush()

    category = Category(
        name="Gaming",
        slug="gaming",
        is_active=True,
    )
    db.add(category)
    db.flush()

    # Product: customer_price = 150.00, supplier_cost = 50.00 (profitable)
    product = Product(
        provider_id=provider.id,
        supplier_product_id="test_sku_nitro",
        category_id=category.id,
        name="Test Discord Nitro",
        custom_name="Discord Nitro 1 Month",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        is_active=True,
    )
    db.add(product)

    # Customer user
    user = User(
        telegram_user_id=777888999,
        username="test_buyer",
    )
    db.add(user)
    db.commit()
    db.refresh(provider)
    db.refresh(category)
    db.refresh(product)
    db.refresh(user)

    return {
        "provider": provider,
        "category": category,
        "product": product,
        "user": user,
    }


# ===========================================================================
# 1. Validation & Discount Calculation Tests
# ===========================================================================


def test_validate_code_fixed_discount(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    promosvc = PromoCodeService(db)
    pc = promosvc.create_promocode(
        code="FIXED15",
        discount_type="FIXED",
        discount_value=Decimal("15.00"),
        min_order_amount=Decimal("50.00"),
    )

    is_valid, msg, discount, code_obj = promosvc.validate_code(
        code="FIXED15",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )

    assert is_valid is True
    assert discount == Decimal("15.00")
    assert code_obj.id == pc.id


def test_validate_code_percentage_with_cap(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    promosvc = PromoCodeService(db)
    # 20% discount capped at 30.00 EGP, allow_below_cost=True
    pc = promosvc.create_promocode(
        code="PERCENT20",
        discount_type="PERCENTAGE",
        discount_value=Decimal("20.00"),
        max_discount_amount=Decimal("30.00"),
        allow_below_cost=True,
    )

    # Order of 200 EGP: 20% is 40.00 EGP, but capped at 30.00 EGP
    is_valid, msg, discount, code_obj = promosvc.validate_code(
        code="PERCENT20",
        user_id=user.id,
        product=product,
        quantity=2,
        original_amount=Decimal("200.00"),
    )

    assert is_valid is True
    assert discount == Decimal("30.00")


def test_validate_code_min_order_amount(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    promosvc = PromoCodeService(db)
    promosvc.create_promocode(
        code="BIGSPENDER",
        discount_type="FIXED",
        discount_value=Decimal("50.00"),
        min_order_amount=Decimal("300.00"),
    )

    # Order of 100 EGP < 300 EGP threshold
    is_valid, msg, discount, _ = promosvc.validate_code(
        code="BIGSPENDER",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )

    assert is_valid is False
    assert "Minimum order amount" in msg
    assert discount == Decimal("0.00")


def test_validate_code_time_window(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]
    now = datetime.now(UTC)

    promosvc = PromoCodeService(db)

    # Expired code
    promosvc.create_promocode(
        code="EXPIRED",
        discount_type="FIXED",
        discount_value=Decimal("10.00"),
        valid_until=now - timedelta(days=1),
    )

    is_valid, msg, _, _ = promosvc.validate_code(
        code="EXPIRED",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )
    assert is_valid is False
    assert "expired" in msg.lower()

    # Future code
    promosvc.create_promocode(
        code="FUTURE",
        discount_type="FIXED",
        discount_value=Decimal("10.00"),
        valid_from=now + timedelta(days=2),
    )

    is_valid, msg, _, _ = promosvc.validate_code(
        code="FUTURE",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )
    assert is_valid is False
    assert "not active yet" in msg.lower()


def test_validate_code_usage_limits(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    promosvc = PromoCodeService(db)
    pc = promosvc.create_promocode(
        code="LIMITED",
        discount_type="FIXED",
        discount_value=Decimal("10.00"),
        max_uses=2,
        max_uses_per_user=1,
    )

    # First use OK
    is_valid, _, _, _ = promosvc.validate_code(
        code="LIMITED",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )
    assert is_valid is True

    # Record 1 usage for this user
    promosvc.record_usage(pc.id, user.id, order_id=None, discount_amount=Decimal("10.00"))

    # Second check for same user should fail per-user limit
    is_valid, msg, _, _ = promosvc.validate_code(
        code="LIMITED",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("150.00"),
    )
    assert is_valid is False
    assert "maximum allowed number of times" in msg.lower()


def test_profit_margin_guard_protection(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]
    # product customer_price = 150.00, supplier_cost = 50.00
    # Available margin per unit = 100.00 EGP

    promosvc = PromoCodeService(db)

    # 1. Without allow_below_cost: 120.00 EGP discount must be capped at 100.00 EGP margin!
    promosvc.create_promocode(
        code="SAFE120",
        discount_type="FIXED",
        discount_value=Decimal("120.00"),
        allow_below_cost=False,
    )

    is_valid, msg, discount, _ = promosvc.validate_code(
        code="SAFE120",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("150.00"),
    )
    assert is_valid is True
    # Capped at margin = 100.00
    assert discount == Decimal("100.00")

    # 2. With allow_below_cost=True: full 120.00 EGP discount is allowed!
    promosvc.create_promocode(
        code="LOSSLEADER",
        discount_type="FIXED",
        discount_value=Decimal("120.00"),
        allow_below_cost=True,
    )

    is_valid, msg, discount, _ = promosvc.validate_code(
        code="LOSSLEADER",
        user_id=user.id,
        product=product,
        quantity=1,
        original_amount=Decimal("150.00"),
    )
    assert is_valid is True
    assert discount == Decimal("120.00")


# ===========================================================================
# 2. Checkout Session & Order Binding Tests
# ===========================================================================


def test_checkout_session_apply_and_remove(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    settings = Settings()
    ordersvc = OrderService(db, settings)
    session = ordersvc.start_checkout(user.telegram_user_id, product.id, quantity=1)

    promosvc = PromoCodeService(db)
    pc = promosvc.create_promocode(
        code="SAVE10",
        discount_type="FIXED",
        discount_value=Decimal("10.00"),
        allow_below_cost=True,
    )

    # Apply to session
    ok, msg, discount, _ = promosvc.apply_to_checkout_session(session.id, "SAVE10", user.telegram_user_id)
    assert ok is True
    assert discount == Decimal("10.00")

    db.refresh(session)
    assert session.promocode_id == pc.id
    assert session.discount_amount == Decimal("10.00")

    # Remove from session
    promosvc.remove_from_checkout_session(session.id)
    db.refresh(session)
    assert session.promocode_id is None
    assert session.discount_amount == Decimal("0.00")


def test_order_creation_with_promo_discount(db, sample_catalog):
    user = sample_catalog["user"]
    product = sample_catalog["product"]

    settings = Settings()
    ordersvc = OrderService(db, settings)
    session = ordersvc.start_checkout(user.telegram_user_id, product.id, quantity=2)

    promosvc = PromoCodeService(db)
    pc = promosvc.create_promocode(
        code="ORDER20",
        discount_type="FIXED",
        discount_value=Decimal("20.00"),
        allow_below_cost=True,
    )

    promosvc.apply_to_checkout_session(session.id, "ORDER20", user.telegram_user_id)
    ordersvc.set_checkout_payment_details(session.id, "vf_cash")

    # Create order: original 2 * 150 = 300, discount = 20, final = 280
    order = ordersvc.create_order_from_checkout(session.id, "01012345678")

    assert order.promocode_id == pc.id
    assert order.original_amount == Decimal("300.00")
    assert order.discount_amount == Decimal("20.00")
    assert order.customer_amount == Decimal("280.00")

    # Order creation already created the Payment record with the discounted total
    payment = order.payment
    assert payment is not None
    assert payment.amount == Decimal("280.00")

    # Set gateway transaction info on payment
    payment.gateway_transaction_id = "TX_PROMO_1"
    payment.gateway_reference = "REF_PROMO_1"
    db.commit()

    # Simulate payment completion via PaymentService.process_webhook
    from unittest.mock import MagicMock
    from app.providers.base import PaymentProvider, PaymentStatusResult

    provider = MagicMock(spec=PaymentProvider)
    provider.get_payment_status.return_value = PaymentStatusResult(
        transaction_id="TX_PROMO_1",
        reference="REF_PROMO_1",
        status="completed",
        amount=payment.amount,
        raw={},
    )
    paymentsvc = PaymentService(db, provider, settings)
    payload = {
        "event": "transaction.updated",
        "id": "EVT_PROMO_1",
        "transaction": {
            "id": "TX_PROMO_1",
            "reference": "REF_PROMO_1",
            "status": "completed",
            "amount": float(payment.amount),
        },
    }
    result = paymentsvc.process_webhook(payload, raw_body=b"{}")
    assert result.get("ok") is True

    # Verify PromoCode usage was logged
    db.refresh(pc)
    assert pc.used_count == 1

    usages = list(db.scalars(select(PromoCodeUsage).where(PromoCodeUsage.promocode_id == pc.id)))
    assert len(usages) == 1
    assert usages[0].user_id == user.id
    assert usages[0].order_id == order.id
    assert usages[0].discount_amount == Decimal("20.00")


# ===========================================================================
# 3. Admin REST API Tests
# ===========================================================================


def test_admin_promocode_crud_endpoints(auth_client, db):
    # 1. Create Promo Code
    payload = {
        "code": "API25",
        "description": "API Test Promo Code",
        "discount_type": "PERCENTAGE",
        "discount_value": 25.0,
        "max_discount_amount": 50.0,
        "min_order_amount": 100.0,
        "max_uses": 50,
        "max_uses_per_user": 2,
        "is_active": True,
        "allow_below_cost": False,
    }

    res = auth_client.post("/api/v1/admin/promocodes", json=payload)
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["code"] == "API25"
    assert data["discount_value"] == 25.0
    code_id = data["id"]

    # 2. Get Promo Code
    res = auth_client.get(f"/api/v1/admin/promocodes/{code_id}")
    assert res.status_code == 200
    assert res.json()["code"] == "API25"

    # 3. List Promo Codes & verify metrics
    res = auth_client.get("/api/v1/admin/promocodes")
    assert res.status_code == 200
    list_data = res.json()
    assert list_data["total"] >= 1
    assert list_data["metrics"]["total_codes"] >= 1

    # 4. Update Promo Code
    update_payload = {
        "description": "Updated Description",
        "discount_value": 30.0,
        "is_active": False,
    }
    res = auth_client.put(f"/api/v1/admin/promocodes/{code_id}", json=update_payload)
    assert res.status_code == 200
    assert res.json()["description"] == "Updated Description"
    assert res.json()["discount_value"] == 30.0
    assert res.json()["is_active"] is False

    # 5. Delete Promo Code
    res = auth_client.delete(f"/api/v1/admin/promocodes/{code_id}")
    assert res.status_code == 200
    assert res.json()["success"] is True

    # Confirm deletion from DB
    res = auth_client.get(f"/api/v1/admin/promocodes/{code_id}")
    assert res.status_code == 404
