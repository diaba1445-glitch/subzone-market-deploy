"""Production-grade fail-closed supplier capacity and order preflight tests.

Covers:
- Test A: Healthy supplier
- Test B: Supplier balance zero
- Test C: CRITICAL REGRESSION — Supplier API fails + fail_closed=True + stale cache exists
- Test D: Supplier API fails + fail_closed=True + no cache
- Test E: Fail-open compatibility — Supplier API fails + fail_closed=False + stale cache
- Test F: Configured production supplier — balance != 999999, capacity = 0
- Test G: start_checkout blocks unverified supplier
- Test H: complete_wallet_checkout blocks unverified supplier without wallet debit
- Test I: create_payment_for_checkout blocks unverified supplier without payment creation
- Test J: Supplier recovery — becomes purchasable again without DB changes
- Test K: Multi-provider isolation — InsightX outage does not block Reseller
- Test L: Reseller compatibility preserved
- Test M: Unexpected programming exceptions are not silently swallowed
- Test N: Healthy cached snapshot remains unmutated after subsequent failure
- Test O: Failed live recheck does not blank the browsing catalog
- Test P: Browse re-verifies after a failed live recheck with an expired cache
- Test Q: Real outage still fails closed for browsing
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Base, Category, CheckoutSession, Order, Payment, Product, Provider, User, UserWallet
from app.providers.base import ProviderError, SupplierOrderResult
from app.services.capacity import CapacitySnapshot, SupplierCapacityService
from app.services.orders import CheckoutError, OrderService
from app.services.wallet_service import WalletService


@pytest.fixture(autouse=True)
def clean_cache():
    """Reset capacity cache before and after every test."""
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


def _make_settings(**kwargs) -> Settings:
    defaults = {
        "app_env": "production",
        "preflight_supplier_balance_check": True,
        "preflight_supplier_balance_fail_closed": True,
        "insightx_api_base_url": "https://api.insightxpro.store",
        "insightx_api_key": "test_insightx_key",
        "insightx_usdt_to_customer_rate": 50.0,
        "reseller_api_base_url": "https://reseller-api.example.com",
        "reseller_api_key": "test_reseller_key",
        "reseller_api_unit_price_egp_rate": 50.0,
        "payment_gateway_fee_percent": 3.0,
    }
    defaults.update(kwargs)
    return Settings(**defaults)


def _seed_products(db: Session) -> tuple[Product, Product, User]:
    # Providers
    p1 = db.query(Provider).filter_by(id=1).first()
    if not p1:
        p1 = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
        db.add(p1)
    p2 = db.query(Provider).filter_by(id=2).first()
    if not p2:
        p2 = Provider(id=2, slug="reseller", name="Reseller API", is_active=True)
        db.add(p2)

    cat = Category(slug="test-cat", name="Test Category", is_active=True)
    db.add(cat)
    db.flush()

    # InsightX product
    prod_ix = Product(
        supplier_product_id="IX-101",
        name="Gemini Pro (InsightX)",
        category_id=cat.id,
        provider_id=1,
        supplier_cost=Decimal("250.00"),  # 5 USDT * 50 rate
        customer_price=Decimal("350.00"),
        suggested_price=Decimal("350.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "5.00",
        },
    )
    db.add(prod_ix)

    # Reseller product
    prod_res = Product(
        supplier_product_id="RS-202",
        name="ChatGPT Pro (Reseller)",
        category_id=cat.id,
        provider_id=2,
        supplier_cost=Decimal("200.00"),
        customer_price=Decimal("300.00"),
        suggested_price=Decimal("300.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        product_metadata={
            "reseller_product_type": "cdk",
            "reseller_slug": "chatgpt-pro",
            "reseller_raw_unit_price": "4.00",
            "supplier_currency": "USD",
            "supplier_source_cost": "4.00",
        },
    )
    db.add(prod_res)

    user = User(
        telegram_user_id=123456789,
        username="buyer_user",
        first_name="Buyer",
        language_code="en",
    )
    db.add(user)
    db.commit()

    return prod_ix, prod_res, user


# ---------------------------------------------------------------------------
# Test A: Healthy supplier
# ---------------------------------------------------------------------------
def test_a_healthy_supplier(db):
    """balance = 20 USDT, cost = 5 USDT, stock = 10 -> avail = 4, is_purchasable = True."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings()

    mock_provider = MagicMock()
    mock_provider.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_provider.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 10, "available": True, "price_usdt": "5.00"}
    ]

    svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
    cap = svc.get_product_capacity(prod_ix, live=True)

    assert cap.available_quantity == 4
    assert cap.is_purchasable is True
    assert cap.balance_usdt == Decimal("20.00")
    assert cap.supplier_available is True


