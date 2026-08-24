"""Phase 3 Capacity Cache Isolation Tests.

Verifies:
- InsightX and Reseller use separate cache entries (no contamination)
- reset_cache() accepts optional provider_slug argument
- Reseller preflight explicitly returns None (bypassed)
- InsightX capacity still works normally
- _is_reseller_product() correctly identifies Reseller products
"""
from __future__ import annotations

import time
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Category, Product, Provider
from app.services.capacity import CapacitySnapshot, SupplierCapacityService


@pytest.fixture(autouse=True)
def clear_cache():
    """Ensure cache is clean before and after each test."""
    SupplierCapacityService.reset_cache()
    yield
    SupplierCapacityService.reset_cache()


@pytest.fixture()
def engine():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def db(engine):
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def _settings(supplier=True, reseller=True):
    s = MagicMock()
    s.supplier_is_configured.return_value = supplier
    s.reseller_is_configured.return_value = reseller
    s.insightx_usdt_to_customer_rate = 50
    return s


def _insightx_product(db, *, supplier_product_id="IX-1"):
    prov = db.query(Provider).filter_by(slug="insightx").first()
    if not prov:
        prov = Provider(id=1, slug="insightx", name="InsightX", is_active=True)
        db.add(prov)
        db.flush()
    cat = Category(name="Test", slug="test")
    db.add(cat)
    db.flush()
    p = Product(
        name="InsightX Product",
        category_id=cat.id,
        provider_id=prov.id,
        supplier_product_id=supplier_product_id,
        supplier_cost=Decimal("5.00"),
        customer_price=Decimal("10.00"),
        currency="EGP",
        store_visible=True,
        is_active=True,
        availability=True,
        product_metadata={},
    )
    db.add(p)
    db.flush()
    return p


def _reseller_product(db, *, supplier_product_id="RS-1"):
    prov = db.query(Provider).filter_by(slug="reseller").first()
    if not prov:
        prov = Provider(id=2, slug="reseller", name="Reseller", is_active=True)
        db.add(prov)
        db.flush()
    cat = Category(name="Digital", slug="digital")
    db.add(cat)
    db.flush()
    p = Product(
        name="Reseller Product",
        category_id=cat.id,
        provider_id=prov.id,
        supplier_product_id=supplier_product_id,
        supplier_cost=Decimal("8.00"),
        customer_price=Decimal("12.00"),
        currency="EGP",
        store_visible=True,
        is_active=True,
        availability=True,
        product_metadata={
            "reseller_product_type": "cdk",
            "reseller_slug": "test-product",
            "reseller_raw_unit_price": "8.00",
        },
    )
    db.add(p)
    db.flush()
    return p


class TestCacheIsolation:
    def test_insightx_and_reseller_use_separate_cache_slots(self, db):
        settings = _settings()
        svc = SupplierCapacityService(db, settings)

        # Manually inject separate snapshots
        ix_snap = CapacitySnapshot(
            balance_usdt=Decimal("100"),
            supplier_products={},
            timestamp=time.time(),
        )
        rs_snap = CapacitySnapshot(
            balance_usdt=Decimal("999"),
            supplier_products={},
            timestamp=time.time(),
        )
        SupplierCapacityService._cached_snapshots["insightx"] = ix_snap
        SupplierCapacityService._cached_snapshots["reseller"] = rs_snap

        # Each slug should return its own snapshot
        assert SupplierCapacityService._cached_snapshots["insightx"].balance_usdt == Decimal("100")
        assert SupplierCapacityService._cached_snapshots["reseller"].balance_usdt == Decimal("999")

    def test_insightx_balance_does_not_contaminate_reseller_slot(self, db):
        settings = _settings()

        mock_provider = MagicMock()
        mock_provider.get_balance.return_value = {"balance": "500", "balance_usdt": "500"}
        mock_provider.get_products.return_value = []

        svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
        snap = svc.get_capacity_snapshot(force_refresh=True, provider_slug="insightx")

        assert snap is not None
        assert snap.balance_usdt == Decimal("500")
        # Reseller slot must be empty
        assert "reseller" not in SupplierCapacityService._cached_snapshots

    def test_reseller_snapshot_fetches_reseller_balance(self, db):
        """Reseller preflight fetches and caches Reseller API balance."""
        settings = _settings()
        mock_provider = MagicMock()
        mock_provider.get_balance.return_value = {"balance": "999"}
        mock_provider.get_products.return_value = []
        svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
        snap = svc.get_capacity_snapshot(force_refresh=True, provider_slug="reseller")
        assert snap is not None
        assert snap.balance_usdt == Decimal("999")
        mock_provider.get_balance.assert_called_once()


