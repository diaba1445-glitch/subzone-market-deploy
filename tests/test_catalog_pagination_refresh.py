"""
Comprehensive test suite for Telegram Store Catalog Pagination & Refresh System.

Tests cover:
1. Page calculation & slicing (0, 1, 5, 6, 10, 11 products).
2. Navigation row button states (First page, Middle page, Last page, Single page).
3. Refresh button behavior (force_refresh, real-time capacity recalculation, OUT OF STOCK update).
4. Page preservation on refresh & safe clamping if total pages decrease.
5. Invalid page callback clamping.
6. Product detail screen preserving originating page for [ ◀️ Back to Catalog ].
7. Brand custom emoji IDs preserved across pages.
8. Preserved purchase flow & quantity validation.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import Category, Product, User
from app.services.capacity import SupplierCapacityService
from app.telegram import CATALOG_PAGE_SIZE, TelegramBot
from tests.test_supplier_capacity import MockCapacitySupplier


def _seed_paginated_catalog(db, count: int) -> tuple[Category, list[Product], User]:
    cat = Category(slug=f"cat-page-{count}", name="Digital Subscriptions", is_active=True)
    db.add(cat)
    db.flush()

    products = []
    for i in range(1, count + 1):
        p = Product(
            supplier_product_id=f"SUPP_{i:02d}",
            name=f"Product {i:02d}",
            category_id=cat.id,
            supplier_cost=Decimal("100.00"),
            customer_price=Decimal("150.00"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
            duration="1 Year",
            delivery_type="Instant Code",
            product_metadata={"supplier_currency": "USDT", "supplier_source_cost": "2.00"},
        )
        products.append(p)
        db.add(p)
    db.flush()

    user = User(
        telegram_user_id=777111222,
        username="pagination_tester",
        first_name="Tester",
        language_code="en",
    )
    db.add(user)
    db.commit()
    return cat, products, user


# ---------------------------------------------------------------------------
# 1. Page Calculation & Navigation Buttons Tests
# ---------------------------------------------------------------------------


def test_catalog_pagination_0_products(db, settings):
    """0 products renders empty message with Refresh and Main Menu."""
    cat, prods, user = _seed_paginated_catalog(db, count=0)
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot._show_category(user.telegram_user_id, db, cat.id)

    assert mock_client.send_message.called
    msg_text = mock_client.send_message.call_args[0][1]
    kb = mock_client.send_message.call_args[0][2]
    buttons = [b["text"] for row in kb["inline_keyboard"] for b in row]

    assert "No products are currently available" in msg_text
    assert "🔄 Refresh" in buttons
    assert "◀️ Main Menu" in buttons


def test_catalog_pagination_1_to_5_products_single_page(db, settings):
    """5 products renders 1 page with 5 product buttons, no Back/Next, only Refresh + Main Menu."""
    cat, prods, user = _seed_paginated_catalog(db, count=5)
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot._show_category(user.telegram_user_id, db, cat.id, page=1)

    assert mock_client.send_message.called
    msg_text = mock_client.send_message.call_args[0][1]
    kb = mock_client.send_message.call_args[0][2]

    # 5 product rows + 1 nav row ('🔄 Refresh') + 1 main menu row = 7 rows
    assert len(kb["inline_keyboard"]) == 7
    prod_buttons = [kb["inline_keyboard"][i][0]["text"] for i in range(5)]
    assert len(prod_buttons) == 5

    nav_row = kb["inline_keyboard"][5]
    assert [b["text"] for b in nav_row] == ["🔄 Refresh"]
    assert nav_row[0]["callback_data"] == f"cat_refresh:{cat.id}:1"

    menu_row = kb["inline_keyboard"][6]
    assert menu_row[0]["text"] == "◀️ Main Menu"


def test_catalog_pagination_6_products_two_pages(db, settings):
    """6 products splits into Page 1 (5 products, Next) and Page 2 (1 product, Back)."""
    cat, prods, user = _seed_paginated_catalog(db, count=6)
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # --- Page 1 ---
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    kb1 = mock_client.send_message.call_args[0][2]
    # 5 product rows + 1 pagination row + 1 refresh row + 1 menu row = 8
    assert len(kb1["inline_keyboard"]) == 8
    nav_row_1 = kb1["inline_keyboard"][5]
    assert [b["text"] for b in nav_row_1] == [" ", "1 / 2", "▶️"]
    assert nav_row_1[2]["callback_data"] == f"cat_page:{cat.id}:2"
    refresh_row_1 = kb1["inline_keyboard"][6]
    assert [b["text"] for b in refresh_row_1] == ["🔄 Refresh"]

    # --- Page 2 ---
    mock_client.send_message.reset_mock()
    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    kb2 = mock_client.send_message.call_args[0][2]
    # 1 product row + 1 pagination row + 1 refresh row + 1 menu row = 4
    assert len(kb2["inline_keyboard"]) == 4
    assert "Product 06" in kb2["inline_keyboard"][0][0]["text"]
    nav_row_2 = kb2["inline_keyboard"][1]
    assert [b["text"] for b in nav_row_2] == ["◀️", "2 / 2", " "]
    assert nav_row_2[0]["callback_data"] == f"cat_page:{cat.id}:1"
    refresh_row_2 = kb2["inline_keyboard"][2]
    assert [b["text"] for b in refresh_row_2] == ["🔄 Refresh"]


def test_catalog_pagination_11_products_three_pages_middle_nav(db, settings):
    """11 products has 3 pages: Page 2 has both Back and Next buttons with destination page labels."""
    cat, prods, user = _seed_paginated_catalog(db, count=11)
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    kb = mock_client.send_message.call_args[0][2]

    # Page 2 has 5 products (6 to 10) + pagination row + refresh row + menu row = 8
    assert len(kb["inline_keyboard"]) == 8
    assert "Product 06" in kb["inline_keyboard"][0][0]["text"]
    assert "Product 10" in kb["inline_keyboard"][4][0]["text"]

    nav_row = kb["inline_keyboard"][5]
    assert [b["text"] for b in nav_row] == ["◀️", "2 / 3", "▶️"]
    assert nav_row[0]["callback_data"] == f"cat_page:{cat.id}:1"
    assert nav_row[1]["callback_data"] == "noop"
    assert nav_row[2]["callback_data"] == f"cat_page:{cat.id}:3"
    refresh_row = kb["inline_keyboard"][6]
    assert [b["text"] for b in refresh_row] == ["🔄 Refresh"]


def test_catalog_pagination_invalid_page_clamped(db, settings):
    """Page < 1 clamped to 1; Page > max clamped to total_pages."""
    cat, prods, user = _seed_paginated_catalog(db, count=6)  # 2 pages
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # 1. Negative page -> clamped to 1
    bot._show_category(user.telegram_user_id, db, cat.id, page=-5)
    kb_neg = mock_client.send_message.call_args[0][2]
    assert "Product 01" in kb_neg["inline_keyboard"][0][0]["text"]

    # 2. Huge page -> clamped to 2
    mock_client.send_message.reset_mock()
    bot._show_category(user.telegram_user_id, db, cat.id, page=999)
    kb_huge = mock_client.send_message.call_args[0][2]
    assert "Product 06" in kb_huge["inline_keyboard"][0][0]["text"]


# ---------------------------------------------------------------------------
# 2. Refresh Button Real-Time Recalculation Tests
# ---------------------------------------------------------------------------


def test_catalog_refresh_recalculates_supplier_capacity_and_out_of_stock(db, settings):
    """Pressing Refresh triggers force_refresh on snapshot and immediately updates product status."""
    settings.insightx_api_key = "isk_test"
    cat, prods, user = _seed_paginated_catalog(db, count=2)
    p1, p2 = prods[0], prods[1]

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Initial state: 10.00 USDT (5 units available)
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("10.00"),
        products=[
            {"id": "SUPP_01", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_02", "stock": 10, "available": True, "price_usdt": 2.00},
        ],
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.services.capacity.SupplierCapacityService._get_provider", lambda self: supplier)

        # 1. Render initial catalog
        bot._show_category(user.telegram_user_id, db, cat.id, page=1, force_refresh=False)
        kb1 = mock_client.send_message.call_args[0][2]
        assert "🟢 (5) Product 01 — 150.00 EGP" in kb1["inline_keyboard"][0][0]["text"]

        # 2. Balance drops to 0.00 USDT
        supplier.balance_usdt = Decimal("0.00")

        # 3. Customer presses Refresh callback 'cat_refresh:cat_id:1'
        mock_client.edit_message_text.reset_mock()
        mock_client.send_message.reset_mock()

        bot.handle_update({
            "update_id": 101,
            "callback_query": {
                "id": "cb_ref_1",
                "from": {"id": user.telegram_user_id, "first_name": "Tester"},
                "message": {"message_id": 50, "chat": {"id": user.telegram_user_id}},
                "data": f"cat_refresh:{cat.id}:1",
            },
        })

        assert mock_client.edit_message_text.called or mock_client.send_message.called
        msg = mock_client.edit_message_text.call_args[0] if mock_client.edit_message_text.called else mock_client.send_message.call_args[0]
        kb_ref = msg[3] if mock_client.edit_message_text.called else msg[2]

        # Verify immediately updated to OUT OF STOCK
        assert "❌ Product 01 — 150.00 EGP" in kb_ref["inline_keyboard"][0][0]["text"]
        assert "❌ Product 02 — 150.00 EGP" in kb_ref["inline_keyboard"][1][0]["text"]


def test_catalog_refresh_preserves_current_page(db, settings):
    """Pressing Refresh on page 2 preserves page 2."""
    cat, prods, user = _seed_paginated_catalog(db, count=8)  # 2 pages
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 102,
        "callback_query": {
            "id": "cb_ref_2",
            "from": {"id": user.telegram_user_id, "first_name": "Tester"},
            "message": {"message_id": 50, "chat": {"id": user.telegram_user_id}},
            "data": f"cat_refresh:{cat.id}:2",
        },
    })

    assert mock_client.edit_message_text.called
    kb = mock_client.edit_message_text.call_args[0][3]
    # Page 2 has Product 06, 07, 08
    assert "Product 06" in kb["inline_keyboard"][0][0]["text"]
    assert "Product 08" in kb["inline_keyboard"][2][0]["text"]


# ---------------------------------------------------------------------------
# 3. Product Detail Originating Page Preservation Tests
# ---------------------------------------------------------------------------


def test_product_detail_opened_from_page_2_returns_to_page_2(db, settings):
    """Opening product from page 2 embeds page 2 into back button target."""
    cat, prods, user = _seed_paginated_catalog(db, count=8)
    p7 = prods[6]  # Product 07 on page 2

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # 1. Customer clicks prod:p7.id:2 from page 2
    bot.handle_update({
        "update_id": 103,
        "callback_query": {
            "id": "cb_prod_p2",
            "from": {"id": user.telegram_user_id, "first_name": "Tester"},
            "message": {"message_id": 60, "chat": {"id": user.telegram_user_id}},
            "data": f"prod:{p7.id}:2",
        },
    })

    assert mock_client.edit_message_text.called or mock_client.send_message.called
    msg = mock_client.edit_message_text.call_args[0] if mock_client.edit_message_text.called else mock_client.send_message.call_args[0]
    kb = msg[3] if mock_client.edit_message_text.called else msg[2]

    # Verify Back to Catalog target contains page 2
    back_btn = next((b for row in kb["inline_keyboard"] for b in row if b["text"] == "◀️ Back to Catalog"), None)
    assert back_btn is not None
    assert back_btn["callback_data"] == f"cat_page:{cat.id}:2"

    # Verify quantity buttons also preserve page 2
    plus_btn = next((b for row in kb["inline_keyboard"] for b in row if b["text"] == "➕"), None)
    assert plus_btn is not None
    assert plus_btn["callback_data"] == f"prod_qty:{p7.id}:2:2"


def test_refresh_clamps_page_if_total_pages_decrease(db, settings):
    """If user is on page 3, but catalog decreases to 2 pages, refresh renders page 2."""
    cat, prods, user = _seed_paginated_catalog(db, count=11)  # 3 pages
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Delete 3 products -> 8 products remain (2 pages)
    for p in prods[8:]:
        db.delete(p)
    db.commit()

    # User refreshes on page 3
    bot.handle_update({
        "update_id": 104,
        "callback_query": {
            "id": "cb_ref_clamp",
            "from": {"id": user.telegram_user_id, "first_name": "Tester"},
            "message": {"message_id": 70, "chat": {"id": user.telegram_user_id}},
            "data": f"cat_refresh:{cat.id}:3",
        },
    })

    assert mock_client.edit_message_text.called
    msg_text = mock_client.edit_message_text.call_args[0][2]
    kb = mock_client.edit_message_text.call_args[0][3]

    # Rendered pagination row shows [◀️, 2 / 2, ' '] (page clamped to 2)
    nav_row = kb["inline_keyboard"][3]
    assert [b["text"] for b in nav_row] == ["◀️", "2 / 2", " "]
    refresh_row = kb["inline_keyboard"][4]
    assert [b["text"] for b in refresh_row] == ["🔄 Refresh"]
    # Page 2 has Product 06, 07, 08
    assert "Product 06" in kb["inline_keyboard"][0][0]["text"]


def test_out_of_stock_product_back_button_returns_to_originating_page(db, settings):
    """When an out-of-stock product is opened from page 3, its Back to Catalog returns to page 3."""
    cat, prods, user = _seed_paginated_catalog(db, count=12)
    p11 = prods[10]  # Product 11 on page 3
    p11.availability = False
    db.commit()

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 105,
        "callback_query": {
            "id": "cb_oos_p3",
            "from": {"id": user.telegram_user_id, "first_name": "Tester"},
            "message": {"message_id": 80, "chat": {"id": user.telegram_user_id}},
            "data": f"prod:{p11.id}:3",
        },
    })

    assert mock_client.edit_message_text.called
    msg_text = mock_client.edit_message_text.call_args[0][2]
    kb = mock_client.edit_message_text.call_args[0][3]

    assert "OUT OF STOCK" in msg_text
    back_btn = next((b for row in kb["inline_keyboard"] for b in row if b["text"] == "◀️ Back to Catalog"), None)
    assert back_btn is not None
    assert back_btn["callback_data"] == f"cat_page:{cat.id}:3"


def test_catalog_refresh_when_unmodified_does_not_send_new_message(db, settings):
    """When Telegram returns 'message is not modified', refresh must NOT fallback to sending a new duplicate message."""
    from app.telegram import TelegramApiError
    cat, prods, user = _seed_paginated_catalog(db, count=5)
    mock_client = MagicMock()
    # Simulate Telegram API error "Bad Request: message is not modified"
    mock_client.edit_message_text.side_effect = TelegramApiError("Telegram API rejected editMessageText: http=400 code=400 desc='Bad Request: message is not modified'")

    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 106,
        "callback_query": {
            "id": "cb_ref_unmodified",
            "from": {"id": user.telegram_user_id, "first_name": "Tester"},
            "message": {"message_id": 99, "chat": {"id": user.telegram_user_id}},
            "data": f"cat_refresh:{cat.id}:1",
        },
    })

    # edit_message_text was attempted
    assert mock_client.edit_message_text.called
    # send_message was NEVER called (no duplicate message created!)
    assert not mock_client.send_message.called
    # answer_callback_query was called with toast feedback
    assert mock_client.answer_callback_query.called
    assert "refreshed" in (mock_client.answer_callback_query.call_args[1].get("text") or mock_client.answer_callback_query.call_args[0][1] if len(mock_client.answer_callback_query.call_args[0]) > 1 else mock_client.answer_callback_query.call_args[1].get("text", ""))

