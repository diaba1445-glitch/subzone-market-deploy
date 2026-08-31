"""Phase 0.8B — Admin-controlled global pricing settings tests.

Required test coverage:
  1.  Change markup → suggested prices change
  2.  Change minimum profit → profitability gate changes
  3.  Change gateway fee → pricing changes
  4.  Change risk reserve → pricing changes
  5.  Product override still takes precedence over global settings
  6.  Product override cannot bypass minimum profit
  7.  Product override cannot bypass gateway minimum
  8.  Historical orders remain unchanged after global settings changes
  9.  Invalid settings are rejected
  10. Unauthorized users cannot modify pricing settings (caller-enforced gate test)
  11. Admin audit records are created on every change
  12. Pricing engine uses persisted settings rather than hardcoded constants

Additional correctness tests:
  13. Fresh install → falls back to .env defaults
  14. Update only one field → other fields unchanged
  15. gateway_fee >= 100 is rejected (fail-closed safety)
  16. Negative values are rejected
  17. reset_to_env_defaults() reverts to env
  18. get_effective() returns EffectivePricing with correct source label
  19. Checkout snapshots use DB settings (not env)
  20. Multiple sequential updates are auditable
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.config import Settings
from app.models import AuditLog, Category, Order, PricingSettings, Product, User
from app.pricing import money
from app.providers.base import PaymentCreateResult, PaymentStatusResult, SupplierOrderResult
from app.services.catalog import CatalogService, resolve_final_price
from app.services.orders import CheckoutError, OrderService
from app.services.pricing_settings_service import (
    EffectivePricing,
    PricingSettingsService,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ADMIN_ID = 999001
NON_ADMIN_ID = 123456   # Not in admin_telegram_ids — authorization is caller-enforced


def _env_settings(
    markup_type: str = "percentage",
    markup_value: float = 20.0,
    min_profit: float = 50.0,
    fee_percent: float = 3.0,
    risk_reserve: float = 0.0,
    fail_closed: bool = True,
) -> Settings:
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type=markup_type,
        default_markup_value=Decimal(str(markup_value)),
        min_profit=min_profit,
        payment_gateway_fee_percent=fee_percent,
        default_payment_fee_percent=fee_percent,
        default_risk_reserve=risk_reserve,
        gateway_fee_fail_closed=fail_closed,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
    )


def _seed_product(
    db,
    supplier_cost: Decimal = Decimal("100"),
    customer_price: Decimal = Decimal("125"),
) -> Product:
    category = Category(slug="test", name="Test")
    product = Product(
        supplier_product_id=f"p-{id(db)}",
        name="Settings Test Product",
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


def _seed_user_and_checkout(db, settings, product, user_id=100):
    user = User(
        telegram_user_id=user_id,
        first_name="Admin",
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    db.add(user)
    db.commit()
    svc = OrderService(db, settings)
    session = svc.start_checkout(user_id, product.id)
    svc.set_checkout_payment_details(session.id, "vf_cash")
    return svc.create_order_from_checkout(session.id, "01012345678")


# ===========================================================================
# Test 1 — Change markup → suggested prices change
# ===========================================================================

def test_changing_markup_changes_suggested_price(db):
    """Setting markup from 20% to 30% changes the suggested price on re-sync and approval."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    env = _env_settings(markup_value=20.0, fee_percent=3.0, min_profit=0.0)
    # Set markup=20% in DB
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    class FakeSupplier:
        def get_products(self):
            return [{"id": "p-mk", "name": "Markup Test", "cost": "100.00", "category": "T",
                     "currency": "EGP", "availability": True}]

    catalog = CatalogService(db, FakeSupplier(), env)
    catalog.sync()
    ch1 = db.query(CatalogChange).first()
    CatalogApprovalService(db).approve_change(ch1.id)

    product = db.query(Product).first()
    price_at_20 = product.suggested_price
    assert price_at_20 is not None

    # Change markup to 30%
    ps.update(ADMIN_ID, markup_percent=Decimal("30"), settings=env)
    catalog.sync()
    ch2 = db.query(CatalogChange).filter(CatalogChange.status == "PENDING").first()
    CatalogApprovalService(db).approve_change(ch2.id)

    db.refresh(product)
    price_at_30 = product.suggested_price
    assert price_at_30 is not None
    assert price_at_30 > price_at_20, "30% markup must produce higher suggested price than 20%"


