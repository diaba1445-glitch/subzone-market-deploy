"""Tests for Phase 2 — Multi-Provider Catalog Sync.

Covers:
1. Two providers can coexist with the same supplier_product_id as independent records.
2. Provider-scoped lookup: syncing Provider A never touches Provider B products.
3. RESELLER_NATIVE currency path: unavailable when rate=0 (fail-closed).
4. RESELLER_NATIVE currency path: available and priced correctly when rate>0.
5. team_invite products are forced store_visible=False.
6. provider_slug appears in CatalogSyncResult.
7. Provider B sync does not affect Provider A product prices.
8. Backward compat: sync() with no provider_row defaults to InsightX.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.models import Product, Provider
from app.providers.base import ProviderContractError
from app.services.catalog import CatalogService, CatalogSyncResult
from app.config import Settings


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_settings(**overrides) -> Settings:
    base = dict(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="percentage",
        default_markup_value=Decimal("20"),
        min_profit=Decimal("5"),
        payment_gateway_fee_percent=2.0,
        default_payment_fee_percent=2.0,
        default_risk_reserve=0.0,
        gateway_fee_fail_closed=True,
        gateway_minimum_price_egp=5.0,
        insightx_usdt_to_customer_rate=50.0,
    )
    base.update(overrides)
    return Settings(**base)


def _seed_provider(db, slug: str, name: str, provider_id: int) -> Provider:
    from sqlalchemy import select
    prov = db.scalar(select(Provider).where(Provider.slug == slug))
    if prov is None:
        prov = Provider(id=provider_id, slug=slug, name=name, is_active=True)
        db.add(prov)
        db.flush()
    return prov


def _sync_and_approve(service: CatalogService, db, provider_row=None) -> CatalogSyncResult:
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    res = service.sync(provider_row=provider_row)
    approval = CatalogApprovalService(db)
    for change in db.query(CatalogChange).filter(CatalogChange.status == "PENDING").all():
        approval.approve_change(change.id)
    return res


def _insightx_product(product_id: str = "ix-1", name: str = "Netflix 1 Month") -> dict:
    return {
        "supplier_product_id": product_id,
        "id": product_id,
        "name": name,
        "supplier_cost": "2.00",
        "currency": "USDT",
        "availability": True,
        "category": "Streaming",
    }


def _reseller_product(
    product_id: str = "res-1",
    name: str = "Netflix 1 Month",
    unit_price: str = "5.00",
    product_type: str = "cdk",
    hidden: bool = False,
) -> dict:
    return {
        "supplier_product_id": product_id,
        "id": product_id,
        "name": name,
        "supplier_cost": unit_price,
        "currency": "RESELLER_NATIVE",
        "availability": True,
        "category": "Streaming",
        "hidden_from_store": hidden,
        "reseller_product_type": product_type,
        "reseller_inputs": [],
        "reseller_delivery_instructions": None,
        "reseller_slug": "",
        "reseller_raw_unit_price": unit_price,
    }


class FakeInsightXSupplier:
    def __init__(self, products=None):
        self.products = products or [_insightx_product()]

    def get_products(self):
        return self.products


class FakeResellerSupplier:
    def __init__(self, products=None):
        self.products = products or [_reseller_product()]

    def get_products(self):
        return self.products


# ---------------------------------------------------------------------------
# Test: Two providers can coexist with the same supplier_product_id
# ---------------------------------------------------------------------------

class TestProviderCatalogIsolation:
    def test_same_product_id_creates_two_independent_rows(self, db):
        """Provider A and B can both have supplier_product_id='netflix-1m'.
        They must be two separate Product rows — never deduplicated.
        """
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        # Both providers have a product with the same external ID
        shared_id = "netflix-1m"
        ix_supplier = FakeInsightXSupplier([_insightx_product(shared_id, "Netflix InsightX")])
        res_supplier = FakeResellerSupplier([_reseller_product(shared_id, "Netflix Reseller", "4.00")])

        _sync_and_approve(CatalogService(db, ix_supplier, settings), db, provider_row=prov_a)
        _sync_and_approve(CatalogService(db, res_supplier, settings), db, provider_row=prov_b)

        products = db.query(Product).filter(Product.supplier_product_id == shared_id).all()
        assert len(products) == 2, (
            f"Expected 2 independent product rows for '{shared_id}', got {len(products)}"
        )

        slugs = {p.provider_id for p in products}
        assert slugs == {prov_a.id, prov_b.id}

    def test_syncing_provider_a_does_not_touch_provider_b_products(self, db):
        """Syncing InsightX must never update or delete Reseller API products."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        # Seed Provider B with one product
        res_supplier = FakeResellerSupplier([_reseller_product("res-only", "Reseller Exclusive")])
        _sync_and_approve(CatalogService(db, res_supplier, settings), db, provider_row=prov_b)

        b_product = db.query(Product).filter(
            Product.provider_id == prov_b.id,
            Product.supplier_product_id == "res-only",
        ).one()
        original_synced_at = b_product.last_synced_at

        # Now sync Provider A — should not touch Provider B's product
        ix_supplier = FakeInsightXSupplier([_insightx_product("ix-only", "InsightX Exclusive")])
        _sync_and_approve(CatalogService(db, ix_supplier, settings), db, provider_row=prov_a)

        db.refresh(b_product)
        assert b_product.last_synced_at == original_synced_at, (
            "Syncing Provider A must not update Provider B product timestamps"
        )

    def test_provider_a_and_b_prices_are_independent(self, db):
        """Provider A and B can have different prices for the same product ID."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        shared_id = "chatgpt-plus"
        # InsightX: 10 USDT × 50 EGP/USDT = 500 EGP cost
        ix_supplier = FakeInsightXSupplier([_insightx_product(shared_id, "ChatGPT InsightX")])
        # Reseller: 8 native × 55 = 440 EGP cost
        res_supplier = FakeResellerSupplier([_reseller_product(shared_id, "ChatGPT Reseller", "8.00")])

        _sync_and_approve(CatalogService(db, ix_supplier, settings), db, provider_row=prov_a)
        _sync_and_approve(CatalogService(db, res_supplier, settings), db, provider_row=prov_b)

        ix_product = db.query(Product).filter(
            Product.provider_id == prov_a.id,
            Product.supplier_product_id == shared_id,
        ).one()
        res_product = db.query(Product).filter(
            Product.provider_id == prov_b.id,
            Product.supplier_product_id == shared_id,
        ).one()

        # Prices must differ — they are independent
        assert ix_product.supplier_cost != res_product.supplier_cost, (
            "InsightX and Reseller must have independent supplier costs"
        )


# ---------------------------------------------------------------------------
# Test: RESELLER_NATIVE currency conversion
# ---------------------------------------------------------------------------

class TestResellerNativeCurrency:
    def test_reseller_product_unavailable_when_rate_zero(self, db):
        """If RESELLER_API_UNIT_PRICE_EGP_RATE=0, Reseller products sync but are unavailable."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        res_supplier = FakeResellerSupplier([_reseller_product("r1", "Spotify")])
        result = _sync_and_approve(CatalogService(db, res_supplier, settings), db, provider_row=prov_b)

        # Product is synced (fetched/updated) but unavailable
        assert result.fetched == 1
        assert result.saleable == 0
        assert result.unavailable == 1

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.availability is False, (
            "Product must be unavailable when reseller rate is 0 (fail-closed)"
        )

    def test_reseller_product_available_when_rate_configured(self, db):
        """When RESELLER_API_UNIT_PRICE_EGP_RATE>0, Reseller products are priced and available."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        # unit_price=5.00, rate=55 → cost = 275 EGP
        res_supplier = FakeResellerSupplier([_reseller_product("r2", "Spotify", "5.00")])
        result = _sync_and_approve(CatalogService(db, res_supplier, settings), db, provider_row=prov_b)

        assert result.saleable == 1

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.availability is True
        assert product.supplier_cost == Decimal("275.00"), (
            f"Expected 5.00 × 55 = 275.00, got {product.supplier_cost}"
        )

    def test_reseller_rate_change_makes_product_available_on_resync(self, db):
        """After configuring the rate and re-syncing, previously unavailable products become available."""
        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        product_raw = _reseller_product("r3", "Canva Pro", "10.00")

        # First sync: rate=0 → unavailable
        settings_no_rate = _make_settings(reseller_api_unit_price_egp_rate=0)
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([product_raw]), settings_no_rate), db, provider_row=prov_b)
        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.availability is False

        # Admin configures rate, re-syncs → available
        settings_with_rate = _make_settings(reseller_api_unit_price_egp_rate=60.0)
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([product_raw]), settings_with_rate), db, provider_row=prov_b)
        db.refresh(product)
        assert product.availability is True
        assert product.supplier_cost == Decimal("600.00")  # 10.00 × 60


# ---------------------------------------------------------------------------
# Test: team_invite products are hidden from store
# ---------------------------------------------------------------------------

class TestTeamInviteProducts:
    def test_team_invite_product_is_not_store_visible(self, db):
        """Products with hidden_from_store=True must have store_visible=False after sync."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        # team_invite product (hidden_from_store=True)
        team_product = _reseller_product("team-1", "ChatGPT Team", "20.00", "team_invite", hidden=True)
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([team_product]), settings), db, provider_row=prov_b)

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.store_visible is False, (
            "team_invite product must be store_visible=False (not purchasable via standard checkout)"
        )

    def test_cdk_product_is_store_visible_by_default(self, db):
        """Regular CDK products (hidden_from_store=False) get store_visible=True."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        cdk_product = _reseller_product("cdk-1", "Spotify", "3.00", "cdk", hidden=False)
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([cdk_product]), settings), db, provider_row=prov_b)

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.store_visible is True

    def test_team_invite_remains_hidden_after_resync(self, db):
        """Re-syncing must not flip store_visible back to True for team_invite products."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        team_product = _reseller_product("team-2", "GPT Team", "20.00", "team_invite", hidden=True)
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([team_product]), settings), db, provider_row=prov_b)

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.store_visible is False

        # Re-sync — should not flip visibility
        _sync_and_approve(CatalogService(db, FakeResellerSupplier([team_product]), settings), db, provider_row=prov_b)
        db.refresh(product)
        assert product.store_visible is False, "Re-sync must not reveal un-published team_invite product"

    def test_team_invite_published_by_admin_persists_across_resync(self, db):
        """When admin publishes a team_invite product (store_visible=True), subsequent syncs must NOT re-hide it."""
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)

        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)

        team_product = _reseller_product("team-3", "Claude Team", "30.00", "team_invite", hidden=True)
        catalog = CatalogService(db, FakeResellerSupplier([team_product]), settings)
        _sync_and_approve(catalog, db, provider_row=prov_b)

        product = db.query(Product).filter(Product.provider_id == prov_b.id).one()
        assert product.store_visible is False

        # Admin explicitly publishes product
        catalog.set_product_visibility(product.id, visible=True, admin_telegram_id=999)
        db.refresh(product)
        assert product.store_visible is True

        # Re-sync from supplier — must preserve store_visible=True
        _sync_and_approve(catalog, db, provider_row=prov_b)
        db.refresh(product)
        assert product.store_visible is True, "Re-sync must not clobber admin's publish decision"


