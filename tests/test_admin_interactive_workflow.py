"""
Interactive Admin Workflows for Product Visibility and Price Management Tests.

Covers:
1. /hideproduct (interactive list, selection, pagination, empty state, stale protection, authorization, direct-ID backward compatibility).
2. /showproduct (interactive list, selection, pagination, empty state, stale protection, authorization, direct-ID backward compatibility).
3. /changeprice (interactive list, input validation, confirmation screen, atomic mutation, cancel, stale protection, multi-admin isolation).
4. Price validation helper tests.
5. Customer store isolation & regression tests.
"""
from __future__ import annotations

from decimal import Decimal
import pytest

from app.config import Settings
from app.models import Category, Product, AuditLog
from app.telegram import TelegramBot, validate_admin_price_input, keyboard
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
# 2. /hideproduct Interactive Workflow Tests
# ==============================================================================

@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_hideproduct_interactive_list_and_pagination(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=10, num_hidden=2)

    # Admin 1001 runs /hideproduct
    bot.handle_update({
        "update_id": 1,
        "message": {"message_id": 10, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/hideproduct"},
    })

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "👁 Visible Products" in msg["text"]
    keyboard_rows = msg["reply_markup"]["inline_keyboard"]

    # 8 products per page + 1 pagination row + 1 navigation row = 10 rows
    assert len(keyboard_rows) == 10
    first_btn = keyboard_rows[0][0]
    assert "Visible Product 01 — 150.00 EGP" in first_btn["text"]
    assert first_btn["callback_data"].startswith("admin:hide_product:")

    # Pagination row
    page_row = keyboard_rows[8]
    assert page_row[0]["text"] == " "  # No prev on page 1
    assert page_row[1]["text"] == "1 / 2"
    assert page_row[2]["text"] == "▶️"
    assert page_row[2]["callback_data"] == "admin:hide_page:2"

    # Click Next Page -> admin:hide_page:2
    bot.handle_update({
        "update_id": 2,
        "callback_query": {
            "id": "cb_next",
            "from": {"id": 1001},
            "message": {"message_id": 10, "chat": {"id": 1001}},
            "data": "admin:hide_page:2",
        },
    })
    assert len(client.edited_messages) == 1
    p2_rows = client.edited_messages[0]["reply_markup"]["inline_keyboard"]
    # 2 remaining products + 1 pagination row + 1 navigation row = 4 rows
    assert len(p2_rows) == 4
    assert "Visible Product 09" in p2_rows[0][0]["text"]
    assert "Visible Product 10" in p2_rows[1][0]["text"]


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_hideproduct_click_hides_product_and_shows_confirmation(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=3, num_hidden=0)
    target_product = products[0]

    bot.handle_update({
        "update_id": 3,
        "callback_query": {
            "id": "cb_hide",
            "from": {"id": 1001},
            "message": {"message_id": 20, "chat": {"id": 1001}},
            "data": f"admin:hide_product:{target_product.id}",
        },
    })

    # DB verify
    db.refresh(target_product)
    assert target_product.store_visible is False

    # Message verify
    assert len(client.edited_messages) == 1
    msg = client.edited_messages[0]
    assert "🙈 Product Hidden" in msg["text"]
    assert target_product.name in msg["text"]
    assert "Customers will no longer see this product" in msg["text"]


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


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_hideproduct_stale_already_hidden_protection(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=1, num_hidden=0)
    target = products[0]

    # Mutate to hidden first (simulating another admin action)
    target.store_visible = False
    db.commit()

    bot.handle_update({
        "update_id": 5,
        "callback_query": {
            "id": "cb_stale_hide",
            "from": {"id": 1001},
            "message": {"message_id": 40, "chat": {"id": 1001}},
            "data": f"admin:hide_product:{target.id}",
        },
    })

    msg = client.edited_messages[0]
    assert "already hidden" in msg["text"]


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
# 3. /showproduct Interactive Workflow Tests
# ==============================================================================

@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_showproduct_interactive_list_and_click(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=3)
    target = [p for p in products if not p.store_visible][0]

    bot.handle_update({
        "update_id": 10,
        "message": {"message_id": 70, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/showproduct"},
    })

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "🙈 Hidden Products" in msg["text"]
    rows = msg["reply_markup"]["inline_keyboard"]
    assert len(rows) == 4  # 3 products + 1 navigation row
    assert rows[0][0]["callback_data"].startswith("admin:show_product:")

    # Click product to show
    bot.handle_update({
        "update_id": 11,
        "callback_query": {
            "id": "cb_show",
            "from": {"id": 1001},
            "message": {"message_id": 70, "chat": {"id": 1001}},
            "data": f"admin:show_product:{target.id}",
        },
    })

    db.refresh(target)
    assert target.store_visible is True
    assert "👁 Product Visible" in client.edited_messages[0]["text"]
    assert target.name in client.edited_messages[0]["text"]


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
# 4. /changeprice Interactive Workflow & Confirmation Tests
# ==============================================================================

@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_changeprice_interactive_selection_and_input_flow(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target = products[0]
    initial_price = target.customer_price

    # 1. Admin sends /changeprice
    bot.handle_update({
        "update_id": 20,
        "message": {"message_id": 100, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/changeprice"},
    })
    msg = client.sent_messages[-1]
    assert "💰 Product Prices" in msg["text"]
    rows = msg["reply_markup"]["inline_keyboard"]
    assert rows[0][0]["callback_data"] == f"admin:change_price:{target.id}"

    # 2. Admin clicks target product
    bot.handle_update({
        "update_id": 21,
        "callback_query": {
            "id": "cb_price_sel",
            "from": {"id": 1001},
            "message": {"message_id": 100, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target.id}",
        },
    })
    edit_msg = client.edited_messages[-1]
    assert "💰 Change Price" in edit_msg["text"]
    assert target.name in edit_msg["text"]
    assert "Send the new price:" in edit_msg["text"]

    # 3. Admin sends invalid price text first
    bot.handle_update({
        "update_id": 22,
        "message": {"message_id": 101, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "invalid-text"},
    })
    assert "Invalid price format" in client.sent_messages[-1]["text"]
    # DB must NOT be changed
    db.refresh(target)
    assert target.customer_price == initial_price

    # 4. Admin sends valid price: 180.00
    bot.handle_update({
        "update_id": 23,
        "message": {"message_id": 102, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "180.00"},
    })
    confirm_msg = client.sent_messages[-1]
    assert "⚠️ Confirm Price Change" in confirm_msg["text"]
    assert "Old price:\n150.00 EGP" in confirm_msg["text"]
    assert "New price:\n180.00 EGP" in confirm_msg["text"]
    assert "Are you sure?" in confirm_msg["text"]

    # Critical invariant: DB MUST NOT be changed before confirmation!
    db.refresh(target)
    assert target.customer_price == initial_price
    assert target.customer_price_override_egp is None

    # 5. Admin clicks Confirm
    bot.handle_update({
        "update_id": 24,
        "callback_query": {
            "id": "cb_price_conf",
            "from": {"id": 1001},
            "message": {"message_id": 103, "chat": {"id": 1001}},
            "data": f"admin:price_confirm:{target.id}",
        },
    })

    # DB verify mutation committed
    db.refresh(target)
    assert target.customer_price == Decimal("180.00")
    assert target.customer_price_override_egp == Decimal("180.00")

    # Final message verify
    final_msg = client.edited_messages[-1]
    assert "✅ Price Updated" in final_msg["text"]
    assert "150.00 EGP → 180.00 EGP" in final_msg["text"]


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_changeprice_cancel_discards_pending_state_without_db_change(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target = products[0]
    initial_price = target.customer_price

    # Select product
    bot.handle_update({
        "update_id": 30,
        "callback_query": {
            "id": "cb_sel",
            "from": {"id": 1001},
            "message": {"message_id": 110, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target.id}",
        },
    })
    # Type new price
    bot.handle_update({
        "update_id": 31,
        "message": {"message_id": 111, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "220"},
    })
    # Click Cancel
    bot.handle_update({
        "update_id": 32,
        "callback_query": {
            "id": "cb_cancel",
            "from": {"id": 1001},
            "message": {"message_id": 112, "chat": {"id": 1001}},
            "data": "admin:price_cancel",
        },
    })

    # Verify no DB change
    db.refresh(target)
    assert target.customer_price == initial_price
    assert target.customer_price_override_egp is None
    assert "Price change cancelled" in client.edited_messages[-1]["text"]


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_changeprice_admin_isolation(admin_bot_setup):
    """Admin B sending text must not interfere with Admin A's pending price change."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target = products[0]

    # Admin 1001 selects product
    bot.handle_update({
        "update_id": 40,
        "callback_query": {
            "id": "cb_sel_a",
            "from": {"id": 1001},
            "message": {"message_id": 120, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target.id}",
        },
    })

    # Admin 1002 (different admin) sends a number
    bot.handle_update({
        "update_id": 41,
        "message": {"message_id": 121, "chat": {"id": 1002}, "from": {"id": 1002}, "text": "300"},
    })

    # Admin 1002 gets normal store fallback, not price confirmation
    assert "SubZone Store" in client.sent_messages[-1]["text"]

    # Admin 1001 pending state remains untouched
    assert 1001 in bot._admin_states
    assert bot._admin_states[1001]["action"] == "awaiting_price_input"


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_changeprice_unprofitable_override_rejected(admin_bot_setup):
    """Attempting to set an unprofitable override is caught and safely reported."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=1, num_hidden=0)
    target = products[0]
    initial_price = target.customer_price

    # Select product
    bot.handle_update({
        "update_id": 50,
        "callback_query": {
            "id": "cb_unprof",
            "from": {"id": 1001},
            "message": {"message_id": 130, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target.id}",
        },
    })
    # Type unprofitable price (10 EGP when cost is 100 EGP)
    bot.handle_update({
        "update_id": 51,
        "message": {"message_id": 131, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "10.00"},
    })
    # Confirm
    bot.handle_update({
        "update_id": 52,
        "callback_query": {
            "id": "cb_unprof_conf",
            "from": {"id": 1001},
            "message": {"message_id": 132, "chat": {"id": 1001}},
            "data": f"admin:price_confirm:{target.id}",
        },
    })

    # DB not updated
    db.refresh(target)
    assert target.customer_price == initial_price
    assert target.customer_price_override_egp is None

    # Error message displayed
    msg = client.edited_messages[-1]
    assert "Cannot set price" in msg["text"]
    assert "unprofitable" in msg["text"]


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_changeprice_stale_product_protection(admin_bot_setup):
    """Price change confirmation fails gracefully if product is missing."""
    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=1, num_hidden=0)
    target = products[0]

    # Select product
    bot.handle_update({
        "update_id": 60,
        "callback_query": {
            "id": "cb_stale_p",
            "from": {"id": 1001},
            "message": {"message_id": 140, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target.id}",
        },
    })
    # Type new price
    bot.handle_update({
        "update_id": 61,
        "message": {"message_id": 141, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "200.00"},
    })

    # Delete product before confirmation
    db.delete(target)
    db.commit()

    # Click confirm
    bot.handle_update({
        "update_id": 62,
        "callback_query": {
            "id": "cb_stale_conf",
            "from": {"id": 1001},
            "message": {"message_id": 142, "chat": {"id": 1001}},
            "data": f"admin:price_confirm:{target.id}",
        },
    })

    msg = client.edited_messages[-1]
    assert "Product state has changed" in msg["text"]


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


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_payment_wallet_number_isolation_from_admin_price_state(admin_bot_setup, monkeypatch):
    """Critical bug regression: Entering a wallet number during checkout must NEVER be consumed as a price change."""
    from sqlalchemy import select
    from app.models import CheckoutSession

    settings, client, bot, db = admin_bot_setup
    cat, products = _create_category_and_products(db, num_visible=2, num_hidden=0)
    target_prod = products[0]
    # Ensure profitable price for checkout
    target_prod.customer_price = Decimal("200.00")
    target_prod.suggested_price = Decimal("200.00")
    db.commit()
    initial_price = target_prod.customer_price

    # Step 1: Admin 1001 opens /changeprice and selects target_prod (creating pending admin state)
    bot.handle_update({
        "update_id": 90,
        "callback_query": {
            "id": "cb_price_start",
            "from": {"id": 1001},
            "message": {"message_id": 200, "chat": {"id": 1001}},
            "data": f"admin:change_price:{target_prod.id}",
        },
    })
    assert 1001 in bot._admin_states
    assert bot._admin_states[1001]["action"] == "awaiting_price_input"

    # Step 2: Admin 1001 decides to buy a product instead -> starts checkout
    bot.handle_update({
        "update_id": 91,
        "callback_query": {
            "id": "cb_buy",
            "from": {"id": 1001},
            "message": {"message_id": 201, "chat": {"id": 1001}},
            "data": f"buy:{target_prod.id}",
        },
    })

    # The moment a customer purchase callback is received, the admin price state is popped!
    assert 1001 not in bot._admin_states

    # Step 3: Admin selects wallet method (e.g. Vodafone Cash)
    # Even if somehow state was re-injected, let's verify CheckoutSession priority
    bot._admin_states[1001] = {
        "action": "awaiting_price_input",
        "product_id": target_prod.id,
        "product_name": target_prod.name,
        "current_price": initial_price,
        "currency": "EGP",
        "chat_id": 1001,
        "message_id": 200,
        "created_at": 9999999999.0,
    }

    # Find the active checkout session created in Step 2
    session = db.scalar(
        select(CheckoutSession)
        .where(CheckoutSession.telegram_user_id == 1001, CheckoutSession.state == "ACTIVE")
        .order_by(CheckoutSession.created_at.desc())
    )
    assert session is not None

    bot.handle_update({
        "update_id": 92,
        "callback_query": {
            "id": "cb_wallet_sel",
            "from": {"id": 1001},
            "message": {"message_id": 202, "chat": {"id": 1001}},
            "data": f"wallet:{session.id}:vf_cash",
        },
    })

    # Step 4: Mock payment provider and user sends 11-digit wallet number
    from app.providers.base import PaymentCreateResult
    monkeypatch.setattr(
        "app.providers.payment_gateway.Sha7nawyPaymentProvider.create_payment",
        lambda *args, **kwargs: PaymentCreateResult(
            transaction_id="TX_DIAG_123",
            reference="REF_123",
            status="pending",
            amount=initial_price,
            message="Payment request created successfully",
            raw={},
        )
    )

    bot.handle_update({
        "update_id": 93,
        "message": {"message_id": 203, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "01003019281"},
    })

    # Step 5: VERIFY that payment request was created and NOT a price change confirmation
    last_msg = client.sent_messages[-1]
    assert "💳 Payment Request Created" in last_msg["text"]
    assert "01003019281" in last_msg["text"]
    assert "⚠️ Confirm Price Change" not in last_msg["text"]

    # Product price in database must NOT be changed!
    db.refresh(target_prod)
    assert target_prod.customer_price == initial_price
    assert target_prod.customer_price_override_egp is None

    # Admin state must be completely cleared
    assert 1001 not in bot._admin_states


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