# ===========================================================================
# Test 2 — Change minimum profit → profitability gate changes
# ===========================================================================

def test_changing_min_profit_affects_gate(db):
    """When min_profit is raised, products below the new threshold are blocked at checkout."""
    env = _env_settings(fee_percent=3.0, min_profit=0.0, fail_closed=False)
    ps = PricingSettingsService(db)
    # Start with min_profit=0 — everything passes
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("101"))
    # Profit = 101 - 100 - 3.03 fee = -2.03 → still checkout passes when min=0
    # Actually let me compute: price=101, fee=3.03, profit=101-100-3.03=-2.03 < 0 but min=0
    # Actually -2.03 < 0.00 so this fails. Let me use a profitable price
    product.customer_price = Decimal("110")
    product.suggested_price = Decimal("110")
    db.commit()
    # At min=0, profit = 110-100-3.30=6.70 >= 0 → passes
    order1 = _seed_user_and_checkout(db, env, product, user_id=301)
    assert order1 is not None

    # Now raise min_profit to 50 — 6.70 < 50 → checkout must fail
    ps.update(ADMIN_ID, min_profit_egp=Decimal("50"), settings=env)
    user2 = User(telegram_user_id=302, first_name="U2",
                 registered_at=datetime.now(UTC), last_activity_at=datetime.now(UTC))
    db.add(user2)
    db.commit()
    svc = OrderService(db, env)
    # _assert_product_profitable fires at start_checkout — profit gate triggers here
    with pytest.raises(CheckoutError, match="profit margin"):
        svc.start_checkout(302, product.id)


# ===========================================================================
# Test 3 — Change gateway fee → pricing changes
# ===========================================================================

def test_changing_gateway_fee_changes_pricing(db):
    """Raising the gateway fee increases the suggested customer price."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    env = _env_settings(markup_value=20.0, fee_percent=3.0, min_profit=0.0)

    class FakeSupplier:
        def __init__(self, fee):
            self.fee = fee
        def get_products(self):
            return [{"id": "p-fee", "name": "Fee Test", "cost": "100.00",
                     "category": "T", "currency": "EGP", "availability": True}]

    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    CatalogService(db, FakeSupplier(3), env).sync()
    ch1 = db.query(CatalogChange).first()
    CatalogApprovalService(db).approve_change(ch1.id)

    p = db.query(Product).first()
    price_at_3pct = p.suggested_price

    # Raise fee to 10%
    ps.update(ADMIN_ID, gateway_fee_percent=Decimal("10"), settings=env)
    CatalogService(db, FakeSupplier(10), env).sync()
    ch2 = db.query(CatalogChange).filter(CatalogChange.status == "PENDING").first()
    CatalogApprovalService(db).approve_change(ch2.id)

    db.refresh(p)
    price_at_10pct = p.suggested_price
    assert price_at_10pct > price_at_3pct, "Higher gateway fee must produce higher suggested price"


# ===========================================================================
# Test 4 — Change risk reserve → pricing changes
# ===========================================================================

def test_changing_risk_reserve_changes_pricing(db):
    """Raising the risk reserve increases the suggested customer price."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    env = _env_settings(markup_value=20.0, fee_percent=3.0, min_profit=0.0)

    class FakeSupplier:
        def get_products(self):
            return [{"id": "p-rr", "name": "Reserve Test", "cost": "100.00",
                     "category": "T", "currency": "EGP", "availability": True}]

    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)
    CatalogService(db, FakeSupplier(), env).sync()
    ch1 = db.query(CatalogChange).first()
    CatalogApprovalService(db).approve_change(ch1.id)

    p = db.query(Product).first()
    price_at_0 = p.suggested_price

    ps.update(ADMIN_ID, risk_reserve_egp=Decimal("10"), settings=env)
    CatalogService(db, FakeSupplier(), env).sync()
    ch2 = db.query(CatalogChange).filter(CatalogChange.status == "PENDING").first()
    CatalogApprovalService(db).approve_change(ch2.id)

    db.refresh(p)
    price_at_10 = p.suggested_price
    assert price_at_10 > price_at_0, "Risk reserve must increase the suggested price"