# ---------------------------------------------------------------------------
# Test: CatalogSyncResult.provider_slug
# ---------------------------------------------------------------------------

class TestCatalogSyncResultProviderSlug:
    def test_result_has_insightx_slug(self, db):
        settings = _make_settings()
        prov = _seed_provider(db, "insightx", "InsightX Store", 1)
        supplier = FakeInsightXSupplier([_insightx_product()])
        result = CatalogService(db, supplier, settings).sync(provider_row=prov)
        assert result.provider_slug == "insightx"

    def test_result_has_reseller_slug(self, db):
        settings = _make_settings(reseller_api_unit_price_egp_rate=55.0)
        prov_a = _seed_provider(db, "insightx", "InsightX Store", 1)
        prov_b = _seed_provider(db, "reseller", "Reseller API", 2)
        supplier = FakeResellerSupplier([_reseller_product()])
        result = CatalogService(db, supplier, settings).sync(provider_row=prov_b)
        assert result.provider_slug == "reseller"


# ---------------------------------------------------------------------------
# Test: Backward compat — sync() with no provider_row defaults to InsightX
# ---------------------------------------------------------------------------

class TestBackwardCompatibility:
    def test_sync_without_provider_row_uses_insightx(self, db):
        """Existing callers that do not pass provider_row still work as InsightX-only."""
        settings = _make_settings()
        supplier = FakeInsightXSupplier([_insightx_product("compat-1", "Compat Product")])
        result = _sync_and_approve(CatalogService(db, supplier, settings), db)  # no provider_row

        assert result.provider_slug == "insightx"

        # Product must be linked to InsightX (provider_id=1)
        product = db.query(Product).filter(Product.supplier_product_id == "compat-1").one()
        assert product.provider_id == 1

    def test_sync_idempotent_for_insightx(self, db):
        """Syncing the same InsightX product twice does not create duplicate rows."""
        settings = _make_settings()
        prov = _seed_provider(db, "insightx", "InsightX Store", 1)
        supplier = FakeInsightXSupplier([_insightx_product("ix-idem", "Idem Product")])

        _sync_and_approve(CatalogService(db, supplier, settings), db, provider_row=prov)
        _sync_and_approve(CatalogService(db, supplier, settings), db, provider_row=prov)

        count = db.query(Product).filter(
            Product.provider_id == prov.id,
            Product.supplier_product_id == "ix-idem",
        ).count()
        assert count == 1, "Syncing the same product twice must not create duplicate rows"


# ---------------------------------------------------------------------------
# Test: product_metadata includes provider_slug
# ---------------------------------------------------------------------------

class TestProductMetadataProviderSlug:
    def test_metadata_contains_provider_slug(self, db):
        settings = _make_settings()
        prov = _seed_provider(db, "insightx", "InsightX Store", 1)
        supplier = FakeInsightXSupplier([_insightx_product("meta-1")])
        _sync_and_approve(CatalogService(db, supplier, settings), db, provider_row=prov)

        product = db.query(Product).filter(
            Product.provider_id == prov.id,
            Product.supplier_product_id == "meta-1",
        ).one()
        assert product.product_metadata.get("provider_slug") == "insightx"

