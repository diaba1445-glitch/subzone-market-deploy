"""Phase 0.8A — Admin manual price override tests.

Tests (8 required by spec):
  1. No override → calculated (suggested) price is used
  2. Manual override → override becomes final price
  3. Clearing override → returns to calculated price
  4. Profitable manual override → accepted
  5. Unprofitable manual override → rejected
  6. Historical orders remain unchanged when price changes
  7. Gateway fee still included in profitability check
  8. Minimum profit still enforced on override

Additional correctness tests:
  9.  resolve_final_price priority order (override > suggested > customer_price)
  10. Catalog sync sets suggested_price on every run
  11. Catalog sync applies override price correctly (override survives re-sync)
  12. Override blocked when gateway fee unconfigured (fail_closed)
  13. Admin breakdown shows all 7 required fields
  14. Checkout uses resolve_final_price (override flows into order snapshot)
  15. Clearing override when no suggested_price leaves customer_price unchanged
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.config import Settings
from app.models import Category, Order, Payment, Product, User
from app.pricing import money
from app.providers.base import PaymentCreateResult, PaymentStatusResult, SupplierOrderResult
from app.services.catalog import CatalogService, resolve_final_price
from app.services.fulfillment import FulfillmentService
from app.services.orders import CheckoutError, OrderService


# ---------------------------------------------------------------------------
# Helpers / Fakes
# ---------------------------------------------------------------------------

def _settings(
    fee_percent: float = 3.0,
    fail_closed: bool = True,
    min_profit: float = 50.0,
    markup_type: str = "percentage",
    markup_value: float = 20.0,
) -> Settings:
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type=markup_type,
        default_markup_value=Decimal(str(markup_value)),
        payment_gateway_fee_percent=fee_percent,
        default_payment_fee_percent=fee_percent,
        gateway_fee_fail_closed=fail_closed,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=min_profit,
    )


class FakeCatalogSupplier:
    """EGP-native supplier (no USDT conversion needed)."""
    def __init__(self, cost: str = "100.00"):
        self._cost = cost

    def get_products(self):
        return [{
            "id": "p-catalog-1",
            "name": "Test Product",
            "cost": self._cost,
            "category": "Digital",
            "currency": "EGP",
            "availability": True,
        }]


class FakePaymentProvider:
    def create_payment(self, **kwargs):
        return PaymentCreateResult("tx-1", "SH-1", "pending", kwargs["amount"], "ok", {})

    def get_payment_status(self, *, transaction_id):
        return PaymentStatusResult(transaction_id, "SH-1", "completed", Decimal("20.00"), {})


class FakeSupplier:
    def create_order(self, product_id, quantity, idempotency_key, **kwargs):
        return SupplierOrderResult("sup-1", "COMPLETED", {"codes": ["CODE-X"], "code_count": 1}, {})

    def get_order(self, order_id):
        return SupplierOrderResult(order_id, "COMPLETED", {"codes": ["CODE-X"], "code_count": 1}, {})


def _seed_product(db, supplier_cost: Decimal = Decimal("100"), customer_price: Decimal = Decimal("120")) -> Product:
    category = Category(slug="digital", name="Digital")
    product = Product(
        supplier_product_id="p-manual-1",
        name="Manual Price Product",
        category=category,
        supplier_cost=supplier_cost,
        customer_price=customer_price,
        suggested_price=customer_price,
        currency="EGP",
        availability=True,
        is_active=True,
        product_metadata={},
    )
    db.add_all([category, product])
    db.commit()
    return product


def _seed_checkout(db, settings, product: Product, user_id: int = 100) -> Order:
    user = User(
        telegram_user_id=user_id,
        first_name="T",
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    db.add(user)
    db.commit()
    svc = OrderService(db, settings)
    session = svc.start_checkout(user_id, product.id)
    svc.set_checkout_payment_details(session.id, "vf_cash")
    order = svc.create_order_from_checkout(session.id, "01012345678")
    return order


# ===========================================================================
# Test 1 — No override → calculated (suggested) price is used
# ===========================================================================

def test_no_override_uses_suggested_price(db):
    """resolve_final_price returns suggested_price when no override is set."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = None
    db.commit()

    assert resolve_final_price(product) == Decimal("120.00")


def test_no_suggested_price_falls_back_to_customer_price(db):
    """resolve_final_price falls back to customer_price when suggested_price is NULL (legacy)."""
    product = _seed_product(db)
    product.suggested_price = None
    product.customer_price_override_egp = None
    product.customer_price = Decimal("115.00")
    db.commit()

    assert resolve_final_price(product) == Decimal("115.00")


