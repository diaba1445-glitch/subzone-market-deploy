"""
Tests for shared capacity cache, thread-safety, and lazy provider performance.

Verifies:
1. Service instances share the same class-level snapshot cache.
2. First request calls InsightX exactly once (balance + products); subsequent calls within 30s make 0 calls.
3. Pagination navigation and product detail within TTL make 0 calls.
4. Explicit Refresh forces a live fetch and updates the shared cache.
5. Expired cache triggers exactly one refresh.
6. Concurrent cache misses do not cause duplicate thundering herd calls.
7. Lazy provider creation on read-only catalog paths.
8. Graceful fallback on InsightX failure.
"""

from __future__ import annotations

import concurrent.futures
import time
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from app.models import Category, Product, User
from app.services.capacity import CapacitySnapshot, SupplierCapacityService
from app.services.catalog import CatalogService
from app.telegram import TelegramBot
from tests.test_supplier_capacity import MockCapacitySupplier


@pytest.fixture(autouse=True)
def reset_capacity_cache():
    """Reset the class-level cache before and after every test."""
    SupplierCapacityService.reset_cache()
    yield
    SupplierCapacityService.reset_cache()


def _seed_perf_catalog(db) -> tuple[Category, list[Product], User]:
    cat = Category(slug="perf-cat", name="Perf Category", is_active=True)
    db.add(cat)
    db.flush()

    products = []
    for i in range(1, 11):
        p = Product(
            supplier_product_id=f"SUPP_PERF_{i:02d}",
            name=f"Perf Product {i:02d}",
            category_id=cat.id,
            supplier_cost=Decimal("100.00"),
            customer_price=Decimal("150.00"),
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
        telegram_user_id=888999111,
        username="perf_user",
        first_name="PerfUser",
        language_code="en",
    )
    db.add(user)
    db.commit()
    return cat, products, user


def test_shared_cache_between_separate_service_instances(db, settings):
    """Separate instances of SupplierCapacityService share the same snapshot."""
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": "SUPP_PERF_01", "stock": 10, "available": True, "price_usdt": 2.00}],
    )

    # Instance 1: Cold start
    service_a = SupplierCapacityService(db, settings, supplier_provider=supplier)
    snapshot_a = service_a.get_capacity_snapshot()
    assert snapshot_a is not None
    assert supplier.balance_call_count == 1
    assert supplier.products_call_count == 1

    # Instance 2: Should be served from shared class cache
    service_b = SupplierCapacityService(db, settings, supplier_provider=supplier)
    snapshot_b = service_b.get_capacity_snapshot()
    assert snapshot_b is not None
    assert snapshot_b.timestamp == snapshot_a.timestamp
    assert supplier.balance_call_count == 1  # No additional calls!
    assert supplier.products_call_count == 1


def test_pagination_and_product_detail_within_ttl_make_zero_insightx_calls(db, settings):
    """Catalog navigation (Page 1 -> Page 2 -> Product Detail) within TTL makes 0 external calls."""
    settings.insightx_api_key = "isk_test"
    cat, prods, user = _seed_perf_catalog(db)
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": f"SUPP_PERF_{i:02d}", "stock": 10, "available": True, "price_usdt": 2.00} for i in range(1, 11)],
    )

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    with patch.object(SupplierCapacityService, "_get_provider", return_value=supplier):
        # 1. First Page 1 Load: Triggers 1 snapshot fetch (1 balance + 1 products)
        bot._show_category(user.telegram_user_id, db, cat.id, page=1)
        assert supplier.balance_call_count == 1
        assert supplier.products_call_count == 1

        # 2. Page 2 Navigation: Uses shared cache -> 0 additional calls
        bot.handle_update({
            "update_id": 201,
            "callback_query": {
                "id": "cb_p2",
                "from": {"id": user.telegram_user_id, "first_name": "PerfUser"},
                "message": {"message_id": 10, "chat": {"id": user.telegram_user_id}},
                "data": f"cat_page:{cat.id}:2",
            },
        })
        assert supplier.balance_call_count == 1
        assert supplier.products_call_count == 1

        # 3. Product Detail View: Uses shared cache -> 0 additional calls
        bot.handle_update({
            "update_id": 202,
            "callback_query": {
                "id": "cb_prod",
                "from": {"id": user.telegram_user_id, "first_name": "PerfUser"},
                "message": {"message_id": 10, "chat": {"id": user.telegram_user_id}},
                "data": f"prod:{prods[6].id}:2",
            },
        })
        assert supplier.balance_call_count == 1
        assert supplier.products_call_count == 1


def test_explicit_refresh_forces_live_fetch_and_updates_shared_cache(db, settings):
    """Explicit Refresh callback forces live InsightX queries and updates the shared cache."""
    settings.insightx_api_key = "isk_test"
    cat, prods, user = _seed_perf_catalog(db)
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": f"SUPP_PERF_{i:02d}", "stock": 10, "available": True, "price_usdt": 2.00} for i in range(1, 11)],
    )

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    with patch.object(SupplierCapacityService, "_get_provider", return_value=supplier):
        # 1. Warm cache
        bot._show_category(user.telegram_user_id, db, cat.id, page=1)
        assert supplier.balance_call_count == 1
        assert supplier.products_call_count == 1

        # 2. Press Refresh
        bot.handle_update({
            "update_id": 203,
            "callback_query": {
                "id": "cb_ref",
                "from": {"id": user.telegram_user_id, "first_name": "PerfUser"},
                "message": {"message_id": 10, "chat": {"id": user.telegram_user_id}},
                "data": f"cat_refresh:{cat.id}:1",
            },
        })
        # Forced refresh must make another live fetch
        assert supplier.balance_call_count == 2
        assert supplier.products_call_count == 2