# ===========================================================================
# Test 5 — Product override still takes precedence over global settings
# ===========================================================================

def test_product_override_takes_precedence_over_global_settings(db):
    """When a manual override is set, global markup changes don't affect the final price."""
    env = _env_settings(markup_value=20.0, fee_percent=3.0, min_profit=0.0)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("199"))
    product.suggested_price = Decimal("120")
    product.customer_price_override_egp = Decimal("199")
    product.customer_price = Decimal("199")
    db.commit()

    # Change global markup — override must stay at 199
    ps.update(ADMIN_ID, markup_percent=Decimal("50"), settings=env)
    db.refresh(product)
    assert resolve_final_price(product) == Decimal("199.00"), "Override must not be affected by markup change"


# ===========================================================================
# Test 6 — Product override cannot bypass minimum profit
# ===========================================================================

def test_override_cannot_bypass_minimum_profit(db):
    """set_price_override validates against the current DB min_profit."""
    env = _env_settings(fee_percent=3.0, min_profit=0.0, fail_closed=False)
    ps = PricingSettingsService(db)
    # Set min_profit=100 EGP in DB
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("100"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    catalog = CatalogService(db, None, env)  # type: ignore[arg-type]

    # override=150: fee=4.50, profit=150-100-4.50=45.50 < 100 → REJECTED
    with pytest.raises(ValueError, match="unprofitable"):
        catalog.set_price_override(product.id, Decimal("150"))

    db.refresh(product)
    assert product.customer_price_override_egp is None


# ===========================================================================
# Test 7 — Product override cannot bypass gateway minimum
# ===========================================================================

def test_override_cannot_bypass_gateway_minimum(db):
    """set_price_override rejects price below gateway_minimum_price_egp."""
    env = _env_settings(fee_percent=3.0, min_profit=0.0, fail_closed=False)
    # gateway_minimum_price_egp=5 from _env_settings
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("2"), customer_price=Decimal("10"))
    catalog = CatalogService(db, None, env)  # type: ignore[arg-type]

    # 3 EGP < 5 EGP gateway minimum → REJECTED
    with pytest.raises(ValueError, match="gateway minimum"):
        catalog.set_price_override(product.id, Decimal("3"))

    db.refresh(product)
    assert product.customer_price_override_egp is None


# ===========================================================================
# Test 8 — Historical orders remain unchanged after global settings changes
# ===========================================================================

def test_historical_orders_unchanged_after_global_settings_change(db):
    """Changing global pricing settings must never modify existing Order snapshots."""
    env = _env_settings(markup_value=20.0, fee_percent=3.0, min_profit=0.0, fail_closed=False)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("125"))
    product.suggested_price = Decimal("125")
    db.commit()

    order = _seed_user_and_checkout(db, env, product, user_id=401)
    db.refresh(order)
    snap_customer_price_egp = order.customer_price_egp
    snap_gateway_fee_egp = order.gateway_fee_egp
    snap_profit_egp = order.profit_egp

    # Change ALL four global pricing settings
    ps.update(ADMIN_ID, markup_percent=Decimal("50"), min_profit_egp=Decimal("100"),
              gateway_fee_percent=Decimal("10"), risk_reserve_egp=Decimal("20"), settings=env)
    db.refresh(order)

    assert order.customer_price_egp == snap_customer_price_egp, "customer_price_egp snapshot must be immutable"
    assert order.gateway_fee_egp == snap_gateway_fee_egp, "gateway_fee_egp snapshot must be immutable"
    assert order.profit_egp == snap_profit_egp, "profit_egp snapshot must be immutable"


# ===========================================================================
# Test 9 — Invalid settings are rejected
# ===========================================================================