# ===========================================================================
# Test 2 — Manual override → override becomes final price
# ===========================================================================

def test_manual_override_becomes_final_price(db, settings):
    """set_price_override() stores the override and resolve_final_price returns it."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    updated, bd = catalog.set_price_override(product.id, Decimal("199"))

    db.refresh(product)
    assert money(product.customer_price_override_egp) == Decimal("199.00")
    assert resolve_final_price(product) == Decimal("199.00")
    # suggested_price is unchanged
    assert money(product.suggested_price) == Decimal("120.00")


# ===========================================================================
# Test 3 — Clearing override → returns to calculated price
# ===========================================================================

def test_clearing_override_reverts_to_suggested_price(db, settings):
    """clear_price_override() removes the override and uses suggested_price."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    product.customer_price = Decimal("199")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    catalog.clear_price_override(product.id)

    db.refresh(product)
    assert product.customer_price_override_egp is None
    # customer_price should be reverted to suggested_price
    assert money(product.customer_price) == Decimal("120.00")
    assert resolve_final_price(product) == Decimal("120.00")


def test_clearing_nonexistent_override_is_safe(db, settings):
    """Clearing an override when none is set is a no-op."""
    product = _seed_product(db)
    product.customer_price_override_egp = None
    product.suggested_price = Decimal("120")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    CatalogService(db, FakeCatalogSupplier(), s).clear_price_override(product.id)
    db.refresh(product)
    assert product.customer_price_override_egp is None
    assert money(product.customer_price) == Decimal("120.00")


# ===========================================================================
# Test 4 — Profitable manual override → accepted
# ===========================================================================

def test_profitable_override_accepted(db, settings):
    """An override price that yields profit >= min_profit is accepted."""
    # supplier_cost=100, fee=3%, min_profit=10
    # override=150: fee=4.50, profit=150-100-4.50=45.50 >= 10 ✓
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    s = _settings(fee_percent=3.0, min_profit=10.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    product_updated, bd = catalog.set_price_override(product.id, Decimal("150"))

    assert bd.is_profitable is True
    assert bd.actual_profit >= Decimal("10")
    db.refresh(product)
    assert money(product.customer_price_override_egp) == Decimal("150.00")


# ===========================================================================
# Test 5 — Unprofitable manual override → rejected
# ===========================================================================

def test_unprofitable_override_rejected(db, settings):
    """An override price below min_profit threshold raises ValueError."""
    # supplier_cost=100, fee=3%, min_profit=50
    # override=110: fee=3.30, profit=110-100-3.30=6.70 < 50 → REJECTED
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    s = _settings(fee_percent=3.0, min_profit=50.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)

    with pytest.raises(ValueError, match="unprofitable"):
        catalog.set_price_override(product.id, Decimal("110"))

    # Override must NOT be stored
    db.refresh(product)
    assert product.customer_price_override_egp is None


def test_override_below_gateway_minimum_rejected(db, settings):
    """An override below the 5 EGP gateway minimum raises ValueError."""
    product = _seed_product(db, supplier_cost=Decimal("2"), customer_price=Decimal("8"))
    s = _settings(fee_percent=3.0, min_profit=0.0)
    catalog = CatalogService(db, FakeCatalogSupplier("2.00"), s)

    with pytest.raises(ValueError, match="gateway minimum"):
        catalog.set_price_override(product.id, Decimal("3"))

    db.refresh(product)
    assert product.customer_price_override_egp is None


# ===========================================================================
# Test 6 — Historical orders remain unchanged when price changes
# ===========================================================================

def test_historical_order_snapshot_unchanged_after_override(db, settings):
    """Changing or clearing the override must not alter existing Order snapshots."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    order = _seed_checkout(db, s, product)
    db.refresh(order)

    original_customer_price_egp = order.customer_price_egp
    original_profit_egp = order.profit_egp
    original_gateway_fee_egp = order.gateway_fee_egp

    # Set an override AFTER the order was placed
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    catalog.set_price_override(product.id, Decimal("199"))
    db.refresh(order)

    # Order financial snapshot must be unchanged
    assert order.customer_price_egp == original_customer_price_egp, "snapshot must be immutable"
    assert order.profit_egp == original_profit_egp, "snapshot profit must be immutable"
    assert order.gateway_fee_egp == original_gateway_fee_egp, "snapshot fee must be immutable"


def test_historical_order_snapshot_unchanged_after_clear(db, settings):
    """Clearing the override must not alter existing Order snapshots."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("199"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    order = _seed_checkout(db, s, product, user_id=200)
    db.refresh(order)

    original_customer_price_egp = order.customer_price_egp
    original_profit_egp = order.profit_egp

    # Clear override AFTER the order was placed
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    catalog.clear_price_override(product.id)
    db.refresh(order)

    assert order.customer_price_egp == original_customer_price_egp
    assert order.profit_egp == original_profit_egp


# ===========================================================================
# Test 7 — Gateway fee still included in profitability check
# ===========================================================================

def test_override_validation_includes_gateway_fee(db, settings):
    """set_price_override validates profit AFTER deducting gateway fee."""
    # supplier=100, fee=10%, min_profit=50
    # override=160: fee=16, profit=160-100-16=44 < 50 → REJECTED
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("200"))
    s = _settings(fee_percent=10.0, min_profit=50.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)

    with pytest.raises(ValueError, match="unprofitable"):
        catalog.set_price_override(product.id, Decimal("160"))

    # override=161+: fee=16.1, profit=161-100-16.1=44.9 < 50 → still rejected
    # override=170: fee=17, profit=170-100-17=53 >= 50 → ACCEPTED
    product_ok, bd = catalog.set_price_override(product.id, Decimal("170"))
    assert bd.is_profitable is True
    assert bd.actual_profit >= Decimal("50")