def test_cache_expiration_refreshes_snapshot_once(db, settings):
    """When TTL expires, exactly one fresh snapshot is fetched."""
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": "SUPP_PERF_01", "stock": 10, "available": True, "price_usdt": 2.00}],
    )

    svc = SupplierCapacityService(db, settings, supplier_provider=supplier)
    snap1 = svc.get_capacity_snapshot(ttl_seconds=1)
    assert supplier.balance_call_count == 1
    assert supplier.products_call_count == 1

    # Within 1s -> Cached
    snap2 = svc.get_capacity_snapshot(ttl_seconds=1)
    assert supplier.balance_call_count == 1
    assert supplier.products_call_count == 1

    # Simulate time lapse > 1s
    time.sleep(1.05)

    snap3 = svc.get_capacity_snapshot(ttl_seconds=1)
    assert supplier.balance_call_count == 2
    assert supplier.products_call_count == 2
    assert snap3.timestamp > snap1.timestamp


def test_concurrent_requests_no_thundering_herd(db, settings):
    """Multiple concurrent threads requesting uncached snapshot execute only 1 network fetch."""
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": "SUPP_PERF_01", "stock": 10, "available": True, "price_usdt": 2.00}],
    )

    def fetch_task():
        svc = SupplierCapacityService(db, settings, supplier_provider=supplier)
        return svc.get_capacity_snapshot()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(fetch_task) for _ in range(10)]
        results = [f.result() for f in futures]

    assert all(r is not None for r in results)
    # Even with 10 threads starting concurrently, only 1 actual supplier fetch occurs
    assert supplier.balance_call_count == 1
    assert supplier.products_call_count == 1


def test_fallback_to_last_known_good_snapshot_on_insightx_error(db, settings):
    """If InsightX errors during a forced refresh, the previous valid snapshot is preserved.
    
    When fail_closed=False (graceful degradation), the previous valid snapshot is returned.
    When fail_closed=True, an unavailable snapshot is returned, but the cached snapshot remains intact.
    """
    supplier = MockCapacitySupplier(
        balance_usdt=Decimal("20.00"),
        products=[{"id": "SUPP_PERF_01", "stock": 10, "available": True, "price_usdt": 2.00}],
    )

    svc = SupplierCapacityService(db, settings, supplier_provider=supplier)
    valid_snap = svc.get_capacity_snapshot()
    assert valid_snap is not None

    # Make supplier fail on subsequent calls
    failing_supplier = MagicMock()
    failing_supplier.get_balance.side_effect = RuntimeError("InsightX 503 Service Unavailable")

    # 1. Graceful degradation fallback (fail_closed=False)
    settings.preflight_supplier_balance_fail_closed = False
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=failing_supplier)
    fallback_snap = svc_failing.get_capacity_snapshot(force_refresh=True)

    # Must preserve the previous valid snapshot rather than None or crashing
    assert fallback_snap is not None
    assert fallback_snap.timestamp == valid_snap.timestamp
    assert fallback_snap.balance_usdt == Decimal("20.00")

    # 2. Under fail_closed=True, unavailable snapshot is returned, but cache is unmutated
    settings.preflight_supplier_balance_fail_closed = True
    svc_fc = SupplierCapacityService(db, settings, supplier_provider=failing_supplier)
    fc_snap = svc_fc.get_capacity_snapshot(force_refresh=True)
    assert fc_snap.balance_usdt == Decimal("0")
    assert fc_snap.is_healthy is False
    assert SupplierCapacityService._cached_snapshots["insightx"].balance_usdt == Decimal("20.00")


def test_lazy_provider_not_instantiated_on_cached_catalog_rendering(db, settings):
    """InsightXProvider.__init__ is not called when rendering cached catalog, store, or admin views."""
    cat, prods, user = _seed_perf_catalog(db)
    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

    # Seed shared snapshot
    SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(
        balance_usdt=Decimal("50.00"),
        supplier_products={},
        timestamp=time.time(),
    )

    with patch("app.providers.insightx.InsightXProvider.__init__", side_effect=AssertionError("InsightXProvider should not be instantiated on cached catalog paths!")) as mock_init:
        # 1. /store view
        bot._show_store(user.telegram_user_id, db)
        assert not mock_init.called

        # 2. _show_category with cached snapshot
        bot._show_category(user.telegram_user_id, db, cat.id, page=1, force_refresh=False)
        assert not mock_init.called

        # 3. Product detail with cached snapshot
        bot._show_product(user.telegram_user_id, db, prods[0].id, catalog_page=1)
        assert not mock_init.called

        # 4. Admin show products view
        bot._render_show_products_list(user.telegram_user_id, db, page=1)
        assert not mock_init.called
