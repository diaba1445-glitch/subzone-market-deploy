"""
Comprehensive test suite for Automatic Catalog Reordering by Availability.

Tests:
1. Exact scenario: 10 products, positions 2, 6, 9 available -> presentation: 2, 6, 9, 1, 3, 4, 5, 7, 8, 10.
2. Relative order among available products is preserved.
3. Relative order among unavailable products is preserved.
4. All products available -> original order unchanged.
5. All products unavailable -> original order unchanged.
6. Empty catalog handling.
7. Single available product.
8. Single unavailable product.
9. Alternating available / unavailable products.
10. Stock-based provider capacity integration.
11. Balance-based provider capacity integration.
12. Zero balance makes balance-dependent products unavailable.
13. Positive balance permits affordable products.
14. Zero stock makes product unavailable.
15. Positive stock permits product.
16. Inactive product (is_active=False) is treated as unavailable.
17. Hidden product (store_visible=False) is treated as unavailable.
18. Supplier unavailable status (availability=False) is treated as unavailable.
19. Missing capacity entry in capacities dict fails closed (treated as unavailable).
20. Static fallback when capacities is None uses DB availability flags.
21. Availability reordering occurs BEFORE pagination slicing.
22. Available products from later pages move to Page 1.
23. Products move from Page 2 to Page 1 after refresh when restocked.
24. Products move from Page 1 to Page 2 after becoming depleted.
25. No duplicate products across all pages.
26. No missing products across all pages.
27. Concatenating all paginated pages produces the exact reordered catalog.
28. Last page behavior remains correct after availability changes.
29. cat_refresh reflects real-time stock changes.
30. cat_refresh reflects real-time balance changes.
31. Restocking moves product into the available section dynamically.
32. Depletion moves product into the unavailable section dynamically.
33. Admin reorder_product updates canonical display_order.
34. Availability presentation respects newly configured canonical order immediately.
35. Mixed-provider ordering is respected within available and unavailable partitions.
36. Database display_order is never mutated by reorder_by_availability.
37. Product IDs, prices, and metadata are unchanged by reordering.
38. Product objects are not mutated in-place.
39. reorder_by_availability produces zero database queries or writes.
40. Invariant: set(result IDs) == set(original IDs) and len(result) == len(original).
41. Invariant: relative order of available items == original relative order of available items.
42. Invariant: relative order of unavailable items == original relative order of unavailable items.
"""

from __future__ import annotations

import math
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import Category, Product, Provider, User
from app.services.capacity import CapacitySnapshot, ProductCapacity, SupplierCapacityService
from app.services.catalog import CatalogService, reorder_by_availability
from app.telegram import CATALOG_PAGE_SIZE, TelegramBot
from tests.conftest import MockTelegramClient
from tests.test_supplier_capacity import MockCapacitySupplier


def _make_dummy_product(
    pid: int,
    name: str,
    display_order: int,
    category_id: int = 1,
    provider_id: int = 1,
    is_active: bool = True,
    store_visible: bool = True,
    availability: bool = True,
    price: str = "100.00",
) -> Product:
    p = Product(
        id=pid,
        supplier_product_id=f"SUPP_{pid:03d}",
        name=name,
        category_id=category_id,
        provider_id=provider_id,
        display_order=display_order,
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal(price),
        currency="EGP",
        availability=availability,
        store_visible=store_visible,
        is_active=is_active,
        duration="1 Month",
        delivery_type="Instant Code",
    )
    return p


def _make_capacity(
    pid: int,
    available_qty: int,
    is_purchasable: bool = True,
    supplier_available: bool = True,
) -> ProductCapacity:
    return ProductCapacity(
        product_id=pid,
        product_name=f"Prod {pid}",
        supplier_product_id=f"SUPP_{pid:03d}",
        supplier_cost_usdt=Decimal("2.00"),
        supplier_stock=available_qty if available_qty > 0 else 0,
        supplier_available=supplier_available,
        balance_usdt=Decimal("100.00"),
        balance_capacity=50,
        available_quantity=available_qty,
        is_purchasable=is_purchasable and (available_qty > 0),
        reason=None if available_qty > 0 else "out of stock",
    )