# ===========================================================================
# Test 8 — Minimum profit still enforced on override
# ===========================================================================

def test_min_profit_enforced_at_exact_boundary(db, settings):
    """Exactly at min_profit boundary: the override is accepted."""
    # supplier=100, fee=3%, min_profit=50
    # Need: profit = price - 100 - price*0.03 >= 50
    # price * 0.97 >= 150 → price >= 154.64
    # Try price=155: fee=4.65, profit=155-100-4.65=50.35 >= 50 → accepted
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("200"))
    s = _settings(fee_percent=3.0, min_profit=50.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)

    product_ok, bd = catalog.set_price_override(product.id, Decimal("155"))
    assert bd.is_profitable is True


def test_min_profit_boundary_rejects_just_below(db, settings):
    """Just below the min_profit boundary: the override is rejected."""
    # supplier=100, fee=3%, min_profit=50
    # price=154: fee=4.62, profit=154-100-4.62=49.38 < 50 → rejected
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("200"))
    s = _settings(fee_percent=3.0, min_profit=50.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)

    with pytest.raises(ValueError, match="unprofitable"):
        catalog.set_price_override(product.id, Decimal("154"))


# ===========================================================================
# Test 9 — resolve_final_price priority order
# ===========================================================================

def test_resolve_priority_override_beats_suggested(db):
    """Override wins over suggested_price when both are set."""
    product = _seed_product(db)
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    db.commit()
    assert resolve_final_price(product) == Decimal("199.00")