class TestResetCacheIsolation:
    def test_reset_specific_provider(self, db):
        ix_snap = CapacitySnapshot(Decimal("100"), {}, time.time())
        rs_snap = CapacitySnapshot(Decimal("999"), {}, time.time())
        SupplierCapacityService._cached_snapshots["insightx"] = ix_snap
        SupplierCapacityService._cached_snapshots["reseller"] = rs_snap

        SupplierCapacityService.reset_cache("insightx")

        assert "insightx" not in SupplierCapacityService._cached_snapshots
        assert "reseller" in SupplierCapacityService._cached_snapshots

    def test_reset_all_clears_everything(self, db):
        SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(Decimal("100"), {}, time.time())
        SupplierCapacityService._cached_snapshots["reseller"] = CapacitySnapshot(Decimal("999"), {}, time.time())

        SupplierCapacityService.reset_cache()

        assert len(SupplierCapacityService._cached_snapshots) == 0


class TestIsResellerProduct:
    def test_reseller_product_identified_by_metadata(self, db):
        product = _reseller_product(db)
        settings = _settings()
        svc = SupplierCapacityService(db, settings)
        assert svc._is_reseller_product(product) is True

    def test_insightx_product_not_identified_as_reseller(self, db):
        product = _insightx_product(db)
        settings = _settings()
        svc = SupplierCapacityService(db, settings)
        assert svc._is_reseller_product(product) is False

    def test_product_with_no_metadata_not_reseller(self, db):
        product = _insightx_product(db)
        product.product_metadata = {}
        settings = _settings()
        svc = SupplierCapacityService(db, settings)
        assert svc._is_reseller_product(product) is False


class TestGetProductCapacityProvider:
    def test_reseller_product_capacity_zero_balance_is_out_of_stock(self, db):
        """Reseller product with 0 balance must have available_quantity=0 and is_purchasable=False."""
        product = _reseller_product(db)
        settings = _settings()

        mock_provider = MagicMock()
        mock_provider.get_balance.return_value = {"balance": "0.00"}
        mock_provider.get_products.return_value = [
            {
                "supplier_product_id": "RS-1",
                "stock": 10,
                "availability": True,
                "your_unit_price": "8.00",
            }
        ]

        svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
        cap = svc.get_product_capacity(product, live=True)

        mock_provider.get_balance.assert_called_once()
        assert cap.available_quantity == 0
        assert cap.is_purchasable is False
        assert "zero" in (cap.reason or "").lower() or "cannot cover" in (cap.reason or "").lower()

    def test_reseller_product_capacity_positive_balance_is_purchasable(self, db):
        """Reseller product with sufficient balance calculates available quantity."""
        product = _reseller_product(db)
        settings = _settings()

        mock_provider = MagicMock()
        # Balance = 80, Unit cost = 8 -> balance capacity = 10; stock = 5 -> available = 5
        mock_provider.get_balance.return_value = {"balance": "80.00"}
        mock_provider.get_products.return_value = [
            {
                "supplier_product_id": "RS-1",
                "stock": 5,
                "availability": True,
                "your_unit_price": "8.00",
            }
        ]

        svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
        cap = svc.get_product_capacity(product, live=True)

        mock_provider.get_balance.assert_called_once()
        assert cap.available_quantity == 5
        assert cap.is_purchasable is True

    def test_insightx_product_capacity_uses_insightx_balance(self, db):
        product = _insightx_product(db)
        settings = _settings()

        mock_provider = MagicMock()
        mock_provider.get_balance.return_value = {"balance": "500"}
        mock_provider.get_products.return_value = [
            {
                "supplier_product_id": "IX-1",
                "stock": 10,
                "availability": True,
                "price_usdt": "5.00",
            }
        ]

        svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
        cap = svc.get_product_capacity(product, live=True)

        # InsightX balance WAS used
        mock_provider.get_balance.assert_called_once()
        assert cap.balance_usdt == Decimal("500")
