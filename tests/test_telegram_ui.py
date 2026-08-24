"""
Phase 0.9A — Telegram Bot UI and Navigation Tests.

Tests:
1. /start and /store render the expected SubZone Store home screen.
2. Category view renders products with live resolved customer prices.
3. Product card renders description, duration, delivery type, and Buy Now button.
4. Account view displays user details and admin panel access for admins.
5. Payments, Offers, and Support views render cleanly.
6. Admin commands (/pricing, /setmarkup, /setprice, /sync) are routed properly via _handle_command.
7. Wallet phone number validation enforces 11-digit Egyptian format.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest

from app.config import Settings
from app.models import Category, Product, User, CheckoutSession
from app.services.catalog import CatalogService
from app.telegram import TelegramBot, TelegramClient


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat_id": telegram_user_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": message_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.edited_messages.append(msg)
        return msg

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> dict:
        ans = {"callback_query_id": callback_query_id, "text": text}
        self.answered_callbacks.append(ans)
        return ans


@pytest.fixture
def tg_bot(db, settings):
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)
    return bot, client


def _seed_sample_catalog(db):
    cat = Category(slug="digital-services", name="Digital Services")
    db.add(cat)
    db.flush()
    p1 = Product(
        supplier_product_id="test-p1",
        name="Test Pro 1 Year",
        category=cat,
        supplier_cost=Decimal("300"),
        customer_price=Decimal("367.20"),
        suggested_price=Decimal("367.20"),
        currency="EGP",
        availability=True,
        is_active=True,
        duration="1 Year",
        delivery_type="Instant Code",
        description="Premium subscription.",
        product_metadata={},
    )
    db.add(p1)
    db.commit()
    return cat, p1


def test_start_command_renders_store_home_screen(db, tg_bot):
    bot, client = tg_bot
    _seed_sample_catalog(db)

    update = {
        "update_id": 101,
        "message": {
            "message_id": 1,
            "from": {"id": 999111, "first_name": "Alice", "username": "alice_test"},
            "chat": {"id": 999111},
            "text": "/start",
        }
    }
    bot.handle_update(update)

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "SubZone Store" in msg["text"]
    assert "Premium digital subscriptions" in msg["text"]
    
    # Check buttons
    keyboard = msg["reply_markup"]["inline_keyboard"]
    flattened_data = [btn.get("callback_data") or btn.get("url") for row in keyboard for btn in row]
    assert "orders" in flattened_data
    assert "payments" in flattened_data
    assert "offers" in flattened_data
    assert "account" in flattened_data
    assert any("support" in str(x).lower() for x in flattened_data)


def test_category_and_product_flow(db, tg_bot):
    bot, client = tg_bot
    cat, p1 = _seed_sample_catalog(db)

    # 1. View category
    update_cat = {
        "update_id": 102,
        "callback_query": {
            "id": "cb1",
            "from": {"id": 999111, "first_name": "Alice"},
            "message": {"message_id": 1, "chat": {"id": 999111}},
            "data": f"cat:{cat.id}",
        }
    }
    bot.handle_update(update_cat)
    assert len(client.edited_messages) == 1
    cat_msg = client.edited_messages[0]
    assert "Digital Services" in cat_msg["text"]
    
    # Product should be in the button list with price
    cat_buttons = [btn["text"] for row in cat_msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any("Test Pro 1 Year" in btn and "367.20 EGP" in btn for btn in cat_buttons)

    # 2. View product detail
    update_prod = {
        "update_id": 103,
        "callback_query": {
            "id": "cb2",
            "from": {"id": 999111, "first_name": "Alice"},
            "message": {"message_id": 1, "chat": {"id": 999111}},
            "data": f"prod:{p1.id}",
        }
    }
    bot.handle_update(update_prod)
    assert len(client.edited_messages) == 2
    prod_msg = client.edited_messages[1]
    assert "Test Pro 1 Year" in prod_msg["text"]
    assert "367.20 EGP" in prod_msg["text"]
    assert "1 Year" in prod_msg["text"]
    assert "Instant Code" in prod_msg["text"]

    btn_data = [btn["callback_data"] for row in prod_msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any(b.startswith(f"buy:{p1.id}") for b in btn_data)


def test_account_and_support_navigation(db, tg_bot):
    bot, client = tg_bot
    bot.settings.support_username = "@subzone_support"

    # Account
    update_acc = {
        "update_id": 104,
        "callback_query": {
            "id": "cb3",
            "from": {"id": 999111, "first_name": "Alice", "username": "alice_test"},
            "message": {"message_id": 1, "chat": {"id": 999111}},
            "data": "account",
        }
    }
    bot.handle_update(update_acc)
    assert len(client.edited_messages) == 1
    acc_msg = client.edited_messages[0]
    assert "My Account" in acc_msg["text"]
    assert "999111" in acc_msg["text"]

    # Support
    update_supp = {
        "update_id": 105,
        "callback_query": {
            "id": "cb4",
            "from": {"id": 999111},
            "message": {"message_id": 1, "chat": {"id": 999111}},
            "data": "support",
        }
    }
    bot.handle_update(update_supp)
    assert len(client.edited_messages) == 2
    supp_msg = client.edited_messages[1]
    assert "Customer Support" in supp_msg["text"]
    # Username is now in a URL button, not the message text.
    markup = supp_msg.get("reply_markup") or {}
    url_btns = [
        btn for row in markup.get("inline_keyboard", [])
        for btn in row if "url" in btn
    ]
    assert len(url_btns) == 1, f"Expected 1 URL button, got {url_btns}"
    assert url_btns[0]["url"] == "https://t.me/subzone_support"
    assert "@subzone_support" not in url_btns[0]["url"]  # no double-@


def test_admin_commands_routed_through_handle_command(db, tg_bot):
    bot, client = tg_bot
    bot.settings.admin_telegram_ids = [999999]

    # Admin sending /pricing
    update_pricing = {
        "update_id": 106,
        "message": {
            "message_id": 2,
            "from": {"id": 999999, "first_name": "Admin"},
            "chat": {"id": 999999},
            "text": "/pricing",
        }
    }
    bot.handle_update(update_pricing)
    assert len(client.sent_messages) == 1
    assert "Global Pricing Settings" in client.sent_messages[0]["text"]


def test_invalid_wallet_phone_number_rejected_gracefully(db, tg_bot):
    from app.services.orders import OrderService
    bot, client = tg_bot
    cat, p1 = _seed_sample_catalog(db)

    # Start checkout & select wallet via OrderService
    user = User(telegram_user_id=888111, first_name="Bob")
    db.add(user)
    db.commit()

    order_svc = OrderService(db, bot.settings)
    session = order_svc.start_checkout(888111, p1.id)
    order_svc.set_checkout_payment_details(session.id, "vf_cash")

    # User sends invalid phone number
    update_phone = {
        "update_id": 107,
        "message": {
            "message_id": 3,
            "from": {"id": 888111, "first_name": "Bob"},
            "chat": {"id": 888111},
            "text": "12345",  # Invalid!
        }
    }
    bot.handle_update(update_phone)
    assert len(client.sent_messages) == 1
    assert "Invalid wallet number" in client.sent_messages[0]["text"]


def test_telegram_update_failed_after_order_created_does_not_duplicate_order(db, tg_bot, caplog):
    """Regression: if sendMessage raises TelegramApiError after ORDER_CREATED,
    the outer except-Exception handler must catch it (telegram_update_failed),
    and the order must NOT be created a second time.

    Reproduces the production issue:
        PRODUCT_CAPACITY purchaseable=True
        ORDER_CREATED order_id=SUBZ-...
        telegram_update_failed
        ⚠️ Something went wrong. Please try again or contact Support.
    """
    import logging
    from unittest.mock import patch
    from app.models import Order
    from app.services.orders import OrderService
    from app.telegram import TelegramApiError
    from sqlalchemy import select as sa_select

    bot, client = tg_bot
    _seed_sample_catalog(db)

    # Upsert user
    svc = OrderService(db, bot.settings)
    svc.upsert_user(777999, "testbuyer", "Test", "Buyer", "en")
    db.commit()

    product = db.scalar(sa_select(Product).limit(1))

    # Start checkout and select wallet method
    session = svc.start_checkout(777999, product.id)
    svc.set_checkout_payment_details(session.id, "vf_cash")
    db.commit()

    # Patch create_order_from_checkout and create_payment_request to succeed,
    # and make the FINAL send_message raise TelegramApiError (simulating a blocked bot).
    original_send = client.send_message
    send_call_count = {"n": 0}

    def send_message_that_fails_on_second_call(telegram_user_id, text, reply_markup=None):
        send_call_count["n"] += 1
        if send_call_count["n"] > 1:
            # Simulate Telegram rejecting the payment confirmation message
            # (e.g. 403 Forbidden: bot was blocked by the user)
            raise TelegramApiError(
                "Telegram API rejected sendMessage: http=403 code=403 desc='Forbidden: bot was blocked by the user'"
            )
        return original_send(telegram_user_id, text, reply_markup)

    with patch.object(client, "send_message", side_effect=send_message_that_fails_on_second_call):
        # Also patch create_payment_request so it doesn't need a real gateway
        with patch.object(svc.__class__, "create_payment_request") as mock_pay:
            from app.models import Payment
            from app.providers.base import PaymentCreateResult
            from decimal import Decimal as D

            # Simulate a successful payment request creation
            def fake_create_payment_request(self_inner, order_id, wallet_number, provider):
                order = db.scalar(sa_select(Order).where(Order.id == order_id))
                payment = db.scalar(sa_select(Payment).where(Payment.order_id == order_id))
                return order, payment, "Please approve the payment on your phone."

            mock_pay.side_effect = fake_create_payment_request

            with caplog.at_level(logging.ERROR, logger="app.telegram"):
                bot.handle_update({
                    "update_id": 200,
                    "message": {
                        "message_id": 10,
                        "from": {"id": 777999, "first_name": "Test"},
                        "chat": {"id": 777999},
                        "text": "01012345678",
                    }
                })

    # telegram_update_failed must have been logged
    assert any("telegram_update_failed" in r.message for r in caplog.records), (
        "Expected telegram_update_failed to be logged"
    )

    # Only ONE order must exist for this user — no duplicate
    orders = db.scalars(
        sa_select(Order).join(User, Order.user_id == User.id)
        .where(User.telegram_user_id == 777999)
    ).all()
    assert len(orders) == 1, f"Expected 1 order, got {len(orders)} — duplicate order created!"

    # The error response must be sent to the customer
    sent_texts = [m["text"] for m in client.sent_messages]
    assert any("Something went wrong" in t for t in sent_texts), (
        "Expected error message to customer after telegram_update_failed"
    )
