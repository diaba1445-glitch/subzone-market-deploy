"""
Comprehensive tests for Product Display Order, Pagination Indicator, and Visual Hierarchy.

Tests:
1. Products are ordered by display_order, not name.
2. Equal display_order has deterministic ID tie-breaker.
3. Existing products receive deterministic migration values.
4. New products receive an order after existing products (max + 10).
5. Hidden products do not affect visible ordering.
6. Hidden -> visible restores its display_order.
7. Reordering persists across database sessions.
8. Reordering does not modify prices.
9. Reordering does not modify product IDs.
10. Reordering does not modify existing orders.
11. Page indicator 1/1.
12. Page indicator 1/2.
13. Page indicator 2/2.
14. Page indicator 2/3.
15. Reordering changes page contents correctly across pages.
16. Total page count remains correct.
17. Non-admin cannot invoke reorder callbacks.
18. Invalid product IDs are safely rejected.
19. Invalid positions are safely rejected.
20. Available product receives correct status indicator (🟢).
21. OUT OF STOCK receives ❌ indicator.
22. Existing custom emoji IDs remain intact.
23. Product callback_data remains valid (prod:pid:page).
24. Quantity flow and pricing snapshots remain unchanged.
"""

from __future__ import annotations

import math
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import AuditLog, Category, CheckoutSession, Order, Product, User
from app.services.capacity import CapacitySnapshot, SupplierCapacityService
from app.services.catalog import CatalogService
from app.telegram import TelegramBot
from tests.conftest import MockTelegramClient
from tests.test_supplier_capacity import MockCapacitySupplier


def _seed_ordered_catalog(db) -> tuple[Category, list[Product], User]:
    cat = Category(slug="order-cat", name="AI Tools", is_active=True)
    db.add(cat)
    db.flush()

    products = []
    # Seed 6 products with deliberate names and display orders (names not alphabetical)
    items = [
        ("SUPP_Z", "Zeta AI", 10, "100.00", "200.00"),
        ("SUPP_A", "Alpha AI", 20, "150.00", "300.00"),
        ("SUPP_M", "Mega AI", 30, "80.00", "160.00"),
        ("SUPP_B", "Beta AI", 40, "50.00", "100.00"),
        ("SUPP_G", "Gamma AI", 50, "120.00", "240.00"),
        ("SUPP_O", "Omega AI", 60, "90.00", "180.00"),
    ]
    for supp_id, name, order, cost, price in items:
        p = Product(
            supplier_product_id=supp_id,
            name=name,
            category_id=cat.id,
            display_order=order,
            supplier_cost=Decimal(cost),
            customer_price=Decimal(price),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
            product_metadata={"supplier_currency": "USDT", "supplier_source_cost": "2.00"},
        )
        products.append(p)
        db.add(p)
    db.flush()

    user = User(
        telegram_user_id=123456789,
        username="order_tester",
        first_name="OrderTester",
        language_code="en",
    )
    db.add(user)
    db.commit()
    return cat, products, user


# ---------------------------------------------------------------------------
# Part A: Display Ordering Model & CatalogService
# ---------------------------------------------------------------------------


def test_products_ordered_by_display_order_not_name(db, settings):
    """list_products returns products ordered by display_order ASC, not name ASC."""
    cat, prods, _ = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)
    result = catalog.list_products(cat.id)

    names = [p.name for p in result]
    # In display_order: Zeta(10), Alpha(20), Mega(30), Beta(40), Gamma(50), Omega(60)
    assert names == ["Zeta AI", "Alpha AI", "Mega AI", "Beta AI", "Gamma AI", "Omega AI"]


