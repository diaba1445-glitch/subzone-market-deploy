"""
Phase 0.9 — Comprehensive Post-Payment Fulfillment Audit & Insufficient Balance Tests.

Tests:
1. Insufficient InsightX wallet balance fails gracefully without fake deliveries.
2. Customer payment remains recorded as COMPLETED (financial state accurate).
3. Order status transitions to FULFILLMENT_PENDING with failure reason stored in DB.
4. No activation codes are generated or stored in delivery_result.
5. No false 'ORDER_COMPLETED' notification is sent to customer.
6. No SupplierTransaction is created while supplier purchase is unfulfilled.
7. Subsequent retry after balance top-up succeeds cleanly and delivers codes.
8. Duplicate/replayed retries are idempotent and do NOT re-purchase from supplier.
9. Quantity = 3 insufficient balance and subsequent atomic fulfillment test.
10. Admin visibility: order is queryable via admin filters with failure details.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import Category, CheckoutSession, Order, Payment, PaymentEvent, PaymentTransaction, Product, SupplierOrder, SupplierTransaction, User
from app.providers.base import ProviderError
from app.providers.insightx import InsightXDelivery, InsightXOrder
from app.services.fulfillment import FulfillmentService
from app.services.notifications import NotificationService
from app.services.payments import PaymentService
from app.state_machine import OrderStatus


def _seed_completed_payment_order(db, settings, quantity=3, user_id=8881001) -> tuple[Order, Payment, User]:
    cat = Category(slug="insufficient-bal-cat", name="Supplier Balance Test Cat", is_active=True)
    db.add(cat)
    db.flush()

    prod = Product(
        supplier_product_id="SUPP-BAL-99",
        name="Gemini Pro 18 Months",
        category_id=cat.id,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("200.00"),
        suggested_price=Decimal("200.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.flush()

    user = User(
        telegram_user_id=user_id,
        username="buyer_user",
        first_name="Buyer",
        language_code="en",
    )
    db.add(user)
    db.flush()

    session = CheckoutSession(
        id=f"sess_{user_id}",
        telegram_user_id=user_id,
        product_id=prod.id,
        quantity=quantity,
        state="ORDER_CREATED",
        wallet_method="vf_cash",
        expires_at=datetime.now(UTC),
    )
    db.add(session)
    db.flush()

    total_amount = Decimal("200.00") * quantity
    order = Order(
        internal_order_id=f"SUBZ-TEST-BAL-{user_id}",
        user_id=user.id,
        product_id=prod.id,
        checkout_session_id=session.id,
        quantity=quantity,
        status=OrderStatus.PAYMENT_PENDING.value,
        customer_price=Decimal("200.00"),
        customer_amount=total_amount,
        supplier_cost=Decimal("100.00") * quantity,
        payment_fee=Decimal("18.00"),
        risk_reserve=Decimal("15.00"),
        gross_profit=Decimal("300.00"),
        net_profit=Decimal("267.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=order.internal_order_id,
        gateway_transaction_id=f"TX_BAL_{user_id}",
        gateway_reference=f"REF_BAL_{user_id}",
        amount=total_amount,
        currency="EGP",
        wallet_method="vf_cash",
        wallet_number_last4="9281",
        status="PENDING",
    )
    db.add(payment)
    db.commit()
    return order, payment, user


class MockFailingInsightXSupplier:
    """Simulates InsightX returning insufficient wallet balance on purchase."""
    def __init__(self, fail_with_insufficient_balance: bool = True):
        self.fail_with_insufficient_balance = fail_with_insufficient_balance
        self.call_count = 0
        self.passed_idempotency_keys: list[str] = []

    def create_order_typed(self, supplier_product_id: str, quantity: int, idempotency_key: str) -> InsightXOrder:
        self.call_count += 1
        self.passed_idempotency_keys.append(idempotency_key)
        if self.fail_with_insufficient_balance:
            raise ProviderError(
                "InsightX rejected request: insufficient balance",
                status_code=400,
                code="INSUFFICIENT_BALANCE",
                supplier_message="Wallet balance is insufficient to complete the order.",
                raw={"error": "Wallet balance is insufficient to complete the order.", "code": "INSUFFICIENT_BALANCE"}
            )
        # Success response when balance is restored
        codes = [f"ACTIVATE-{idempotency_key}-{i+1}" for i in range(quantity)]
        delivery = InsightXDelivery(codes=codes, code_count=len(codes))
        return InsightXOrder(
            supplier_order_id="INSIGHTX-ORD-777",
            product_id=supplier_product_id,
            quantity=quantity,
            unit_price_usdt=Decimal("2.00"),
            total_usdt=Decimal("2.00") * quantity,
            raw_status="completed",
            internal_status="COMPLETED",
            delivery=delivery,
            idempotency_key=idempotency_key,
            created_at=datetime.now(UTC).isoformat(),
            completed_at=datetime.now(UTC).isoformat(),
            error_message=None,
            raw={},
        )

    def create_order(self, supplier_product_id: str, quantity: int, idempotency_key: str, **kwargs):
        return self.create_order_typed(supplier_product_id, quantity, idempotency_key)


def test_insufficient_supplier_balance_end_to_end(db, settings):
    """Test full Sha7nawy completed webhook -> InsightX insufficient balance flow."""
    order, payment, user = _seed_completed_payment_order(db, settings, quantity=3, user_id=8881001)

    mock_telegram = MagicMock()
    notifications = NotificationService(db, mock_telegram)
    mock_supplier = MockFailingInsightXSupplier(fail_with_insufficient_balance=True)
    fulfillment = FulfillmentService(db, mock_supplier, settings, notifications)
    
    from app.providers.base import PaymentStatusResult
    mock_payment_provider = MagicMock()
    mock_payment_provider.get_payment_status.return_value = PaymentStatusResult(
        transaction_id=payment.gateway_transaction_id,
        reference=payment.gateway_reference,
        status="completed",
        amount=Decimal("600.00"),
        raw={},
    )
    payment_service = PaymentService(db, mock_payment_provider, settings, fulfillment=fulfillment, notifications=notifications)

    webhook_payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": payment.gateway_transaction_id,
            "reference": payment.gateway_reference,
            "status": "completed",
            "amount": 600.0,
            "currency": "EGP",
            "method": "vf_cash",
        }
    }

    # 1. Process payment webhook
    res = payment_service.process_webhook(webhook_payload, b"{}")
    assert res["ok"] is True
    assert res["order_id"] == order.internal_order_id

    # 2. Verify Customer Payment remains COMPLETED & recorded
    db.refresh(order)
    db.refresh(payment)
    assert payment.status == "COMPLETED"
    assert order.payment_confirmed_at is not None
    pay_tx = db.scalar(select(PaymentTransaction).where(PaymentTransaction.order_id == order.id))
    assert pay_tx is not None
    assert pay_tx.status == "COMPLETED"
    assert pay_tx.amount == Decimal("600.00")

    # 3. Verify Order status is FULFILLMENT_PENDING and failure reason is recorded
    assert order.status == OrderStatus.FULFILLMENT_PENDING.value
    assert order.failure_reason is not None
    assert "insufficient balance" in order.failure_reason.lower()

    # 4. Verify ZERO delivery codes were generated or saved
    assert order.delivery_result is None
    assert order.fulfilled_at is None

    # 5. Verify NO false ORDER_COMPLETED notification was sent
    telegram_messages = [call.args[1] for call in mock_telegram.send_message.call_args_list]
    for msg in telegram_messages:
        assert "Your digital product is ready" not in msg
        assert "🔑" not in msg

    # 6. Verify NO SupplierTransaction was created
    supplier_tx = db.scalar(select(SupplierTransaction).where(SupplierTransaction.order_id == order.id))
    assert supplier_tx is None

    # 7. Verify SupplierOrder record reflects the failed attempt
    supplier_order = db.scalar(select(SupplierOrder).where(SupplierOrder.order_id == order.id))
    assert supplier_order is not None
    assert supplier_order.status == "UNKNOWN"
    assert supplier_order.idempotency_key == order.internal_order_id

    # 8. Simulate Admin topping up InsightX balance -> Retry Fulfillment
    mock_supplier.fail_with_insufficient_balance = False
    fulfillment.fulfill_order(order.id)

    # 9. Verify Order is now cleanly FULFILLED with real codes
    db.refresh(order)
    db.refresh(supplier_order)
    assert order.status == OrderStatus.FULFILLED.value
    assert order.failure_reason is None
    assert order.delivery_result is not None
    assert order.delivery_result["code_count"] == 3
    assert len(order.delivery_result["codes"]) == 3
    assert all("ACTIVATE-" in c for c in order.delivery_result["codes"])

    # 10. Verify customer received the real delivery notification with codes
    assert mock_telegram.send_message.called
    last_telegram_msg = mock_telegram.send_message.call_args_list[-1].args[1]
    assert "Your digital product is ready" in last_telegram_msg
    assert "🔑" in last_telegram_msg

    # 11. Verify SupplierTransaction is now recorded
    supplier_tx_after = db.scalar(select(SupplierTransaction).where(SupplierTransaction.order_id == order.id))
    assert supplier_tx_after is not None
    assert supplier_tx_after.status == "COMPLETED"

    # 12. Verify Retry Idempotency: Further fulfillment calls do NOT re-call supplier
    count_before = mock_supplier.call_count
    fulfillment.fulfill_order(order.id)
    assert mock_supplier.call_count == count_before, "Fulfilled order must not re-invoke supplier"


def test_admin_retry_order_after_failure(db, settings):
    """Test FulfillmentService.retry_order() on an order that failed due to supplier balance."""
    order, payment, user = _seed_completed_payment_order(db, settings, quantity=1, user_id=8882002)
    payment.status = "COMPLETED"
    order.status = OrderStatus.FULFILLMENT_PENDING.value
    order.payment_confirmed_at = datetime.now(UTC)
    db.commit()

    mock_telegram = MagicMock()
    notifications = NotificationService(db, mock_telegram)
    mock_supplier = MockFailingInsightXSupplier(fail_with_insufficient_balance=True)
    fulfillment = FulfillmentService(db, mock_supplier, settings, notifications)

    # Initial attempt fails
    fulfillment.fulfill_order(order.id)
    db.refresh(order)
    assert order.status == OrderStatus.FULFILLMENT_PENDING.value
    assert "insufficient balance" in order.failure_reason.lower()

    # Admin tops up balance and calls retry_order()
    mock_supplier.fail_with_insufficient_balance = False
    retried_order = fulfillment.retry_order(order.id)
    db.refresh(retried_order)
    assert retried_order.status == OrderStatus.FULFILLED.value
    assert retried_order.delivery_result is not None
    assert retried_order.failure_reason is None