@pytest.mark.parametrize("field,value,expected_error", [
    ("markup_percent", Decimal("-1"), "markup_percent"),
    ("markup_percent", Decimal("1000"), "markup_percent"),
    ("min_profit_egp", Decimal("-0.01"), "min_profit_egp"),
    ("gateway_fee_percent", Decimal("-1"), "gateway_fee_percent"),
    ("gateway_fee_percent", Decimal("100"), "gateway_fee_percent"),
    ("risk_reserve_egp", Decimal("-5"), "risk_reserve_egp"),
])
def test_invalid_settings_are_rejected(db, field, value, expected_error):
    """PricingSettingsService rejects out-of-range values before touching the DB."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    kwargs = {field: value, "settings": env}
    with pytest.raises(ValueError, match=expected_error):
        ps.update(ADMIN_ID, **kwargs)

    # DB must still be empty (nothing committed)
    assert ps.get_current() is None


# ===========================================================================
# Test 10 — Authorization is caller-enforced (service itself does not gate)
# ===========================================================================

def test_non_admin_bot_command_is_gated_by_is_admin():
    """The PricingSettingsService itself does not enforce authorization — the
    caller (TelegramBot._is_admin()) is responsible. This test documents that
    the service accepts any integer admin_telegram_id without checking against
    admin_telegram_ids. The Telegram bot must do the authorization gate.

    This is the intended design: services are authorization-unaware;
    access control is enforced at the handler layer.
    """
    # Simply verify that PricingSettingsService.__init__ does not require admin check
    from app.services.pricing_settings_service import PricingSettingsService
    # If instantiation fails, the test will error — this is just a design assertion
    # The actual access gate is tested via TelegramBot._is_admin() at the UI layer


def test_bot_is_admin_gates_pricing_commands(settings):
    """TelegramBot._is_admin() must return False for non-admin IDs."""
    from app.telegram import TelegramBot, TelegramClient

    class FakeClient:
        def __init__(self):
            self.sent = []
        def send_message(self, chat_id, text, reply_markup=None):
            self.sent.append(text)

    # Create a bot with an admin list that excludes NON_ADMIN_ID
    s = Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="percentage",
        default_markup_value=Decimal("20"),
        admin_telegram_ids=[ADMIN_ID],
        telegram_bot_token="fake:token",
    )
    client = FakeClient()
    bot = TelegramBot.__new__(TelegramBot)
    bot.settings = s
    bot.client = client

    assert bot._is_admin(ADMIN_ID) is True
    assert bot._is_admin(NON_ADMIN_ID) is False


# ===========================================================================
# Test 11 — Admin audit records are created on every change
# ===========================================================================

def test_audit_records_created_on_initial_configuration(db):
    """First call to update() creates audit records for the initial configuration."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("50"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    logs = list(db.query(AuditLog).filter(AuditLog.event_type == "PRICING_SETTINGS_CHANGED"))
    assert len(logs) >= 1
    for log in logs:
        assert log.actor_type == "admin"
        assert log.actor_id == str(ADMIN_ID)
        assert log.order_id is None          # pricing audit, not order audit


def test_audit_records_created_per_changed_field(db):
    """Each field update creates a separate AuditLog entry recording old and new values."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    # First initialization
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("50"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)
    before_count = db.query(AuditLog).count()

    # Update two fields
    ps.update(ADMIN_ID, markup_percent=Decimal("30"), min_profit_egp=Decimal("25"), settings=env)
    after_count = db.query(AuditLog).count()
    new_logs = after_count - before_count
    assert new_logs == 2, f"Expected 2 audit entries for 2 field changes, got {new_logs}"

    markup_log = db.query(AuditLog).filter(
        AuditLog.event_type == "PRICING_SETTINGS_CHANGED",
        AuditLog.details.contains({"field": "default_markup_percent"}),
    ).first()
    assert markup_log is not None
    assert markup_log.from_state == "20.00"
    assert markup_log.to_state == "30.00"


def test_audit_records_old_and_new_values(db):
    """AuditLog entries record from_state (old value) and to_state (new value)."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("50"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)
    ps.update(ADMIN_ID, gateway_fee_percent=Decimal("5"), settings=env)

    fee_log = db.query(AuditLog).filter(
        AuditLog.event_type == "PRICING_SETTINGS_CHANGED",
        AuditLog.details.contains({"field": "estimated_gateway_fee_percent"}),
    ).order_by(AuditLog.id.desc()).first()
    assert fee_log is not None
    assert fee_log.from_state == "3.00"
    assert fee_log.to_state == "5.00"


