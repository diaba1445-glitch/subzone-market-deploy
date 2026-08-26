from decimal import Decimal
import pytest
from sqlalchemy import select

from app.models import Category, CheckoutSession, Order, Payment, Product
from app.providers.base import PaymentCreateResult
from app.services.orders import CheckoutError, OrderService
from app.services.catalog import resolve_final_price


def _setup_product(db, customer_price="200.00", supplier_cost="100.00"):
    cat = Category(slug="test-cat", name="Test Category", is_active=True)
    db.add(cat)
    db.flush()
    prod = Product(
        supplier_product_id="SUP-QTY-1",
        name="Gemini Pro 18 Months",
        category_id=cat.id,
        supplier_cost=Decimal(supplier_cost),
        customer_price=Decimal(customer_price),
        suggested_price=Decimal(customer_price),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()
    return cat, prod


def test_quantity_selector_ui_flow(admin_bot_setup):
    """Test interactive product quantity selector in Telegram UI."""
    settings, client, bot, db = admin_bot_setup
    cat, prod = _setup_product(db, customer_price="200.00")

    # Step 1: User views product (defaults to quantity 1)
    bot.handle_update({
        "update_id": 1,
        "callback_query": {
            "id": "cb_prod",
            "from": {"id": 2001, "first_name": "Bob"},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod:{prod.id}",
        },
    })
    msg = client.edited_messages[-1]
    assert "Unit price: 200.00 EGP" in msg["text"]
    assert "Quantity:   1" in msg["text"]
    assert "Total:      200.00 EGP" in msg["text"]

    # Step 2: User clicks ➕ to increment quantity to 2
    bot.handle_update({
        "update_id": 2,
        "callback_query": {
            "id": "cb_qty_2",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod_qty:{prod.id}:2",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   2" in msg["text"]
    assert "Total:      400.00 EGP" in msg["text"]

    # Step 3: User clicks ➕ to increment quantity to 3
    bot.handle_update({
        "update_id": 3,
        "callback_query": {
            "id": "cb_qty_3",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod_qty:{prod.id}:3",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   3" in msg["text"]
    assert "Total:      600.00 EGP" in msg["text"]

    # Step 4: User clicks ➖ to decrement quantity to 2
    bot.handle_update({
        "update_id": 4,
        "callback_query": {
            "id": "cb_qty_dec",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod_qty:{prod.id}:2",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   2" in msg["text"]
    assert "Total:      400.00 EGP" in msg["text"]


def test_quantity_limits_and_clamping(admin_bot_setup):
    """Test min quantity (1) and max quantity (10) enforcement."""
    settings, client, bot, db = admin_bot_setup
    cat, prod = _setup_product(db, customer_price="200.00")

    # Clamping below 1
    bot.handle_update({
        "update_id": 10,
        "callback_query": {
            "id": "cb_qty_min",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod_qty:{prod.id}:0",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   1" in msg["text"]
    assert "Total:      200.00 EGP" in msg["text"]

    # Clamping above max (10)
    bot.handle_update({
        "update_id": 11,
        "callback_query": {
            "id": "cb_qty_max",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"prod_qty:{prod.id}:50",
        },
    })
    msg = client.edited_messages[-1]
    assert "Quantity:   10" in msg["text"]
    assert "Total:      2000.00 EGP" in msg["text"]


def test_quantity_checkout_persistence_and_order_creation(admin_bot_setup, monkeypatch):
    """Test full checkout with quantity 3 persists quantity, unit price, and total amount."""
    settings, client, bot, db = admin_bot_setup
    cat, prod = _setup_product(db, customer_price="200.00")

    # Step 1: User continues to checkout with quantity = 3
    bot.handle_update({
        "update_id": 20,
        "callback_query": {
            "id": "cb_buy_3",
            "from": {"id": 2001, "first_name": "Bob"},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"buy:{prod.id}:3",
        },
    })
    session = db.scalar(
        select(CheckoutSession)
        .where(CheckoutSession.telegram_user_id == 2001, CheckoutSession.state == "ACTIVE")
        .order_by(CheckoutSession.created_at.desc())
    )
    assert session is not None
    assert session.quantity == 3

    # Step 2: Select Vodafone Cash
    bot.handle_update({
        "update_id": 21,
        "callback_query": {
            "id": "cb_wallet",
            "from": {"id": 2001},
            "message": {"message_id": 10, "chat": {"id": 2001}},
            "data": f"wallet:{session.id}:vf_cash",
        },
    })

    # Verify phone prompt message includes Cancel & Back to Store button
    phone_prompt_msg = client.sent_messages[-1]
    assert "Send the 11-digit wallet number" in phone_prompt_msg["text"]
    assert phone_prompt_msg.get("reply_markup") is not None
    cancel_btn = phone_prompt_msg["reply_markup"]["inline_keyboard"][0][0]
    assert "Cancel" in cancel_btn["text"]
    assert cancel_btn["callback_data"] == "store"

    # Step 3: Mock payment provider and send wallet number
    monkeypatch.setattr(
        "app.providers.payment_gateway.Sha7nawyPaymentProvider.create_payment",
        lambda *args, **kwargs: PaymentCreateResult(
            transaction_id="TX_QTY_333",
            reference="REF_QTY_333",
            status="pending",
            amount=Decimal("600.00"),
            message="Payment request created",
            raw={},
        )
    )
    bot.handle_update({
        "update_id": 22,
        "message": {"message_id": 11, "chat": {"id": 2001}, "from": {"id": 2001}, "text": "01003019281"},
    })

    # Verify Payment Request Created message
    last_msg = client.sent_messages[-1]
    assert "💳 Payment Request Created" in last_msg["text"]
    assert "Quantity:    3" in last_msg["text"]
    assert "Unit price:  200.00 EGP" in last_msg["text"]
    assert "Total:       600.00 EGP" in last_msg["text"]

    # Verify Order model in DB
    order = db.scalar(select(Order).where(Order.checkout_session_id == session.id))
    assert order is not None
    assert order.quantity == 3
    assert order.customer_price == Decimal("200.00")
    assert order.customer_amount == Decimal("600.00")
    assert order.payment.amount == Decimal("600.00")

    # Step 4: Price change in catalog must NOT alter historical order total
    prod.customer_price = Decimal("300.00")
    db.commit()
    db.refresh(order)
    assert order.quantity == 3
    assert order.customer_price == Decimal("200.00")
    assert order.customer_amount == Decimal("600.00")


def test_backward_compatibility_buy_without_qty_param(admin_bot_setup):
    """Test buy:{product_id} without quantity parameter defaults to quantity 1."""
    settings, client, bot, db = admin_bot_setup
    cat, prod = _setup_product(db, customer_price="200.00")

    bot.handle_update({
        "update_id": 30,
        "callback_query": {
            "id": "cb_buy_legacy",
            "from": {"id": 2002, "first_name": "Charlie"},
            "message": {"message_id": 20, "chat": {"id": 2002}},
            "data": f"buy:{prod.id}",
        },
    })
    session = db.scalar(
        select(CheckoutSession)
        .where(CheckoutSession.telegram_user_id == 2002, CheckoutSession.state == "ACTIVE")
        .order_by(CheckoutSession.created_at.desc())
    )
    assert session is not None
    assert session.quantity == 1