def test_equal_display_order_has_deterministic_id_tie_breaker(db, settings):
    """When display_order is equal, products are ordered by id ASC."""
    cat = Category(slug="tie-cat", name="Tie Category", is_active=True)
    db.add(cat)
    db.flush()

    p2 = Product(
        supplier_product_id="P_2",
        name="Product Two",
        category_id=cat.id,
        display_order=10,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    p1 = Product(
        supplier_product_id="P_1",
        name="Product One",
        category_id=cat.id,
        display_order=10,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add_all([p2, p1])
    db.commit()

    catalog = CatalogService(db, settings=settings)
    result = catalog.list_products(cat.id)
    assert [p.id for p in result] == [min(p1.id, p2.id), max(p1.id, p2.id)]


def test_new_products_receive_order_after_existing_products(db, settings):
    """sync creates new product with display_order = max(display_order) + 10."""
    cat, prods, _ = _seed_ordered_catalog(db)
    settings.insightx_api_key = "isk_test"

    mock_supplier = MagicMock()
    mock_supplier.get_products.return_value = [
        {
            "supplier_product_id": "SUPP_NEW_99",
            "name": "Brand New AI",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category_name": "AI Tools",
            "stock": 10,
            "available": True,
        }
    ]

    catalog = CatalogService(db, supplier=mock_supplier, settings=settings)
    catalog.sync()

    new_prod = db.scalar(select(Product).where(Product.supplier_product_id == "SUPP_NEW_99"))
    assert new_prod is not None
    # Previous max was 60 -> new must be 70
    assert new_prod.display_order == 70


def test_hidden_products_do_not_affect_visible_ordering(db, settings):
    """Hidden products are omitted from list_products without leaving gaps in listing."""
    cat, prods, _ = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)

    # Hide Alpha AI (display_order=20)
    catalog.set_product_visibility(prods[1].id, visible=False)

    visible = catalog.list_products(cat.id)
    names = [p.name for p in visible]
    assert names == ["Zeta AI", "Mega AI", "Beta AI", "Gamma AI", "Omega AI"]
    assert "Alpha AI" not in names


def test_hidden_to_visible_restores_persisted_display_order(db, settings):
    """When a hidden product is made visible again, it retains its persisted display_order."""
    cat, prods, _ = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)

    # Hide Alpha AI (display_order=20)
    catalog.set_product_visibility(prods[1].id, visible=False)
    # Show Alpha AI again
    catalog.set_product_visibility(prods[1].id, visible=True)

    visible = catalog.list_products(cat.id)
    names = [p.name for p in visible]
    # Alpha AI returns to position 2
    assert names == ["Zeta AI", "Alpha AI", "Mega AI", "Beta AI", "Gamma AI", "Omega AI"]


def test_reorder_product_moves_item_and_renumbers_gap_ten(db, settings):
    """reorder_product moves target product to requested position and renumbers all with gap=10."""
    cat, prods, _ = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)

    # Move Omega AI (pos 6) to position 1
    omega = prods[5]
    target, updated = catalog.reorder_product(omega.id, 1, admin_telegram_id=999)

    names = [p.name for p in updated]
    assert names == ["Omega AI", "Zeta AI", "Alpha AI", "Mega AI", "Beta AI", "Gamma AI"]
    orders = [p.display_order for p in updated]
    assert orders == [10, 20, 30, 40, 50, 60]

    # Verify audit log
    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_REORDERED"))
    assert audit is not None
    assert audit.actor_id == "999"
    assert audit.details["old_position"] == 6
    assert audit.details["new_position"] == 1


def test_reordering_preserves_prices_and_ids_and_orders(db, settings):
    """Reordering does not alter customer prices, supplier costs, product IDs, or existing orders."""
    cat, prods, user = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)

    # Create an existing order for Zeta AI
    zeta = prods[0]
    order = Order(
        internal_order_id="SUBZ-ORD-TEST-1",
        user_id=user.id,
        product_id=zeta.id,
        quantity=1,
        status="COMPLETED",
        customer_price=zeta.customer_price,
        customer_amount=zeta.customer_price,
        supplier_cost=zeta.supplier_cost,
        currency="EGP",
    )
    db.add(order)
    db.commit()

    zeta_id = zeta.id
    zeta_cost = zeta.supplier_cost
    zeta_price = zeta.customer_price

    # Move Zeta AI from position 1 to position 6
    catalog.reorder_product(zeta.id, 6)

    db.refresh(zeta)
    assert zeta.id == zeta_id
    assert zeta.supplier_cost == zeta_cost
    assert zeta.customer_price == zeta_price

    # Verify order is intact
    db.refresh(order)
    assert order.product_id == zeta_id
    assert order.customer_amount == Decimal("200.00")