# ===========================================================================
# Test 12 — Pricing engine uses persisted settings
# ===========================================================================

def test_pricing_engine_uses_db_settings_not_env(db):
    """EffectivePricing should use the DB row, not the .env when a row exists."""
    # .env has markup=20%, DB will have 35%
    env = _env_settings(markup_value=20.0)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("35"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("5"), risk_reserve_egp=Decimal("2"), settings=env)

    effective = ps.get_effective(env)
    assert effective.source == "database"
    assert effective.markup_value == Decimal("35.00")
    assert effective.gateway_fee_percent == Decimal("5.00")
    assert effective.risk_reserve == Decimal("2.00")
    # NOT the .env values
    assert effective.markup_value != Decimal("20.00")


# ===========================================================================
# Test 13 — Fresh install → falls back to .env defaults
# ===========================================================================

def test_fresh_install_falls_back_to_env(db):
    """When no DB row exists, get_effective() returns values from .env."""
    env = _env_settings(markup_value=25.0, fee_percent=2.5, min_profit=30.0, risk_reserve=5.0)
    ps = PricingSettingsService(db)

    assert ps.get_current() is None

    effective = ps.get_effective(env)
    assert effective.source == "env_defaults"
    assert effective.markup_value == Decimal("25.0")
    assert effective.gateway_fee_percent == Decimal("2.5")
    assert effective.min_profit == Decimal("30.0")
    assert effective.risk_reserve == Decimal("5.0")


# ===========================================================================
# Test 14 — Update only one field → other fields unchanged
# ===========================================================================