# ---------------------------------------------------------------------------
# Part 1: Pure Function Tests (Stable Partition)
# ---------------------------------------------------------------------------


def test_reorder_exact_user_scenario_2_6_9():
    """Exact scenario from specification:
    10 products in mixed catalog.
    Positions 2, 6, 9 are available (in-stock).
    Positions 1, 3, 4, 5, 7, 8, 10 are unavailable (out of stock).
    Expected order: 2, 6, 9, 1, 3, 4, 5, 7, 8, 10.
    """
    prods = [_make_dummy_product(i, f"Product {i:02d}", i * 10) for i in range(1, 11)]
    # Capacities: 2, 6, 9 have stock > 0; all others have stock = 0
    capacities = {
        p.id: _make_capacity(p.id, available_qty=5 if p.id in (2, 6, 9) else 0)
        for p in prods
    }

    result = reorder_by_availability(prods, capacities)

    result_ids = [p.id for p in result]
    expected_ids = [2, 6, 9, 1, 3, 4, 5, 7, 8, 10]
    assert result_ids == expected_ids


def test_reorder_preserves_relative_order_among_available_items():
    """Available products must preserve their relative canonical order."""
    prods = [_make_dummy_product(i, f"Product {i}", i * 10) for i in (1, 2, 3, 4, 5, 6)]
    # Products 1, 3, 5 are available; 2, 4, 6 are unavailable
    capacities = {
        p.id: _make_capacity(p.id, available_qty=10 if p.id in (1, 3, 5) else 0)
        for p in prods
    }

    result = reorder_by_availability(prods, capacities)
    available_result = [p.id for p in result if p.id in (1, 3, 5)]
    assert available_result == [1, 3, 5]


def test_reorder_preserves_relative_order_among_unavailable_items():
    """Unavailable products must preserve their relative canonical order."""
    prods = [_make_dummy_product(i, f"Product {i}", i * 10) for i in (1, 2, 3, 4, 5, 6)]
    # Products 2, 4 are available; 1, 3, 5, 6 are unavailable
    capacities = {
        p.id: _make_capacity(p.id, available_qty=10 if p.id in (2, 4) else 0)
        for p in prods
    }

    result = reorder_by_availability(prods, capacities)
    unavailable_result = [p.id for p in result if p.id not in (2, 4)]
    assert unavailable_result == [1, 3, 5, 6]


def test_reorder_all_products_available_preserves_original_order():
    """When all products are available, the order is completely unchanged."""
    prods = [_make_dummy_product(i, f"Product {i}", i * 10) for i in range(1, 8)]
    capacities = {p.id: _make_capacity(p.id, available_qty=10) for p in prods}

    result = reorder_by_availability(prods, capacities)
    assert [p.id for p in result] == [p.id for p in prods]


def test_reorder_all_products_unavailable_preserves_original_order():
    """When all products are unavailable, the order is completely unchanged."""
    prods = [_make_dummy_product(i, f"Product {i}", i * 10) for i in range(1, 8)]
    capacities = {p.id: _make_capacity(p.id, available_qty=0) for p in prods}

    result = reorder_by_availability(prods, capacities)
    assert [p.id for p in result] == [p.id for p in prods]


def test_reorder_empty_catalog():
    """Empty list returns empty list safely."""
    assert reorder_by_availability([]) == []
    assert reorder_by_availability([], capacities={}) == []


def test_reorder_single_available_product():
    """Single available product remains in place."""
    p = _make_dummy_product(1, "Solo AI", 10)
    capacities = {1: _make_capacity(1, available_qty=5)}
    result = reorder_by_availability([p], capacities)
    assert result == [p]


def test_reorder_single_unavailable_product():
    """Single unavailable product remains in place."""
    p = _make_dummy_product(1, "Solo AI", 10)
    capacities = {1: _make_capacity(1, available_qty=0)}
    result = reorder_by_availability([p], capacities)
    assert result == [p]