# ---------------------------------------------------------------------------
# Test B: Supplier balance zero
# ---------------------------------------------------------------------------
def test_b_supplier_balance_zero(db):
    """balance = 0 USDT -> avail = 0, is_purchasable = False."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings()

    mock_provider = MagicMock()
    mock_provider.get_balance.return_value = {"balance": "0.00", "currency": "USDT"}
    mock_provider.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 10, "available": True, "price_usdt": "5.00"}
    ]

    svc = SupplierCapacityService(db, settings, supplier_provider=mock_provider)
    cap = svc.get_product_capacity(prod_ix, live=True)

    assert cap.available_quantity == 0
    assert cap.is_purchasable is False
    assert cap.balance_usdt == Decimal("0.00")


# ---------------------------------------------------------------------------
# Test C: CRITICAL REGRESSION — Supplier fails + fail_closed=True + stale cache
# ---------------------------------------------------------------------------
def test_c_critical_regression_stale_cache_rejected_under_fail_closed(db):
    """Previous balance = 20 USDT in cache. Supplier now fails with 404.

    fail_closed=True MUST NOT use stale cache. available_quantity = 0, is_purchasable = False.
    """
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # 1. Healthy query populates cache with 20.00 USDT
    mock_healthy = MagicMock()
    mock_healthy.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_healthy.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 10, "available": True, "price_usdt": "5.00"}
    ]
    svc_healthy = SupplierCapacityService(db, settings, supplier_provider=mock_healthy)
    cap_before = svc_healthy.get_product_capacity(prod_ix, live=True)
    assert cap_before.available_quantity == 4
    assert cap_before.is_purchasable is True

    # 2. Supplier goes down (404 ProviderError)
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError(
        "InsightX rejected request", status_code=404, raw={"message": "Application not found"}
    )
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=mock_failing)

    # Live verification at order or capacity time
    cap_after = svc_failing.get_product_capacity(prod_ix, live=True)

    # CRITICAL INVARIANT: stale cache is rejected
    assert cap_after.available_quantity == 0
    assert cap_after.is_purchasable is False
    assert cap_after.balance_usdt == Decimal("0")
    assert "fail-closed" in (cap_after.reason or "").lower()


# ---------------------------------------------------------------------------
# Test D: Supplier API fails + fail_closed=True + no cache
# ---------------------------------------------------------------------------
def test_d_supplier_fails_no_cache_fail_closed(db):
    """Supplier fails on cold start (no cached snapshot). capacity = 0, is_purchasable = False."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("Connection refused", status_code=503)

    svc = SupplierCapacityService(db, settings, supplier_provider=mock_failing)
    cap = svc.get_product_capacity(prod_ix, live=True)

    assert cap.available_quantity == 0
    assert cap.is_purchasable is False
    assert cap.balance_usdt == Decimal("0")


# ---------------------------------------------------------------------------
# Test E: Fail-open compatibility — Supplier fails + fail_closed=False + stale cache
# ---------------------------------------------------------------------------
def test_e_fail_open_preserves_graceful_degradation(db):
    """When fail_closed=False, stale cached capacity is reused on supplier error."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=False)

    # Populate cache
    mock_healthy = MagicMock()
    mock_healthy.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_healthy.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 10, "available": True, "price_usdt": "5.00"}
    ]
    svc_healthy = SupplierCapacityService(db, settings, supplier_provider=mock_healthy)
    svc_healthy.get_product_capacity(prod_ix, live=True)

    # Supplier fails, but fail_closed is False -> fallback to stale cache
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("Temporary 500 error", status_code=500)
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=mock_failing)
    cap_fallback = svc_failing.get_product_capacity(prod_ix, live=True)

    assert cap_fallback.available_quantity == 4
    assert cap_fallback.is_purchasable is True
    assert cap_fallback.balance_usdt == Decimal("20.00")


# ---------------------------------------------------------------------------
# Test F: Configured production supplier outage does NOT get 999999
# ---------------------------------------------------------------------------
def test_f_configured_production_supplier_does_not_get_999999(db):
    """A configured supplier with no snapshot must NOT receive Decimal('999999')."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)
    assert settings.supplier_is_configured() is True

    svc = SupplierCapacityService(db, settings)
    # Directly pass snapshot=None to _compute_product_capacity_from_snapshot
    cap = svc._compute_product_capacity_from_snapshot(prod_ix, None)

    assert cap.balance_usdt == Decimal("0")
    assert cap.balance_usdt != Decimal("999999")
    assert cap.available_quantity == 0
    assert cap.is_purchasable is False


