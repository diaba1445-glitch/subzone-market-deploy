from datetime import UTC, datetime, timedelta
from decimal import Decimal
import pytest
from sqlalchemy import select

from app.models import Category, CheckoutSession, Order, Payment, Product
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.services.orders import CheckoutError, OrderService
from app.services.payments import PaymentService
from app.state_machine import OrderStatus


def _create_order_for_test(db, user_id=3001, status=OrderStatus.PENDING_PAYMENT.value, quantity=3):
    cat = Category(slug="canc-cat", name="Cancel Category", is_active=True)
    db.add(cat)
    db.flush()
    prod = Product(
        supplier_product_id="SUP-CANC-1",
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

    service = OrderService(db, None)
    user = service.upsert_user(user_id, "testuser", "Test", "User", "en")
    
    session = CheckoutSession(
        id=f"sess_{user_id}",
        telegram_user_id=user_id,
        product_id=prod.id,
        quantity=quantity,
        state="ACTIVE",
        wallet_method="vf_cash",
        expires_at=datetime.now(UTC) + timedelta(minutes=20),
    )
    db.add(session)
    db.flush()

    order = Order(
        internal_order_id=f"SUBZ-TEST-{user_id}",
        user_id=user.id,
        product_id=prod.id,
        checkout_session_id=session.id,
        quantity=quantity,
        status=status,
        customer_price=Decimal("200.00"),
        customer_amount=Decimal("600.00"),
        supplier_cost=Decimal("300.00"),
        payment_fee=Decimal("12.00"),
        risk_reserve=Decimal("15.00"),
        gross_profit=Decimal("300.00"),
        net_profit=Decimal("273.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=order.internal_order_id,
        gateway_transaction_id=f"GTX_{user_id}",
        gateway_reference=f"REF_{user_id}",
        amount=Decimal("600.00"),
        currency="EGP",
        wallet_method="vf_cash",
        wallet_number_last4="9281",
        status="CANCELLED" if status == OrderStatus.CANCELLED.value else ("COMPLETED" if status == OrderStatus.PAYMENT_CONFIRMED.value else "PENDING"),
    )
    db.add(payment)
    db.commit()
    return order, session, payment


def test_payment_cancellation_interactive_flow(admin_bot_setup):
    """Test full cancellation confirmation and execution flow."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3001, status=OrderStatus.PAYMENT_PENDING.value)

    # Step 1: User clicks [ ❌ Cancel Payment ] on order screen
    bot.handle_update({
        "update_id": 1,
        "callback_query": {
            "id": "cb_cancel_tap",
            "from": {"id": 3001},
            "message": {"message_id": 50, "chat": {"id": 3001}},
            "data": f"cancel_pay:{order.id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "⚠️ Cancel Payment?" in msg["text"]
    assert order.internal_order_id in msg["text"]
    assert "600.00 EGP" in msg["text"]
    assert "Are you sure you want to cancel this payment request?" in msg["text"]

    # Verify order is NOT cancelled yet (confirmation required!)
    db.refresh(order)
    assert order.status == OrderStatus.PAYMENT_PENDING.value

    # Step 2: User confirms cancellation [ ✅ Yes, Cancel Payment ]
    bot.handle_update({
        "update_id": 2,
        "callback_query": {
            "id": "cb_cancel_confirm",
            "from": {"id": 3001},
            "message": {"message_id": 50, "chat": {"id": 3001}},
            "data": f"cancel_pay_confirm:{order.id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "❌ Payment Cancelled" in msg["text"]
    assert "This only cancels the order in SubZone." in msg["text"]
    assert "transfer you already approved or sent may still complete" in msg["text"]

    # Verify DB mutations:
    db.refresh(order)
    db.refresh(payment)
    db.refresh(session)
    assert order.status == OrderStatus.CANCELLED.value
    assert payment.status == "CANCELLED"
    assert session.state == "CANCELLED"


def test_paid_payment_cannot_be_cancelled(admin_bot_setup):
    """Race condition: If payment becomes PAID/CONFIRMED, cancellation must be safely rejected."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3002, status=OrderStatus.PAYMENT_CONFIRMED.value)

    bot.handle_update({
        "update_id": 10,
        "callback_query": {
            "id": "cb_cancel_paid",
            "from": {"id": 3002},
            "message": {"message_id": 60, "chat": {"id": 3002}},
            "data": f"cancel_pay:{order.id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "⚠️ Payment Already Completed" in msg["text"]

    # Try direct forged confirmation callback
    bot.handle_update({
        "update_id": 11,
        "callback_query": {
            "id": "cb_cancel_paid_confirm",
            "from": {"id": 3002},
            "message": {"message_id": 60, "chat": {"id": 3002}},
            "data": f"cancel_pay_confirm:{order.id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "Payment has already been confirmed and cannot be cancelled" in msg["text"]

    # DB state must remain PAYMENT_CONFIRMED
    db.refresh(order)
    assert order.status == OrderStatus.PAYMENT_CONFIRMED.value


def test_late_webhook_quarantined_for_cancelled_order(admin_bot_setup):
    """A verified late Sha7nawy payment is recorded and alerted without fulfilling a CANCELLED order."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3003, status=OrderStatus.CANCELLED.value)

    from unittest.mock import MagicMock
    from app.models import PaymentEvent, PaymentTransaction
    from app.services.notifications import NotificationService
    from app.services.fulfillment import FulfillmentService

    mock_provider = MagicMock()
    mock_provider.get_payment_status.return_value = PaymentStatusResult(
        payment.gateway_transaction_id,
        payment.gateway_reference,
        "completed",
        Decimal("600.00"),
        {"status": "completed"},
    )
    mock_supplier = MagicMock()
    mock_telegram_sender = MagicMock()
    
    notifications = NotificationService(db, mock_telegram_sender)
    fulfillment = FulfillmentService(db, mock_supplier, settings, notifications)
    fulfillment.fulfill_order = MagicMock(wraps=fulfillment.fulfill_order)

    ps = PaymentService(db, mock_provider, settings, fulfillment=fulfillment, notifications=notifications)
    webhook_payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": payment.gateway_transaction_id,
            "reference": payment.gateway_reference,
            "status": "completed",
            "amount": 600.0,
            "currency": "EGP",
            "method": "vf_cash",
            "phone": "01003019281",
        }
    }
    result = ps.process_webhook(webhook_payload, b"{}")

    # 1. Accepted with clean response
    assert result["ok"] is True
    assert result["ignored"] is True
    assert result["reason"] == "order_cancelled"

    # 2. PaymentEvent created with status QUARANTINED_LATE_PAYMENT
    event = db.scalar(select(PaymentEvent).where(PaymentEvent.gateway_transaction_id == payment.gateway_transaction_id))
    assert event is not None
    assert event.status == "QUARANTINED_LATE_PAYMENT"

    # 3. Order remains CANCELLED
    db.refresh(order)
    assert order.status == OrderStatus.CANCELLED.value

    # 4. The actual gateway payment is recorded as completed.
    db.refresh(payment)
    assert payment.status == "COMPLETED"

    # 5. PaymentTransaction records the received funds.
    tx_count = db.scalar(select(PaymentTransaction).where(PaymentTransaction.order_id == order.id))
    assert tx_count is not None
    assert tx_count.status == "COMPLETED"

    # 6. FulfillmentService.fulfill_order NOT called
    fulfillment.fulfill_order.assert_not_called()

    # 7. No delivery result or activation codes
    assert order.delivery_result is None

    # 8. Admins receive a late-payment alert; the customer receives no fulfillment notice.
    assert mock_telegram_sender.send_message.call_count == len(settings.admin_telegram_ids)
    assert "Late Sha7nawy Payment Quarantined" in mock_telegram_sender.send_message.call_args_list[0].args[1]

    # 9. No supplier (InsightX) API call made
    mock_supplier.create_order_typed.assert_not_called()

    # 10. Duplicate delivery idempotency
    dup_res = ps.process_webhook(webhook_payload, b"{}")
    assert dup_res["ok"] is True
    assert dup_res["duplicate"] is True


def test_new_order_starts_cleanly_after_cancellation(admin_bot_setup):
    """After cancelling an order, starting a new purchase starts cleanly at quantity 1."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3004, status=OrderStatus.PENDING_PAYMENT.value)

    # Cancel the order
    service = OrderService(db, settings)
    service.cancel_payment_request(order.id, 3004)

    # User opens product again
    bot.handle_update({
        "update_id": 20,
        "callback_query": {
            "id": "cb_new_prod",
            "from": {"id": 3004},
            "message": {"message_id": 70, "chat": {"id": 3004}},
            "data": f"prod:{order.product_id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   1" in msg["text"]
    assert "Total:      200.00 EGP" in msg["text"]


def test_cancelling_payment_process_does_not_hijack_subsequent_text_messages(admin_bot_setup):
    """When a customer cancels out of wallet number entry, subsequent text messages are not treated as wallet numbers."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3005, status=OrderStatus.PENDING_PAYMENT.value)

    # Session is ACTIVE with wallet_method set
    session.state = "ACTIVE"
    session.wallet_method = "vf_cash"
    db.commit()

    # User clicks "Cancel & Back to Store" (data="store")
    bot.handle_update({
        "update_id": 30,
        "callback_query": {
            "id": "cb_cancel_back_store",
            "from": {"id": 3005},
            "message": {"message_id": 80, "chat": {"id": 3005}},
            "data": "store",
        },
    })

    # Verify session in DB was abandoned
    db.refresh(session)
    assert session.state == "ABANDONED"
    assert session.wallet_method is None

    # Customer now sends a free text message (e.g. asking a question or greeting)
    client.sent_messages.clear()
    bot.handle_update({
        "update_id": 31,
        "message": {
            "message_id": 81,
            "chat": {"id": 3005},
            "from": {"id": 3005},
            "text": "Hello Subzone!",
        },
    })

    # The bot must NOT respond with "Invalid wallet number"
    for msg in client.sent_messages:
        assert "Invalid wallet number" not in msg["text"]


def test_admin_broadcast_after_incomplete_checkout(admin_bot_setup):
    """Admin who previously had an incomplete checkout can broadcast without wallet prompt collision."""
    settings, client, bot, db = admin_bot_setup
    admin_id = settings.admin_telegram_ids[0]

    # Create an active session with wallet_method for the admin
    order, session, payment = _create_order_for_test(db, user_id=admin_id, status=OrderStatus.PENDING_PAYMENT.value)
    session.state = "ACTIVE"
    session.wallet_method = "vf_cash"
    db.commit()

    # Admin opens /admin -> Broadcast Message
    bot.handle_update({
        "update_id": 40,
        "message": {
            "message_id": 90,
            "chat": {"id": admin_id},
            "from": {"id": admin_id},
            "text": "/admin",
        },
    })
    bot.handle_update({
        "update_id": 41,
        "callback_query": {
            "id": "cb_adm_bcast",
            "from": {"id": admin_id},
            "message": {"message_id": 91, "chat": {"id": admin_id}},
            "data": "admin:broadcast",
        },
    })

    # Admin sends broadcast message text
    client.sent_messages.clear()
    bot.handle_update({
        "update_id": 42,
        "message": {
            "message_id": 92,
            "chat": {"id": admin_id},
            "from": {"id": admin_id},
            "text": "how are you today",
        },
    })

    # Bot must show Broadcast Preview and NOT wallet error
    assert len(client.sent_messages) == 1
    last_msg = client.sent_messages[-1]
    assert "Invalid wallet number" not in last_msg["text"]
    assert "Broadcast Preview" in last_msg["text"]
    assert "how are you today" in last_msg["text"]



def test_late_webhook_quarantined_for_failed_order(admin_bot_setup):
    """A completed webhook on a FAILED order is quarantined: no payment completion, no fulfilment."""
    settings, client, bot, db = admin_bot_setup
    order, session, payment = _create_order_for_test(db, user_id=3004, status=OrderStatus.FAILED.value)

    from unittest.mock import MagicMock
    from app.models import PaymentEvent

    fulfillment = MagicMock()
    ps = PaymentService(db, MagicMock(), settings, fulfillment=fulfillment, notifications=None)
    result = ps.process_webhook(
        {"event": "transaction.completed", "data": {"reference": payment.gateway_reference, "status": "completed", "amount": 600.0}},
        b"{}",
    )

    assert result["reason"] == "order_terminal_quarantined"
    fulfillment.fulfill_order.assert_not_called()
    db.refresh(order)
    db.refresh(payment)
    assert order.status == OrderStatus.FAILED.value
    assert payment.status != "COMPLETED"
    event = db.scalar(select(PaymentEvent).where(PaymentEvent.payment_id == payment.id))
    assert event.status == "QUARANTINED_LATE_PAYMENT"