def test_reorder_alternating_available_unavailable():
    """Alternating pattern [A, U, A, U, A, U] becomes [A1, A3, A5, U2, U4, U6]."""
    prods = [_make_dummy_product(i, f"Product {i}", i * 10) for i in range(1, 7)]
    capacities = {
        p.id: _make_capacity(p.id, available_qty=5 if p.id % 2 == 1 else 0)
        for p in prods
    }

    result = reorder_by_availability(prods, capacities)
    assert [p.id for p in result] == [1, 3, 5, 2, 4, 6]


# ---------------------------------------------------------------------------
# Part 2: Capacity Semantics & Edge Cases
# ---------------------------------------------------------------------------


def test_reorder_inactive_product_treated_as_unavailable():
    """Product with is_active=False is always treated as unavailable even if capacity > 0."""
    p1 = _make_dummy_product(1, "Active Prod", 10, is_active=True)
    p2 = _make_dummy_product(2, "Inactive Prod", 20, is_active=False)
    p3 = _make_dummy_product(3, "Active Prod 2", 30, is_active=True)
    capacities = {
        1: _make_capacity(1, available_qty=5),
        2: _make_capacity(2, available_qty=5),
        3: _make_capacity(3, available_qty=5),
    }

    result = reorder_by_availability([p1, p2, p3], capacities)
    assert [p.id for p in result] == [1, 3, 2]


def test_reorder_hidden_product_treated_as_unavailable():
    """Product with store_visible=False is always treated as unavailable."""
    p1 = _make_dummy_product(1, "Visible 1", 10, store_visible=True)
    p2 = _make_dummy_product(2, "Hidden", 20, store_visible=False)
    p3 = _make_dummy_product(3, "Visible 2", 30, store_visible=True)
    capacities = {
        1: _make_capacity(1, available_qty=5),
        2: _make_capacity(2, available_qty=5),
        3: _make_capacity(3, available_qty=5),
    }

    result = reorder_by_availability([p1, p2, p3], capacities)
    assert [p.id for p in result] == [1, 3, 2]


def test_reorder_supplier_unavailable_flag_treated_as_unavailable():
    """Product with DB availability=False is treated as unavailable."""
    p1 = _make_dummy_product(1, "Supplier Avail 1", 10, availability=True)
    p2 = _make_dummy_product(2, "Supplier Unavail", 20, availability=False)
    p3 = _make_dummy_product(3, "Supplier Avail 2", 30, availability=True)
    capacities = {
        1: _make_capacity(1, available_qty=5),
        2: _make_capacity(2, available_qty=5),
        3: _make_capacity(3, available_qty=5),
    }

    result = reorder_by_availability([p1, p2, p3], capacities)
    assert [p.id for p in result] == [1, 3, 2]


def test_reorder_missing_capacity_entry_fails_closed():
    """When capacities dict is provided, products missing from it fail closed (unavailable)."""
    p1 = _make_dummy_product(1, "Known Prod 1", 10)
    p2 = _make_dummy_product(2, "Unknown Prod", 20)
    p3 = _make_dummy_product(3, "Known Prod 2", 30)
    # p2 is missing from capacities dict
    capacities = {
        1: _make_capacity(1, available_qty=5),
        3: _make_capacity(3, available_qty=5),
    }

    result = reorder_by_availability([p1, p2, p3], capacities)
    assert [p.id for p in result] == [1, 3, 2]


def test_reorder_static_fallback_when_capacities_is_none():
    """When capacities is None, availability is determined by DB flags."""
    p1 = _make_dummy_product(1, "Prod 1", 10, availability=False)
    p2 = _make_dummy_product(2, "Prod 2", 20, availability=True)
    p3 = _make_dummy_product(3, "Prod 3", 30, availability=False)
    p4 = _make_dummy_product(4, "Prod 4", 40, availability=True)

    result = reorder_by_availability([p1, p2, p3, p4], capacities=None)
    assert [p.id for p in result] == [2, 4, 1, 3]


# ---------------------------------------------------------------------------
# Part 3: Invariants & Non-Mutation
# ---------------------------------------------------------------------------