# ---------------------------------------------------------------------------
# Test G: start_checkout hard gate
# ---------------------------------------------------------------------------
def test_g_start_checkout_blocks_unverified_supplier(db):
    """start_checkout raises CheckoutError if supplier is unavailable."""
    prod_ix, _, user = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("404 Application not found", status_code=404)

    order_svc = OrderService(db, settings, supplier_provider=mock_failing)

    with pytest.raises(CheckoutError) as exc_info:
        order_svc.start_checkout(user.telegram_user_id, prod_ix.id, quantity=1)

    assert "temporarily out of stock or unavailable" in str(exc_info.value)

    # Invariant: Zero checkout sessions and zero orders created
    assert db.query(CheckoutSession).count() == 0
    assert db.query(Order).count() == 0


# ---------------------------------------------------------------------------
# Test H: complete_wallet_checkout hard gate (no wallet debit, no fulfillment)
# ---------------------------------------------------------------------------
def test_h_complete_wallet_checkout_blocks_unverified_supplier(db):
    """complete_wallet_checkout blocks payment without deducting wallet funds."""
    prod_ix, _, user = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # Credit user wallet with 1000 EGP
    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(user.id, "EGP")
    wallet_svc.credit(wallet.id, Decimal("1000.00"), type="ADMIN_CREDIT", reference_type="ADMIN", reference_id="1")

    # Start checkout initially when healthy
    mock_healthy = MagicMock()
    mock_healthy.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_healthy.get_products.return_value = []
    order_svc_healthy = OrderService(db, settings, supplier_provider=mock_healthy)
    session = order_svc_healthy.start_checkout(user.telegram_user_id, prod_ix.id, quantity=1)
    order_svc_healthy.set_checkout_payment_details(session.id, "subzone_wallet")

    # Supplier goes down BEFORE wallet confirmation
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("InsightX down", status_code=404)
    order_svc_failing = OrderService(db, settings, supplier_provider=mock_failing)

    with pytest.raises(CheckoutError):
        order_svc_failing.checkout_with_wallet(session.id)

    # Invariant: Wallet was NOT debited
    wallet_refreshed = db.get(UserWallet, wallet.id)
    assert wallet_refreshed.balance == Decimal("1000.00")
    # Invariant: Zero fulfilled or completed orders
    assert db.query(Order).count() == 0


# ---------------------------------------------------------------------------
# Test I: create_payment_for_checkout hard gate (no external payment link)
# ---------------------------------------------------------------------------
def test_i_create_payment_blocks_unverified_supplier(db):
    """create_order_from_checkout blocks payment gateway request."""
    prod_ix, _, user = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # Healthy start
    mock_healthy = MagicMock()
    mock_healthy.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_healthy.get_products.return_value = []
    order_svc_healthy = OrderService(db, settings, supplier_provider=mock_healthy)
    session = order_svc_healthy.start_checkout(user.telegram_user_id, prod_ix.id, quantity=1)
    order_svc_healthy.set_checkout_payment_details(session.id, "vf_cash")

    # Supplier fails at payment creation time
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("InsightX down", status_code=404)
    order_svc_failing = OrderService(db, settings, supplier_provider=mock_failing)

    with pytest.raises(CheckoutError):
        order_svc_failing.create_order_from_checkout(session.id, "01012345678")

    # Invariant: Zero payments created
    assert db.query(Payment).count() == 0


