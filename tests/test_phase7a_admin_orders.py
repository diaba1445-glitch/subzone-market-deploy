"""tests/test_phase7a_admin_orders.py

Automated tests for Phase 7A Admin Order Status Transition & Audit Fix:
  - Ensures PATCH /api/v1/admin/orders/{id} transitions through fulfillment.admin_transition_order
  - Verifies wallet refund + ticket clawback are triggered atomically on REFUNDED / CANCELLED
  - Verifies invalid status transitions are rejected with 409 Conflict (INVALID_ORDER_TRANSITION)
  - Verifies reason is required and validated
  - Verifies audit logs record ORDER_STATUS_CHANGED with admin_user_id and transition details
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import (
    AdminAuditLog,
    AdminUser,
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
from app.services.orders import OrderService
from app.services.ticket_service import TicketService
from app.services.wallet_service import WalletService
from app.state_machine import OrderStatus


@pytest.fixture()
def admin_user(db: Session) -> AdminUser:
    admin = AdminUser(
        username="superadmin_test",
        email="superadmin@example.com",
        password_hash="fake_hash",
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db: Session, admin_user: AdminUser) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: admin_user
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def setup_data(db: Session):
    provider = Provider(id=10, slug="insightx_7a", name="InsightX 7A", is_active=True)
    db.add(provider)

    category = Category(id=10, slug="streaming", name="Streaming", is_active=True)
    db.add(category)

    product = Product(
        id=101,
        provider_id=10,
        supplier_product_id="sub-month-101",
        name="1 Month Streaming Sub",
        category_id=10,
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("100.00"),
        customer_price_override_egp=Decimal("100.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(product)

    customer = User(
        id=55,
        telegram_user_id=88990011,
        username="order_patch_tester",
        first_name="PatchTester",
    )
    db.add(customer)
    db.commit()

    return {"provider": provider, "category": category, "product": product, "customer": customer}


def test_admin_patch_order_to_cancelled_triggers_wallet_refund(
    client: TestClient,
    db: Session,
    setup_data: dict,
    admin_user: AdminUser,
    settings: Settings,
):
    """Admin PATCH to CANCELLED on a wallet-paid order should atomically refund wallet balance."""
    customer = setup_data["customer"]
    product = setup_data["product"]

    wallet_service = WalletService(db)
    order_service = OrderService(db, settings)

    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="test",
        reference_id="credit_01",
    )
    assert wallet.balance == Decimal("100.00")

    # Checkout with wallet
    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)
    db.commit()

    db.refresh(wallet)
    assert wallet.balance == Decimal("0.00")
    assert order.status == OrderStatus.FULFILLMENT_PENDING.value

    # Move order to FULFILLMENT_REVIEW (e.g. review needed due to supplier stock issue)
    fulfillment_service = FulfillmentService(db)
    fulfillment_service._transition(order, OrderStatus.FULFILLMENT_REVIEW, "supplier", "Stock check required")
    db.commit()

    # Admin patches order to CANCELLED
    resp = client.patch(
        f"/api/v1/admin/orders/{order.id}",
        json={
            "status": OrderStatus.CANCELLED.value,
            "reason": "Out of stock supplier-side",
            "failure_reason": "Supplier reported item unavailable",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["old_status"] == OrderStatus.FULFILLMENT_REVIEW.value
    assert data["new_status"] == OrderStatus.CANCELLED.value
    assert data["reason"] == "Out of stock supplier-side"

    # Verify wallet was refunded
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")

    # Verify refund transaction
    refund_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.type == "ORDER_REFUND",
            WalletTransaction.reference_id == str(order.id),
        )
    )
    assert refund_tx is not None
    assert refund_tx.available_delta == Decimal("100.00")

    # Verify audit log was written
    audit = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.admin_user_id == admin_user.id,
            AdminAuditLog.action == "ORDER_STATUS_CHANGED",
            AdminAuditLog.resource_id == str(order.id),
        )
    )
    assert audit is not None
    assert audit.details["new_status"] == OrderStatus.CANCELLED.value


def test_admin_patch_order_to_refunded_claws_back_tickets_and_refunds_wallet(
    client: TestClient,
    db: Session,
    setup_data: dict,
    admin_user: AdminUser,
    settings: Settings,
):
    """Admin PATCH to REFUNDED should atomically claw back earned tickets and refund wallet."""
    customer = setup_data["customer"]
    product = setup_data["product"]

    wallet_service = WalletService(db)
    order_service = OrderService(db, settings)
    fulfillment_service = FulfillmentService(db)

    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="test",
        reference_id="credit_02",
    )

    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)

    # Deliver order: FULFILLMENT_PENDING -> FULFILLMENT_PROCESSING -> FULFILLED
    fulfillment_service._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "sys", "delivering")
    fulfillment_service._transition(order, OrderStatus.FULFILLED, "sys", "delivered")
    db.commit()

    # Customer has earned 2 tickets
    ticket_service = TicketService(db)
    balance = ticket_service.get_balance(customer.id)
    assert balance.available_tickets == 2

    # Move to REFUND_PENDING first (legal transition)
    fulfillment_service._transition(order, OrderStatus.REFUND_PENDING, "sys", "refund requested")
    db.commit()

    # Admin issues refund via PATCH
    resp = client.patch(
        f"/api/v1/admin/orders/{order.id}",
        json={
            "status": OrderStatus.REFUNDED.value,
            "reason": "Key expired early",
            "failure_reason": "Refund approved by support",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["old_status"] == OrderStatus.REFUND_PENDING.value
    assert data["new_status"] == OrderStatus.REFUNDED.value

    # Verify wallet refunded
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")

    # Verify tickets clawed back
    db.refresh(balance)
    assert balance.available_tickets == 0

    settlement = db.get(OrderTicketRefundSettlement, order.id)
    assert settlement is not None
    assert settlement.clawback_tickets == 2
    assert settlement.status == "SETTLED"


def test_admin_patch_order_invalid_transition_rejected(
    client: TestClient,
    db: Session,
    setup_data: dict,
    settings: Settings,
):
    """Admin PATCH attempting illegal transition (e.g. FULFILLED -> REFUNDED directly) should return 409."""
    customer = setup_data["customer"]
    product = setup_data["product"]

    wallet_service = WalletService(db)
    order_service = OrderService(db, settings)
    fulfillment_service = FulfillmentService(db)

    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="test",
        reference_id="credit_03",
    )

    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)

    fulfillment_service._transition(order, OrderStatus.FULFILLMENT_PROCESSING, "sys", "delivering")
    fulfillment_service._transition(order, OrderStatus.FULFILLED, "sys", "delivered")
    db.commit()

    # Attempt illegal jump directly from FULFILLED -> REFUNDED without REFUND_PENDING
    resp = client.patch(
        f"/api/v1/admin/orders/{order.id}",
        json={
            "status": OrderStatus.REFUNDED.value,
            "reason": "Attempting direct jump to REFUNDED",
        },
    )
    assert resp.status_code == 409
    data = resp.json()["detail"]
    assert data["code"] == "INVALID_ORDER_TRANSITION"
    assert data["current_status"] == OrderStatus.FULFILLED.value
    assert data["requested_status"] == OrderStatus.REFUNDED.value


def test_admin_patch_order_empty_reason_rejected(
    client: TestClient,
    db: Session,
    setup_data: dict,
    settings: Settings,
):
    """Admin PATCH with missing or whitespace-only reason must fail validation with 422."""
    customer = setup_data["customer"]
    product = setup_data["product"]

    wallet_service = WalletService(db)
    order_service = OrderService(db, settings)

    wallet = wallet_service.get_or_create_wallet(customer.id)
    wallet_service.credit(
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        type="ADMIN_CREDIT",
        reference_type="test",
        reference_id="credit_04",
    )

    session = order_service.start_checkout(
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        quantity=1,
    )
    order_service.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_service.checkout_with_wallet(session.id)
    db.commit()

    # Empty string reason
    resp = client.patch(
        f"/api/v1/admin/orders/{order.id}",
        json={"status": OrderStatus.CANCELLED.value, "reason": "   "},
    )
    assert resp.status_code == 422
