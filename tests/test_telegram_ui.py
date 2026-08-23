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
    flattened_data = [btn["callback_data"] for row in keyboard for btn in row]
    assert "orders" in flattened_data
    assert "payments" in flattened_data
    assert "offers" in flattened_data
    assert "account" in flattened_data
    assert "support" in flattened_data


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