def test_resolve_priority_suggested_beats_customer_price(db):
    """suggested_price wins over customer_price when override is NULL."""
    product = _seed_product(db, customer_price=Decimal("115"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = None
    db.commit()
    assert resolve_final_price(product) == Decimal("120.00")


# ===========================================================================
# Test 10 — Catalog sync sets suggested_price
# ===========================================================================

def test_catalog_sync_sets_suggested_price(db, settings):
    """sync() stages new product and approval sets suggested_price."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    s = _settings(fee_percent=3.0, min_profit=0.0, markup_type="percentage", markup_value=20.0)
    catalog = CatalogService(db, FakeCatalogSupplier(cost="100.00"), s)
    catalog.sync()

    change = db.query(CatalogChange).first()
    assert change is not None
    CatalogApprovalService(db).approve_change(change.id)

    product = db.query(Product).first()
    assert product is not None
    assert product.suggested_price is not None, "sync() must set suggested_price"
    # cost=100, 20% markup=20, subtotal=120, 3% fee=3.60 → customer=123.60
    assert money(product.suggested_price) == Decimal("123.60")


def test_catalog_sync_does_not_overwrite_override(db, settings):
    """sync() must not clear an active override, but stages price proposal."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    s = _settings(fee_percent=3.0, min_profit=0.0, markup_type="percentage", markup_value=20.0)
    catalog = CatalogService(db, FakeCatalogSupplier(cost="100.00"), s)
    catalog.sync()

    change = db.query(CatalogChange).first()
    CatalogApprovalService(db).approve_change(change.id)

    product = db.query(Product).first()
    # Set an override after first sync
    product.customer_price_override_egp = Decimal("200")
    product.customer_price = Decimal("200")
    db.commit()

    # Re-sync should stage new proposal without modifying active override on Product
    catalog.sync()
    db.refresh(product)
    assert money(product.suggested_price) == Decimal("123.60"), "suggested_price preserved on Product"
    assert money(product.customer_price_override_egp) == Decimal("200.00"), "override must survive re-sync"
    assert money(product.customer_price) == Decimal("200.00"), "customer_price unchanged when override active"


# ===========================================================================
# Test 11 — Checkout uses resolve_final_price (override snapshot)
# ===========================================================================

def test_checkout_uses_override_price_in_snapshot(db, settings):
    """When an override is active, create_order_from_checkout snapshots the override price."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("199"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    order = _seed_checkout(db, s, product, user_id=300)
    db.refresh(order)

    # Order must use the override price, not suggested_price
    assert order.customer_price == Decimal("199.00")
    assert order.customer_amount == Decimal("199.00")
    # Financial snapshot reflects override price
    assert order.customer_price_egp == Decimal("199.00")
    # Gateway fee computed from override price
    expected_fee = money(Decimal("199") * Decimal("3") / Decimal("100"))
    assert order.gateway_fee_egp == expected_fee


# ===========================================================================
# Test 12 — Override blocked when gateway fee unconfigured
# ===========================================================================

def test_override_blocked_when_gateway_fee_unconfigured(db, settings):
    """set_price_override raises ValueError when gateway fee is UNKNOWN."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    s = _settings(fee_percent=0, fail_closed=True)  # fee UNKNOWN
    catalog = CatalogService(db, FakeCatalogSupplier(), s)

    with pytest.raises(ValueError, match="gateway fee"):
        catalog.set_price_override(product.id, Decimal("199"))


# ===========================================================================
# Test 13 — Admin breakdown shows all 7 required fields
# ===========================================================================

def test_admin_breakdown_contains_all_required_fields(db, settings):
    """get_price_breakdown_for_admin() returns all required pricing fields."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    catalog = CatalogService(db, FakeCatalogSupplier(), s)
    info = catalog.get_price_breakdown_for_admin(product.id)

    required_keys = {
        "supplier_cost_egp",
        "suggested_price_egp",
        "override_price_egp",
        "final_customer_price_egp",
        "estimated_gateway_fee_egp",
        "expected_profit_egp",
        "profit_margin_pct",
    }
    assert required_keys <= info.keys(), f"Missing keys: {required_keys - info.keys()}"
    assert info["supplier_cost_egp"] == Decimal("100.00")
    assert info["override_active"] is False
    assert info["final_customer_price_egp"] == Decimal("120.00")


def test_admin_breakdown_reflects_active_override(db, settings):
    """get_price_breakdown_for_admin() shows override as active when set."""
    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("199"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    db.commit()

    s = _settings(fee_percent=3.0, min_profit=5.0)
    info = CatalogService(db, FakeCatalogSupplier(), s).get_price_breakdown_for_admin(product.id)

    assert info["override_active"] is True
    assert info["override_price_egp"] == Decimal("199.00")
    assert info["final_customer_price_egp"] == Decimal("199.00")
    # Supplier cost never exposed from final price
    assert info["supplier_cost_egp"] == Decimal("100.00")
    assert info["expected_profit_egp"] > Decimal("0")


# ===========================================================================
# Test 14 — Non-existent product raises ValueError
# ===========================================================================

def test_set_price_override_on_missing_product_raises(db, settings):
    s = _settings(fee_percent=3.0, min_profit=5.0)
    with pytest.raises(ValueError, match="not found"):
        CatalogService(db, FakeCatalogSupplier(), s).set_price_override(9999, Decimal("199"))


def test_clear_price_override_on_missing_product_raises(db, settings):
    s = _settings(fee_percent=3.0, min_profit=5.0)
    with pytest.raises(ValueError, match="not found"):
        CatalogService(db, FakeCatalogSupplier(), s).clear_price_override(9999)


def test_admin_breakdown_on_missing_product_raises(db, settings):
    s = _settings(fee_percent=3.0, min_profit=5.0)
    with pytest.raises(ValueError, match="not found"):
        CatalogService(db, FakeCatalogSupplier(), s).get_price_breakdown_for_admin(9999)