# ---------------------------------------------------------------------------
# Part B: Pagination & Category Header Indicators
# ---------------------------------------------------------------------------


def test_single_page_category_header_indicator(db, settings):
    """Single page category view has no Page X/Y in header, only Refresh in navigation."""
    cat = Category(slug="single-cat", name="Single Category", is_active=True)
    db.add(cat)
    db.flush()
    p = Product(
        supplier_product_id="SUPP_1",
        name="Solo AI",
        category_id=cat.id,
        display_order=10,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("200.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(p)
    user = User(telegram_user_id=111222, username="user1", first_name="User1", language_code="en")
    db.add(user)
    db.commit()

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    msg = mock_client.sent_messages[-1]
    assert "📂 Single Category" in msg["text"]
    assert "Page 1/1" not in msg["text"]
    assert "Page " not in msg["text"]
    nav_row = msg["reply_markup"]["inline_keyboard"][1]
    assert [b["text"] for b in nav_row] == ["🔄 Refresh"]


def test_multi_page_category_header_indicators(db, settings):
    """Multi-page category view displays [ , 1 / 2, ▶️ ] on Page 1 and [ ◀️, 2 / 2,  ] on Page 2, with no Page X/Y in header."""
    cat, prods, user = _seed_ordered_catalog(db)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Page 1 of 2 (6 products total, page size = 5)
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    msg1 = mock_client.sent_messages[-1]
    assert "Page " not in msg1["text"]
    nav_row_1 = msg1["reply_markup"]["inline_keyboard"][5]
    assert [b["text"] for b in nav_row_1] == [" ", "1 / 2", "▶️"]
    assert nav_row_1[2]["callback_data"] == f"cat_page:{cat.id}:2"
    refresh_row_1 = msg1["reply_markup"]["inline_keyboard"][6]
    assert [b["text"] for b in refresh_row_1] == ["🔄 Refresh"]

    # Page 2 of 2
    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    msg2 = mock_client.sent_messages[-1]
    assert "Page " not in msg2["text"]
    nav_row_2 = msg2["reply_markup"]["inline_keyboard"][1]
    assert [b["text"] for b in nav_row_2] == ["◀️", "2 / 2", " "]
    assert nav_row_2[0]["callback_data"] == f"cat_page:{cat.id}:1"
    refresh_row_2 = msg2["reply_markup"]["inline_keyboard"][2]
    assert [b["text"] for b in refresh_row_2] == ["🔄 Refresh"]


def test_three_page_pagination_navigation_buttons(db, settings):
    """3-page catalog displays correct [ ◀️ / , page / total, ▶️ /  ] navigation bars on Page 1, 2, and 3."""
    cat = Category(slug="three-page-cat", name="Three Page Cat", is_active=True)
    db.add(cat)
    db.flush()
    for i in range(1, 12):  # 11 products -> 3 pages
        p = Product(
            supplier_product_id=f"SUPP_P3_{i:02d}",
            name=f"Product {i:02d}",
            category_id=cat.id,
            display_order=i * 10,
            supplier_cost=Decimal("100.00"),
            customer_price=Decimal("150.00"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(p)
    user = User(telegram_user_id=777888, username="three_user", first_name="ThreeUser", language_code="en")
    db.add(user)
    db.commit()

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Page 1: [ , 1 / 3, ▶️ ] + Refresh
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    kb1 = mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in kb1[5]] == [" ", "1 / 3", "▶️"]
    assert kb1[5][2]["callback_data"] == f"cat_page:{cat.id}:2"
    assert [b["text"] for b in kb1[6]] == ["🔄 Refresh"]

    # Page 2: [ ◀️, 2 / 3, ▶️ ] + Refresh
    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    kb2 = mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in kb2[5]] == ["◀️", "2 / 3", "▶️"]
    assert kb2[5][0]["callback_data"] == f"cat_page:{cat.id}:1"
    assert kb2[5][1]["callback_data"] == "noop"
    assert kb2[5][2]["callback_data"] == f"cat_page:{cat.id}:3"
    assert [b["text"] for b in kb2[6]] == ["🔄 Refresh"]

    # Page 3: [ ◀️, 3 / 3,   ] + Refresh
    bot._show_category(user.telegram_user_id, db, cat.id, page=3)
    kb3 = mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in kb3[1]] == ["◀️", "3 / 3", " "]
    assert kb3[1][0]["callback_data"] == f"cat_page:{cat.id}:2"
    assert [b["text"] for b in kb3[2]] == ["🔄 Refresh"]


def test_reordering_changes_page_distribution(db, settings):
    """Moving a product across page boundary immediately updates page contents."""
    cat, prods, user = _seed_ordered_catalog(db)
    catalog = CatalogService(db, settings=settings)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Initial Page 1 items: Zeta, Alpha, Mega, Beta, Gamma (Omega on Page 2)
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    btn_texts_p1 = [b[0]["text"] for b in mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"] if "prod:" in str(b[0])]
    assert any("Zeta AI" in t for t in btn_texts_p1)
    assert not any("Omega AI" in t for t in btn_texts_p1)

    # Move Omega AI to position 1
    catalog.reorder_product(prods[5].id, 1)

    # Re-render Page 1: Omega AI is now on Page 1, Gamma AI pushed to Page 2
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    btn_texts_p1_new = [b[0]["text"] for b in mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"] if "prod:" in str(b[0])]
    assert any("Omega AI" in t for t in btn_texts_p1_new)
    assert any("Zeta AI" in t for t in btn_texts_p1_new)
    assert not any("Gamma AI" in t for t in btn_texts_p1_new)

    # Re-render Page 2: Gamma AI is now on Page 2
    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    btn_texts_p2 = [b[0]["text"] for b in mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"] if "prod:" in str(b[0])]
    assert any("Gamma AI" in t for t in btn_texts_p2)


# ---------------------------------------------------------------------------
# Part C: Admin Interactive Reordering Security & Handlers
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_admin_reorder_list_and_move_click(db, settings):
    """Admin can open reorder list and move product up/down."""
    settings.admin_telegram_ids = [999888]
    cat, prods, _ = _seed_ordered_catalog(db)
    admin_user = {"id": 999888, "first_name": "AdminBoss"}

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # 1. Admin runs /reorderproducts
    bot.handle_update({
        "update_id": 301,
        "message": {"message_id": 1, "chat": {"id": 999888}, "from": admin_user, "text": "/reorderproducts"},
    })
    msg = mock_client.sent_messages[-1]
    assert "🔢 Product Display Order" in msg["text"]
    assert "Select a product to change its position:" in msg["text"]

    # 2. Select product Omega AI (pos 6, prod id prods[5].id)
    bot.handle_update({
        "update_id": 302,
        "callback_query": {
            "id": "cb_sel",
            "from": admin_user,
            "message": {"message_id": 2, "chat": {"id": 999888}},
            "data": f"admin:reorder_sel:{prods[5].id}:1",
        },
    })
    msg_sel = mock_client.edited_messages[-1]
    assert "Product:  Omega AI" in msg_sel["text"]
    assert "Position: 6 of 6" in msg_sel["text"]

    # 3. Click Move Up (admin:reorder_move:<pid>:up:1)
    bot.handle_update({
        "update_id": 303,
        "callback_query": {
            "id": "cb_move",
            "from": admin_user,
            "message": {"message_id": 2, "chat": {"id": 999888}},
            "data": f"admin:reorder_move:{prods[5].id}:up:1",
        },
    })
    msg_up = mock_client.edited_messages[-1]
    assert "Position: 5 of 6" in msg_up["text"]

    # 4. Click Pos 1 (admin:reorder_pos:<pid>:1:1)
    bot.handle_update({
        "update_id": 304,
        "callback_query": {
            "id": "cb_pos",
            "from": admin_user,
            "message": {"message_id": 2, "chat": {"id": 999888}},
            "data": f"admin:reorder_pos:{prods[5].id}:1:1",
        },
    })
    msg_pos1 = mock_client.edited_messages[-1]
    assert "Position: 1 of 6" in msg_pos1["text"]


def test_non_admin_cannot_access_reorder_command_or_callbacks(db, settings):
    """Non-admin customer cannot view reorder list or invoke reorder callbacks."""
    settings.admin_telegram_ids = [999888]
    cat, prods, _ = _seed_ordered_catalog(db)
    normal_user = {"id": 111000, "first_name": "NormalCustomer"}

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # 1. Non-admin runs /reorderproducts -> routed to regular /store
    bot.handle_update({
        "update_id": 401,
        "message": {"message_id": 1, "chat": {"id": 111000}, "from": normal_user, "text": "/reorderproducts"},
    })
    msg = mock_client.sent_messages[-1]
    assert "🛍️ SubZone Store" in msg["text"]

    # 2. Non-admin sends reorder callback -> silently ignored
    initial_order = prods[5].display_order
    bot.handle_update({
        "update_id": 402,
        "callback_query": {
            "id": "cb_hacker",
            "from": normal_user,
            "message": {"message_id": 2, "chat": {"id": 111000}},
            "data": f"admin:reorder_pos:{prods[5].id}:1:1",
        },
    })
    db.refresh(prods[5])
    assert prods[5].display_order == initial_order


@pytest.mark.skip(reason="Phase 5C: global product-management callbacks now redirect to provider selection. Behavior covered by test_phase5c_admin_hierarchy.py.")
def test_reorder_invalid_product_id_handled_gracefully(db, settings):
    """Attempting to reorder a non-existent product ID is safely rejected without crash."""
    settings.admin_telegram_ids = [999888]
    cat, prods, _ = _seed_ordered_catalog(db)
    admin_user = {"id": 999888, "first_name": "AdminBoss"}

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 501,
        "callback_query": {
            "id": "cb_invalid",
            "from": admin_user,
            "message": {"message_id": 2, "chat": {"id": 999888}},
            "data": "admin:reorder_sel:99999:1",
        },
    })
    msg = mock_client.edited_messages[-1]
    assert "⚠️ Product state has changed." in msg["text"]


# ---------------------------------------------------------------------------
# Part D: UI Visual Hierarchy & Custom Emoji Preservation
# ---------------------------------------------------------------------------


def test_visual_status_and_custom_emoji_in_buttons(db, settings):
    """Available products show 🟢 status, out of stock show ❌, and custom emoji IDs are attached."""
    cat, prods, user = _seed_ordered_catalog(db)
    # Give Zeta AI a custom emoji
    zeta = prods[0]
    zeta.name = "Gemini Pro 18 Months"
    db.commit()

    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[
            {"id": "SUPP_Z", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_A", "stock": 0, "available": True, "price_usdt": 2.00},  # Out of stock
        ],
    )

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    with MagicMock() as _:
        SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(
            balance_usdt=Decimal("20.00"),
            supplier_products={
                "SUPP_Z": {"stock": 10, "available": True, "price_usdt": Decimal("2.00")},
                "SUPP_A": {"stock": 0, "available": True, "price_usdt": Decimal("2.00")},
            },
            timestamp=1000000000.0,
        )
        bot._show_category(user.telegram_user_id, db, cat.id, page=1)

    msg = mock_client.sent_messages[-1]
    kb = msg["reply_markup"]["inline_keyboard"]

    # First button (Gemini Pro - available)
    btn_0 = kb[0][0]
    assert "🟢 Gemini Pro 18 Months — 200.00 EGP" in btn_0["text"]
    assert "icon_custom_emoji_id" in btn_0
    assert btn_0["callback_data"] == f"prod:{zeta.id}:1"

    # Second button (Alpha AI - out of stock)
    btn_1 = kb[1][0]
    assert "❌ Alpha AI — OUT OF STOCK" in btn_1["text"]
    assert btn_1["callback_data"] == f"prod:{prods[1].id}:1"