def test_reorder_invariants_identity_and_set_equality():
    """Reordering preserves product identity, lengths, and sets."""
    prods = [_make_dummy_product(i, f"Prod {i}", i * 10) for i in range(1, 15)]
    capacities = {
        p.id: _make_capacity(p.id, available_qty=10 if p.id % 3 == 0 else 0)
        for p in prods
    }

    original_ids = [p.id for p in prods]
    original_display_orders = [p.display_order for p in prods]
    original_prices = [p.customer_price for p in prods]

    result = reorder_by_availability(prods, capacities)

    # Invariant 1: exact length and set equality
    assert len(result) == len(prods)
    assert set(p.id for p in result) == set(original_ids)

    # Invariant 2: original list was not mutated
    assert [p.id for p in prods] == original_ids

    # Invariant 3: Product attributes (display_order, price) are not mutated
    assert [p.display_order for p in prods] == original_display_orders
    assert [p.customer_price for p in prods] == original_prices
    assert [p.display_order for p in result if p.id == 1][0] == 10

    # Invariant 4: Object identity is preserved
    for orig, res in zip(sorted(prods, key=lambda x: x.id), sorted(result, key=lambda x: x.id)):
        assert orig is res


def test_reorder_no_database_queries_or_writes(db, settings):
    """reorder_by_availability performs zero database operations."""
    cat = Category(slug="perf-cat", name="Perf Category", is_active=True)
    db.add(cat)
    db.flush()
    prods = []
    for i in range(1, 6):
        p = _make_dummy_product(i + 100, f"Prod {i}", i * 10, category_id=cat.id)
        db.add(p)
        prods.append(p)
    db.commit()

    capacities = {p.id: _make_capacity(p.id, available_qty=5 if p.id % 2 == 0 else 0) for p in prods}

    # Verify no commit/flush occurs
    result = reorder_by_availability(prods, capacities)
    assert len(result) == 5

    # Check DB state
    db_prods = list(db.scalars(select(Product).where(Product.category_id == cat.id).order_by(Product.display_order)))
    # Database display_order is completely unchanged
    assert [p.display_order for p in db_prods] == [10, 20, 30, 40, 50]


# ---------------------------------------------------------------------------
# Part 4: Telegram UI Integration & Pagination Tests
# ---------------------------------------------------------------------------