# ---------------------------------------------------------------------------
# Test J: Supplier recovery
# ---------------------------------------------------------------------------
def test_j_supplier_recovery_without_db_changes(db):
    """When supplier recovers, products immediately become purchasable again without DB edits."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # 1. Outage phase
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("Outage", status_code=503)
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=mock_failing)
    cap_outage = svc_failing.get_product_capacity(prod_ix, live=True)
    assert cap_outage.is_purchasable is False

    # DB state remains intact
    prod_db = db.get(Product, prod_ix.id)
    assert prod_db.availability is True
    assert prod_db.is_active is True

    # 2. Recovery phase
    mock_recovered = MagicMock()
    mock_recovered.get_balance.return_value = {"balance": "50.00", "currency": "USDT"}
    mock_recovered.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 5, "available": True, "price_usdt": "5.00"}
    ]
    svc_recovered = SupplierCapacityService(db, settings, supplier_provider=mock_recovered)
    cap_recovered = svc_recovered.get_product_capacity(prod_ix, live=True)

    assert cap_recovered.is_purchasable is True
    assert cap_recovered.available_quantity == 5


# ---------------------------------------------------------------------------
# Test K: Multi-provider isolation
# ---------------------------------------------------------------------------
def test_k_multi_provider_isolation(db):
    """InsightX outage blocks InsightX products, while Reseller products remain purchasable."""
    prod_ix, prod_res, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # Mock provider that fails for InsightX, succeeds for Reseller
    mock_provider = MagicMock()

    def get_balance_side_effect():
        # Distinguish by which slug is being requested if inspectable, or seed separate snapshots
        return {"balance": "100.00"}

    # Seed healthy Reseller snapshot
    SupplierCapacityService._cached_snapshots["reseller"] = CapacitySnapshot(
        balance_usdt=Decimal("100.00"),
        supplier_products={"RS-202": {"stock": 10, "available": True, "price_native": Decimal("4.00")}},
        timestamp=time.time(),
        is_healthy=True,
    )

    # InsightX fails
    mock_ix = MagicMock()
    mock_ix.get_balance.side_effect = ProviderError("InsightX 404", status_code=404)
    svc = SupplierCapacityService(db, settings, supplier_provider=mock_ix)

    cap_ix = svc.get_product_capacity(prod_ix, live=True)
    cap_res = svc.get_product_capacity(prod_res, live=False)

    assert cap_ix.is_purchasable is False
    assert cap_ix.available_quantity == 0

    assert cap_res.is_purchasable is True
    assert cap_res.available_quantity == 10


# ---------------------------------------------------------------------------
# Test L: Reseller compatibility preserved
# ---------------------------------------------------------------------------
def test_l_reseller_preflight_compatibility(db):
    """Reseller products use native currency and preserve isolated cache slots."""
    _, prod_res, _ = _seed_products(db)
    settings = _make_settings()

    mock_reseller = MagicMock()
    mock_reseller.get_balance.return_value = {"balance": "50.00"}
    mock_reseller.get_products.return_value = [
        {"supplier_product_id": "RS-202", "stock": 8, "available": True, "price_native": Decimal("4.00")}
    ]

    svc = SupplierCapacityService(db, settings, supplier_provider=mock_reseller)
    cap = svc.get_product_capacity(prod_res, live=True)

    assert cap.is_purchasable is True
    assert cap.available_quantity == 8
    assert "reseller" in SupplierCapacityService._cached_snapshots
    assert "insightx" not in SupplierCapacityService._cached_snapshots


# ---------------------------------------------------------------------------
# Test M: Unexpected programming exceptions are NOT silently swallowed
# ---------------------------------------------------------------------------
def test_m_unexpected_programming_errors_not_swallowed(db):
    """AttributeError, TypeError, KeyError inside supplier adapter are re-raised."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    mock_buggy = MagicMock()
    mock_buggy.get_balance.side_effect = AttributeError("'NoneType' object has no attribute 'get'")

    svc = SupplierCapacityService(db, settings, supplier_provider=mock_buggy)

    with pytest.raises(AttributeError):
        svc.get_capacity_snapshot(force_refresh=True)