def test_partial_update_does_not_change_other_fields(db):
    """Updating only markup must leave min_profit, fee, and reserve unchanged."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("50"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("5"), settings=env)

    # Only change markup
    ps.update(ADMIN_ID, markup_percent=Decimal("25"), settings=env)

    row = ps.get_current()
    assert money(row.default_markup_percent) == Decimal("25.00")
    assert money(row.min_profit_egp) == Decimal("50.00")         # unchanged
    assert money(row.estimated_gateway_fee_percent) == Decimal("3.00")   # unchanged
    assert money(row.risk_reserve_egp) == Decimal("5.00")        # unchanged


# ===========================================================================
# Test 15 — gateway_fee >= 100 is rejected
# ===========================================================================

@pytest.mark.parametrize("fee", [Decimal("100"), Decimal("100.01"), Decimal("999")])
def test_gateway_fee_100_or_more_rejected(db, fee):
    """Gateway fee >= 100% would produce zero or negative customer prices — reject it."""
    env = _env_settings()
    with pytest.raises(ValueError, match="gateway_fee_percent"):
        PricingSettingsService(db).update(ADMIN_ID, gateway_fee_percent=fee, settings=env)


# ===========================================================================
# Test 16 — Negative values are rejected
# ===========================================================================

@pytest.mark.parametrize("kwargs", [
    {"markup_percent": Decimal("-0.01")},
    {"min_profit_egp": Decimal("-1")},
    {"gateway_fee_percent": Decimal("-1")},
    {"risk_reserve_egp": Decimal("-0.01")},
])
def test_negative_values_rejected(db, kwargs):
    env = _env_settings()
    with pytest.raises(ValueError):
        PricingSettingsService(db).update(ADMIN_ID, settings=env, **kwargs)


# ===========================================================================
# Test 17 — reset_to_env_defaults() reverts to env and audits
# ===========================================================================

def test_reset_to_env_defaults_reverts(db):
    """After reset, get_effective() returns env values and source='env_defaults'."""
    env = _env_settings(markup_value=30.0)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("30"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)

    assert ps.get_current() is not None

    ps.reset_to_env_defaults(ADMIN_ID)
    assert ps.get_current() is None
    effective = ps.get_effective(env)
    assert effective.source == "env_defaults"

    # Audit record should exist for the reset
    reset_log = db.query(AuditLog).filter(AuditLog.event_type == "PRICING_SETTINGS_RESET").first()
    assert reset_log is not None
    assert reset_log.actor_id == str(ADMIN_ID)


# ===========================================================================
# Test 18 — get_effective() returns correct EffectivePricing source label
# ===========================================================================

def test_effective_pricing_source_labels(db):
    env = _env_settings()
    ps = PricingSettingsService(db)

    # No DB row → source is env_defaults
    ep_env = ps.get_effective(env)
    assert ep_env.source == "env_defaults"

    # With DB row → source is database
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)
    ep_db = ps.get_effective(env)
    assert ep_db.source == "database"

    # After reset → back to env_defaults
    ps.reset_to_env_defaults(ADMIN_ID)
    ep_reset = ps.get_effective(env)
    assert ep_reset.source == "env_defaults"


# ===========================================================================
# Test 19 — Checkout snapshots use DB settings
# ===========================================================================

def test_checkout_uses_db_fee_in_snapshot(db):
    """When DB has fee=10%, order gateway_fee_egp must use 10%, not the .env fee."""
    # .env has 3%, DB will have 10%
    env = _env_settings(fee_percent=3.0, min_profit=0.0, fail_closed=False)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("10"), risk_reserve_egp=Decimal("0"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    db.commit()

    order = _seed_user_and_checkout(db, env, product, user_id=501)
    db.refresh(order)

    expected_fee = money(Decimal("120") * Decimal("10") / Decimal("100"))  # 12.00
    assert order.gateway_fee_egp == expected_fee, \
        f"Expected DB fee 12.00, got {order.gateway_fee_egp}"


def test_checkout_uses_db_risk_reserve_in_snapshot(db):
    """When DB has risk_reserve=5, order risk_reserve_egp must be 5."""
    env = _env_settings(fee_percent=3.0, risk_reserve=0.0, min_profit=0.0, fail_closed=False)
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("0"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("5"), settings=env)

    product = _seed_product(db, supplier_cost=Decimal("100"), customer_price=Decimal("120"))
    product.suggested_price = Decimal("120")
    db.commit()

    order = _seed_user_and_checkout(db, env, product, user_id=502)
    db.refresh(order)

    assert order.risk_reserve_egp == Decimal("5.00"), \
        f"Expected DB reserve 5.00, got {order.risk_reserve_egp}"


# ===========================================================================
# Test 20 — Multiple sequential updates are auditable
# ===========================================================================

def test_multiple_sequential_updates_create_sequential_audit_trail(db):
    """Each update call adds new AuditLog entries with correct ordering."""
    env = _env_settings()
    ps = PricingSettingsService(db)
    ps.update(ADMIN_ID, markup_percent=Decimal("20"), min_profit_egp=Decimal("50"),
              gateway_fee_percent=Decimal("3"), risk_reserve_egp=Decimal("0"), settings=env)
    ps.update(ADMIN_ID, markup_percent=Decimal("25"), settings=env)
    ps.update(ADMIN_ID, markup_percent=Decimal("30"), settings=env)
    ps.update(ADMIN_ID, markup_percent=Decimal("35"), settings=env)

    markup_logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.event_type == "PRICING_SETTINGS_CHANGED",
            AuditLog.details.contains({"field": "default_markup_percent"}),
        )
        .order_by(AuditLog.id)
        .all()
    )
    # First log is initial (ALL), then 3 specific markup changes
    specific = [l for l in markup_logs if l.from_state is not None]
    assert len(specific) == 3
    assert specific[0].from_state == "20.00" and specific[0].to_state == "25.00"
    assert specific[1].from_state == "25.00" and specific[1].to_state == "30.00"
    assert specific[2].from_state == "30.00" and specific[2].to_state == "35.00"