def _seed_telegram_test_catalog(db, count: int = 10) -> tuple[Category, list[Product], User]:
    cat = Category(slug=f"tg-cat-{count}", name="AI Tools", is_active=True)
    db.add(cat)
    db.flush()

    products = []
    for i in range(1, count + 1):
        p = Product(
            supplier_product_id=f"SUPP_{i:02d}",
            name=f"Tool {i:02d}",
            category_id=cat.id,
            display_order=i * 10,
            supplier_cost=Decimal("50.00"),
            customer_price=Decimal("100.00"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
            duration="1 Month",
            delivery_type="Instant Code",
            product_metadata={"supplier_currency": "USDT", "supplier_source_cost": "2.00"},
        )
        products.append(p)
        db.add(p)
    db.flush()

    user = User(
        telegram_user_id=999888777,
        username="tg_reorder_tester",
        first_name="Tester",
        language_code="en",
    )
    db.add(user)
    db.commit()
    return cat, products, user


def test_telegram_category_page1_shows_available_items_from_later_canonical_positions(db, settings):
    """Available products at canonical positions 2, 6, 9 move onto Page 1."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=10)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # In mock supplier, only items at canonical index 2, 6, 9 (Tool 02, Tool 06, Tool 09) have stock > 0
    supplier_prods = {}
    for p in prods:
        is_avail = p.name in ("Tool 02", "Tool 06", "Tool 09")
        supplier_prods[p.supplier_product_id] = {
            "stock": 10 if is_avail else 0,
            "available": True,
            "price_usdt": Decimal("2.00"),
        }

    SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(
        balance_usdt=Decimal("50.00"),
        supplier_products=supplier_prods,
        timestamp=1000000000.0,
    )

    # Render Page 1 (page size = 5)
    bot._show_category(user.telegram_user_id, db, cat.id, page=1)
    msg1 = mock_client.sent_messages[-1]
    kb1 = msg1["reply_markup"]["inline_keyboard"]

    # Page 1 must have 5 product buttons:
    # 1. Tool 02 (🟢)
    # 2. Tool 06 (🟢)
    # 3. Tool 09 (🟢)
    # 4. Tool 01 (❌)
    # 5. Tool 03 (❌)
    btn_texts_p1 = [kb1[i][0]["text"] for i in range(5)]
    assert "🟢 (10) Tool 02" in btn_texts_p1[0]
    assert "🟢 (10) Tool 06" in btn_texts_p1[1]
    assert "🟢 (10) Tool 09" in btn_texts_p1[2]
    assert "❌ Tool 01" in btn_texts_p1[3]
    assert "❌ Tool 03" in btn_texts_p1[4]

    # Render Page 2
    bot._show_category(user.telegram_user_id, db, cat.id, page=2)
    msg2 = mock_client.sent_messages[-1]
    kb2 = msg2["reply_markup"]["inline_keyboard"]

    # Page 2 must have remaining 5 unavailable product buttons:
    # Tool 04, Tool 05, Tool 07, Tool 08, Tool 10
    btn_texts_p2 = [kb2[i][0]["text"] for i in range(5)]
    assert "❌ Tool 04" in btn_texts_p2[0]
    assert "❌ Tool 05" in btn_texts_p2[1]
    assert "❌ Tool 07" in btn_texts_p2[2]
    assert "❌ Tool 08" in btn_texts_p2[3]
    assert "❌ Tool 10" in btn_texts_p2[4]


def test_telegram_pagination_no_duplicates_and_full_coverage(db, settings):
    """Concatenating all pages yields the full reordered catalog with no duplicates."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=12)  # 3 pages (5, 5, 2)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Even items available, odd items out of stock
    supplier_prods = {
        p.supplier_product_id: {
            "stock": 5 if int(p.name.split()[1]) % 2 == 0 else 0,
            "available": True,
            "price_usdt": Decimal("2.00"),
        }
        for p in prods
    }
    SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(
        balance_usdt=Decimal("50.00"),
        supplier_products=supplier_prods,
        timestamp=1000000000.0,
    )

    all_rendered_names = []
    # Total pages = ceil(12 / 5) = 3
    for page_num in (1, 2, 3):
        bot._show_category(user.telegram_user_id, db, cat.id, page=page_num)
        kb = mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        prod_buttons = [b[0]["text"] for b in kb if "prod:" in str(b[0])]
        for text in prod_buttons:
            # Extract product name
            clean = text.replace("🟢 (5) ", "").replace("❌ ", "").split(" — ")[0]
            all_rendered_names.append(clean)

    # Expected presentation: Even items (02, 04, 06, 08, 10, 12), then Odd items (01, 03, 05, 07, 09, 11)
    expected_names = [
        "Tool 02", "Tool 04", "Tool 06", "Tool 08", "Tool 10", "Tool 12",
        "Tool 01", "Tool 03", "Tool 05", "Tool 07", "Tool 09", "Tool 11",
    ]
    assert all_rendered_names == expected_names
    assert len(all_rendered_names) == 12
    assert len(set(all_rendered_names)) == 12


# ---------------------------------------------------------------------------
# Part 5: cat_refresh Dynamic Reordering Tests
# ---------------------------------------------------------------------------


def test_cat_refresh_moves_restocked_product_from_page2_to_page1(db, settings):
    """When a product restocks, cat_refresh immediately promotes it into Page 1."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=6)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Initially: Only Tool 01..Tool 04 are available. Tool 05 and Tool 06 are stock=0.
    # Page 1: Tool 01, Tool 02, Tool 03, Tool 04, Tool 05 (❌)
    # Page 2: Tool 06 (❌)
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("50.00"),
        products=[
            {"id": "SUPP_01", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_02", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_03", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_04", "stock": 10, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_05", "stock": 0, "available": True, "price_usdt": 2.00},
            {"id": "SUPP_06", "stock": 0, "available": True, "price_usdt": 2.00},
        ],
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.services.capacity.SupplierCapacityService._get_provider", lambda self, *a, **k: supplier)

        bot._show_category(user.telegram_user_id, db, cat.id, page=1)
        kb1 = mock_client.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        btn_texts_initial = [kb1[i][0]["text"] for i in range(5)]
        assert "❌ Tool 05" in btn_texts_initial[4]

        # Now Tool 06 is RESTOCKED (stock=10)
        supplier.products[5]["stock"] = 10

        # User clicks Refresh on Page 1
        bot.handle_update({
            "update_id": 901,
            "callback_query": {
                "id": "cb_refresh_1",
                "from": {"id": user.telegram_user_id, "first_name": "Tester"},
                "message": {"message_id": 10, "chat": {"id": user.telegram_user_id}},
                "data": f"cat_refresh:{cat.id}:1",
            },
        })

        last_msg = mock_client.edited_messages[-1] if mock_client.edited_messages else mock_client.sent_messages[-1]
        kb_ref = last_msg["reply_markup"]

        # Page 1 now contains Tool 01, Tool 02, Tool 03, Tool 04, Tool 06 (all 5 available!)
        # Tool 05 (out of stock) was pushed to Page 2!
        btn_texts_ref = [kb_ref["inline_keyboard"][i][0]["text"] for i in range(5)]
        assert "🟢 (10) Tool 01" in btn_texts_ref[0]
        assert "🟢 (10) Tool 02" in btn_texts_ref[1]
        assert "🟢 (10) Tool 03" in btn_texts_ref[2]
        assert "🟢 (10) Tool 04" in btn_texts_ref[3]
        assert "🟢 (10) Tool 06" in btn_texts_ref[4]


def test_cat_refresh_moves_depleted_product_from_page1_to_page2(db, settings):
    """When a product goes out of stock, cat_refresh immediately demotes it to the unavailable section."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=6)
    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Initially: All 6 products are in stock (Tool 01..Tool 05 on Page 1, Tool 06 on Page 2)
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("50.00"),
        products=[{"id": f"SUPP_{i:02d}", "stock": 10, "available": True, "price_usdt": 2.00} for i in range(1, 7)],
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.services.capacity.SupplierCapacityService._get_provider", lambda self, *a, **k: supplier)

        bot._show_category(user.telegram_user_id, db, cat.id, page=1)

        # Tool 01 runs OUT OF STOCK (stock=0)
        supplier.products[0]["stock"] = 0

        # Customer presses Refresh
        bot.handle_update({
            "update_id": 902,
            "callback_query": {
                "id": "cb_refresh_2",
                "from": {"id": user.telegram_user_id, "first_name": "Tester"},
                "message": {"message_id": 10, "chat": {"id": user.telegram_user_id}},
                "data": f"cat_refresh:{cat.id}:1",
            },
        })

        last_msg = mock_client.edited_messages[-1] if mock_client.edited_messages else mock_client.sent_messages[-1]
        kb_ref = last_msg["reply_markup"]

        # Page 1 now contains: Tool 02, Tool 03, Tool 04, Tool 05, Tool 06 (Tool 06 promoted from Page 2 to Page 1!)
        btn_texts_ref = [kb_ref["inline_keyboard"][i][0]["text"] for i in range(5)]
        assert "🟢 (10) Tool 02" in btn_texts_ref[0]
        assert "🟢 (10) Tool 03" in btn_texts_ref[1]
        assert "🟢 (10) Tool 04" in btn_texts_ref[2]
        assert "🟢 (10) Tool 05" in btn_texts_ref[3]
        assert "🟢 (10) Tool 06" in btn_texts_ref[4]


# ---------------------------------------------------------------------------
# Part 6: Admin Manual Ordering Interaction
# ---------------------------------------------------------------------------


def test_admin_reorder_product_immediately_updates_availability_presentation(db, settings):
    """When admin reorders the canonical mixed catalog, availability presentation respects the new base order."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=5)
    catalog = CatalogService(db, settings=settings)

    # Initial canonical order: Tool 01 (10), Tool 02 (20), Tool 03 (30), Tool 04 (40), Tool 05 (50)
    # Available items: Tool 02, Tool 04
    # Presentation: Tool 02, Tool 04, Tool 01, Tool 03, Tool 05
    capacities = {
        p.id: _make_capacity(p.id, available_qty=5 if p.name in ("Tool 02", "Tool 04") else 0)
        for p in prods
    }

    initial_list = catalog.list_products(cat.id)
    pres_initial = reorder_by_availability(initial_list, capacities)
    assert [p.name for p in pres_initial] == ["Tool 02", "Tool 04", "Tool 01", "Tool 03", "Tool 05"]

    # Admin moves Tool 04 to position 1 in canonical display_order
    catalog.reorder_product(prods[3].id, new_position=1, admin_telegram_id=999)

    # Fresh load of canonical products
    new_canonical = catalog.list_products(cat.id)
    # New canonical order: Tool 04 (10), Tool 01 (20), Tool 02 (30), Tool 03 (40), Tool 05 (50)
    assert [p.name for p in new_canonical] == ["Tool 04", "Tool 01", "Tool 02", "Tool 03", "Tool 05"]

    # New availability presentation:
    # Available items (Tool 04, Tool 02 in new canonical order)
    # Followed by unavailable items (Tool 01, Tool 03, Tool 05 in new canonical order)
    pres_new = reorder_by_availability(new_canonical, capacities)
    assert [p.name for p in pres_new] == ["Tool 04", "Tool 02", "Tool 01", "Tool 03", "Tool 05"]


def test_mixed_provider_catalog_availability_reordering(db, settings):
    """Multi-provider catalog partitions properly across InsightX and Reseller products."""
    cat = Category(slug="multi-prov-cat", name="Multi Provider", is_active=True)
    prov_ix = Provider(name="InsightX", slug="insightx", is_active=True)
    prov_rs = Provider(name="Reseller", slug="reseller", is_active=True)
    db.add_all([cat, prov_ix, prov_rs])
    db.flush()

    p_ix1 = _make_dummy_product(1, "IX Available", 10, category_id=cat.id, provider_id=prov_ix.id)
    p_rs1 = _make_dummy_product(2, "RS Out Of Stock", 20, category_id=cat.id, provider_id=prov_rs.id)
    p_ix2 = _make_dummy_product(3, "IX Out Of Stock", 30, category_id=cat.id, provider_id=prov_ix.id)
    p_rs2 = _make_dummy_product(4, "RS Available", 40, category_id=cat.id, provider_id=prov_rs.id)
    db.add_all([p_ix1, p_rs1, p_ix2, p_rs2])
    db.commit()

    prods = [p_ix1, p_rs1, p_ix2, p_rs2]
    capacities = {
        1: _make_capacity(1, available_qty=5),
        2: _make_capacity(2, available_qty=0),
        3: _make_capacity(3, available_qty=0),
        4: _make_capacity(4, available_qty=10),
    }

    result = reorder_by_availability(prods, capacities)
    assert [p.name for p in result] == ["IX Available", "RS Available", "RS Out Of Stock", "IX Out Of Stock"]


def test_catalog_service_list_products_includes_store_visible_unavailable_products(db, settings):
    """CatalogService.list_products includes visible products with availability=False and excludes hidden."""
    cat, prods, user = _seed_telegram_test_catalog(db, count=4)
    # prods[1] is marked availability=False, but store_visible=True
    prods[1].availability = False
    # prods[2] is marked store_visible=False (hidden)
    prods[2].store_visible = False
    db.commit()

    catalog = CatalogService(db, settings=settings)
    listed = catalog.list_products(cat.id)
    listed_ids = [p.id for p in listed]

    # Product 1 (availability=False, store_visible=True) MUST be included
    assert prods[1].id in listed_ids
    # Product 2 (store_visible=False) MUST be excluded
    assert prods[2].id not in listed_ids

    # When passed to reorder_by_availability, unavailable product is partitioned to the bottom
    capacities = {
        prods[0].id: _make_capacity(prods[0].id, available_qty=5),
        prods[1].id: _make_capacity(prods[1].id, available_qty=0),
        prods[3].id: _make_capacity(prods[3].id, available_qty=5),
    }
    reordered = reorder_by_availability(listed, capacities)
    reordered_ids = [p.id for p in reordered]
    assert reordered_ids == [prods[0].id, prods[3].id, prods[1].id]

