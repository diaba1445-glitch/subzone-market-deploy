"""
Interactive Admin Workflows for Product Visibility and Price Management Tests.

Covers active commands:
1. /hideproduct (empty state, non-admin rejection, direct-ID backward compatibility).
2. /showproduct (empty state, direct-ID backward compatibility).
3. /changeprice (non-admin rejection, state TTL expiration).
4. Price validation helper tests.
5. Customer store isolation & regression tests.
"""
from __future__ import annotations

from decimal import Decimal
import pytest

from app.config import Settings
from app.models import Category, Product
from app.telegram import TelegramBot, validate_admin_price_input
from tests.test_telegram_ui import MockTelegramClient


@pytest.fixture
def admin_bot_setup(db):
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[1001, 1002],
        markup_percent="20.0",
        min_profit_egp="50.0",
        gateway_fee_percent="2.0",
        gateway_minimum_price_egp="10.0",
        risk_reserve_egp="5.0",
    )
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)
    return settings, client, bot, db


def _create_category_and_products(db, num_visible=10, num_hidden=3):
    cat = Category(slug="test-cat", name="Test Category")
    db.add(cat)
    db.flush()

    products = []
    for i in range(1, num_visible + 1):
        p = Product(
            supplier_product_id=f"vis-{i}",
            name=f"Visible Product {i:02d}",
            category=cat,
            supplier_cost=Decimal("100.00"),
            customer_price=Decimal("150.00"),
            suggested_price=Decimal("150.00"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
            duration="1 Year",
            delivery_type="Instant Code",
            product_metadata={},
        )
        db.add(p)
        products.append(p)

    for j in range(1, num_hidden + 1):
        p = Product(
            supplier_product_id=f"hid-{j}",
            name=f"Hidden Product {j:02d}",
            category=cat,
            supplier_cost=Decimal("200.00"),
            customer_price=Decimal("280.00"),
            suggested_price=Decimal("280.00"),
            currency="EGP",
            availability=True,
            store_visible=False,
            is_active=True,
            duration="1 Year",
            delivery_type="Instant Code",
            product_metadata={},
        )
        db.add(p)
        products.append(p)

    db.commit()
    return cat, products


# ==============================================================================
# 1. Price Validation Unit Tests
# ==============================================================================

def test_validate_admin_price_input_valid():
    assert validate_admin_price_input("800") == Decimal("800.00")
    assert validate_admin_price_input("800.00") == Decimal("800.00")
    assert validate_admin_price_input("799.50") == Decimal("799.50")
    assert validate_admin_price_input("799.5") == Decimal("799.50")
    assert validate_admin_price_input("0") == Decimal("0.00")
    assert validate_admin_price_input("0.00") == Decimal("0.00")


def test_validate_admin_price_input_invalid():
    with pytest.raises(ValueError, match="cannot be empty"):
        validate_admin_price_input("")
    with pytest.raises(ValueError, match="cannot be empty"):
        validate_admin_price_input("   ")
    with pytest.raises(ValueError, match="Invalid price format"):
        validate_admin_price_input("abc")
    with pytest.raises(ValueError, match="Invalid price format"):
        validate_admin_price_input("800 EGP")
    with pytest.raises(ValueError, match="Invalid price format"):
        validate_admin_price_input("1,000")
    with pytest.raises(ValueError, match="cannot be negative"):
        validate_admin_price_input("-50")
    with pytest.raises(ValueError, match="more than 2 decimal places"):
        validate_admin_price_input("800.123")


# ==============================================================================
# 2. /hideproduct Command Tests
# ==============================================================================

def test_hideproduct_empty_state(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    _create_category_and_products(db, num_visible=0, num_hidden=2)

    bot.handle_update({
        "update_id": 4,
        "message": {"message_id": 30, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/hideproduct"},
    })

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "👁 No Visible Products" in msg["text"]
    assert "All products are currently hidden" in msg["text"]


def test_hideproduct_non_admin_rejected(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target = products[0]

    # Non-admin command
    bot.handle_update({
        "update_id": 6,
        "message": {"message_id": 50, "chat": {"id": 9999}, "from": {"id": 9999}, "text": "/hideproduct"},
    })
    # Non-admin gets standard store view instead of admin controls
    assert "SubZone Store" in client.sent_messages[-1]["text"]

    # Non-admin forged callback
    bot.handle_update({
        "update_id": 7,
        "callback_query": {
            "id": "cb_forge",
            "from": {"id": 9999},
            "message": {"message_id": 50, "chat": {"id": 9999}},
            "data": f"admin:hide_product:{target.id}",
        },
    })
    db.refresh(target)
    assert target.store_visible is True  # Unchanged!


def test_hideproduct_direct_id_backward_compatibility(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target = products[0]

    bot.handle_update({
        "update_id": 8,
        "message": {"message_id": 60, "chat": {"id": 1001}, "from": {"id": 1001}, "text": f"/hideproduct {target.id}"},
    })

    db.refresh(target)
    assert target.store_visible is False
    assert "🙈 Product Hidden" in client.sent_messages[-1]["text"]


# ==============================================================================
# 3. /showproduct Command Tests
# ==============================================================================

def test_showproduct_empty_state(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    _create_category_and_products(db, num_visible=3, num_hidden=0)

    bot.handle_update({
        "update_id": 12,
        "message": {"message_id": 80, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/showproduct"},
    })

    msg = client.sent_messages[0]
    assert "🙈 No Hidden Products" in msg["text"]
    assert "All products are currently visible" in msg["text"]


def test_showproduct_direct_id_backward_compatibility(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=0, num_hidden=2)
    target = products[0]

    bot.handle_update({
        "update_id": 13,
        "message": {"message_id": 90, "chat": {"id": 1001}, "from": {"id": 1001}, "text": f"/showproduct {target.id}"},
    })

    db.refresh(target)
    assert target.store_visible is True
    assert "👁️ Product Visible" in client.sent_messages[-1]["text"]


# ==============================================================================
# 4. /changeprice Command & Security Tests
# ==============================================================================

def test_changeprice_non_admin_authorization(admin_bot_setup):
    """Non-admin cannot open price list or confirm price changes."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=1, num_hidden=0)
    target = products[0]

    # Non-admin command
    bot.handle_update({
        "update_id": 70,
        "message": {"message_id": 150, "chat": {"id": 8888}, "from": {"id": 8888}, "text": "/changeprice"},
    })
    assert "SubZone Store" in client.sent_messages[-1]["text"]

    # Non-admin forged callback
    bot.handle_update({
        "update_id": 71,
        "callback_query": {
            "id": "cb_forge_p",
            "from": {"id": 8888},
            "message": {"message_id": 150, "chat": {"id": 8888}},
            "data": f"admin:change_price:{target.id}",
        },
    })
    assert 8888 not in bot._admin_states


def test_customer_store_and_purchase_regression(admin_bot_setup):
    """Verify customer store visibility and product purchase flows remain intact."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=1)
    visible_p = products[0]
    hidden_p = products[2]

    # Customer browses category
    bot.handle_update({
        "update_id": 80,
        "callback_query": {
            "id": "cb_cust_cat",
            "from": {"id": 5555, "first_name": "Alice"},
            "message": {"message_id": 160, "chat": {"id": 5555}},
            "data": f"cat:{cat.id}",
        },
    })

    cat_msg = client.edited_messages[-1]
    cat_buttons = cat_msg["reply_markup"]["inline_keyboard"]
    # Only visible products appear to customers
    button_callbacks = [btn["callback_data"] for row in cat_buttons for btn in row]
    assert any(cb.startswith(f"prod:{visible_p.id}") for cb in button_callbacks)
    assert not any(cb.startswith(f"prod:{hidden_p.id}") for cb in button_callbacks)

    # Customer clicks visible product
    bot.handle_update({
        "update_id": 81,
        "callback_query": {
            "id": "cb_cust_prod",
            "from": {"id": 5555, "first_name": "Alice"},
            "message": {"message_id": 160, "chat": {"id": 5555}},
            "data": f"prod:{visible_p.id}",
        },
    })

    prod_msg = client.edited_messages[-1]
    assert visible_p.name in prod_msg["text"]
    assert "150.00 EGP" in prod_msg["text"]
    assert any(btn["callback_data"].startswith(f"buy:{visible_p.id}") for row in prod_msg["reply_markup"]["inline_keyboard"] for btn in row)


def test_admin_price_state_ttl_expiration(admin_bot_setup):
    """Admin price change input session expires after 300 seconds."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=1, num_hidden=0)
    target = products[0]

    # Set up expired state (created 400 seconds ago)
    bot._admin_states[1001] = {
        "action": "awaiting_price_input",
        "product_id": target.id,
        "product_name": target.name,
        "current_price": target.customer_price,
        "currency": target.currency,
        "chat_id": 1001,
        "message_id": 300,
        "created_at": 1000.0,  # Expired
    }

    bot.handle_update({
        "update_id": 100,
        "message": {"message_id": 301, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "800"},
    })

    # Should fallback to store view and pop expired state
    assert 1001 not in bot._admin_states
    assert "SubZone Store" in client.sent_messages[-1]["text"]