# ---------------------------------------------------------------------------
# Test N: No stale snapshot mutation
# ---------------------------------------------------------------------------
def test_n_healthy_cached_snapshot_remains_unmutated_after_failure(db):
    """A subsequent supplier failure must NOT mutate the healthy cached snapshot object in-place."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)

    # 1. Healthy query
    mock_healthy = MagicMock()
    mock_healthy.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock_healthy.get_products.return_value = []
    svc_healthy = SupplierCapacityService(db, settings, supplier_provider=mock_healthy)
    healthy_snap = svc_healthy.get_capacity_snapshot(force_refresh=True)
    assert healthy_snap.is_healthy is True
    assert healthy_snap.balance_usdt == Decimal("20.00")

    # 2. Subsequent failure
    mock_failing = MagicMock()
    mock_failing.get_balance.side_effect = ProviderError("InsightX down", status_code=503)
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=mock_failing)
    outage_snap = svc_failing.get_capacity_snapshot(force_refresh=True)

    # Outage snapshot is unhealthy
    assert outage_snap.is_healthy is False
    assert outage_snap.is_unreachable is True
    assert outage_snap.balance_usdt == Decimal("0")

    # CRITICAL: Healthy cached snapshot remains pristine and unchanged
    cached_in_store = SupplierCapacityService._cached_snapshots["insightx"]
    assert cached_in_store is healthy_snap
    assert cached_in_store.is_healthy is True
    assert cached_in_store.is_unreachable is False
    assert cached_in_store.balance_usdt == Decimal("20.00")


# ---------------------------------------------------------------------------
# Test O: A failed live recheck blocks only its own caller
# ---------------------------------------------------------------------------
def _healthy_mock() -> MagicMock:
    mock = MagicMock()
    mock.get_balance.return_value = {"balance": "20.00", "currency": "USDT"}
    mock.get_products.return_value = [
        {"supplier_product_id": "IX-101", "stock": 10, "available": True, "price_usdt": "5.00"}
    ]
    return mock


def _failing_mock() -> MagicMock:
    mock = MagicMock()
    mock.get_balance.side_effect = ProviderError("Temporary blip", status_code=503)
    return mock


def test_o_failed_live_check_does_not_blank_browsing_catalog(db):
    """One failed checkout recheck must not show the whole catalog as out of stock."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)
    SupplierCapacityService(db, settings, supplier_provider=_healthy_mock()).get_product_capacity(prod_ix, live=True)

    svc_failing = SupplierCapacityService(db, settings, supplier_provider=_failing_mock())
    assert svc_failing.get_product_capacity(prod_ix, live=True).is_purchasable is False

    browse_cap = svc_failing.get_product_capacity(prod_ix, live=False)
    assert browse_cap.is_purchasable is True
    assert browse_cap.available_quantity == 4


def test_p_browse_refreshes_after_failed_live_check_with_expired_cache(db):
    """With an expired cache, browsing re-verifies instead of waiting out an outage entry."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)
    SupplierCapacityService(db, settings, supplier_provider=_healthy_mock()).get_product_capacity(prod_ix, live=True)
    SupplierCapacityService._cached_snapshots["insightx"].timestamp -= 60

    svc_failing = SupplierCapacityService(db, settings, supplier_provider=_failing_mock())
    assert svc_failing.get_product_capacity(prod_ix, live=True).is_purchasable is False

    svc_recovered = SupplierCapacityService(db, settings, supplier_provider=_healthy_mock())
    assert svc_recovered.get_product_capacity(prod_ix, live=False).is_purchasable is True


def test_q_real_outage_still_fails_closed_for_browsing(db):
    """A browse refresh that fails after the cache expires still zeroes capacity."""
    prod_ix, _, _ = _seed_products(db)
    settings = _make_settings(preflight_supplier_balance_fail_closed=True)
    SupplierCapacityService(db, settings, supplier_provider=_healthy_mock()).get_product_capacity(prod_ix, live=True)
    SupplierCapacityService._cached_snapshots["insightx"].timestamp -= 60

    failing = _failing_mock()
    svc_failing = SupplierCapacityService(db, settings, supplier_provider=failing)
    assert svc_failing.get_product_capacity(prod_ix, live=False).is_purchasable is False

    # Outage entry is honoured, so browsing does not re-hit a down supplier.
    assert svc_failing.get_product_capacity(prod_ix, live=False).is_purchasable is False
    assert failing.get_balance.call_count == 1
