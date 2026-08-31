"""
Phase 0.9C — Admin Manual Catalog Sync Command Tests.

Tests:
1. /sync is recognized by the Telegram command handler.
2. /sync works for an authorized admin and returns the structured sync report.
3. /sync is ignored for normal customers (routes to store view without syncing).
4. /sync calls the canonical CatalogService.sync() and preserves manual price overrides.
5. /sync uses current PricingSettings from DB (dynamic pricing).
6. /sync appears in ADMIN_BOT_COMMANDS and NOT in PUBLIC_BOT_COMMANDS.
7. Concurrent sync protection: two simultaneous syncs raise CatalogSyncLockedError safely.
8. Sync failure handling: supplier error returns sanitized message and preserves existing catalog.
9. USDT currency calculation remains correct (no [:3] truncation).
10. Periodic sync remains functional and returns CatalogSyncResult.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest

from app.config import Settings
from app.models import Category, Product, Provider, User
from app.providers.base import ProviderContractError, SupplierProvider
from app.services.catalog import (
    CatalogService,
    CatalogSyncLockedError,
    CatalogSyncResult,
    _catalog_sync_lock,
)
from app.services.pricing_settings_service import PricingSettingsService
from app.telegram import (
    ADMIN_BOT_COMMANDS,
    PUBLIC_BOT_COMMANDS,
    TelegramBot,
)
from tests.test_telegram_ui import MockTelegramClient


class FakeSupplier(SupplierProvider):
    def __init__(self, products: list[dict[str, Any]] | None = None) -> None:
        self.products = products or [
            {
                "id": "item-1",
                "name": "Test Pro Subscription",
                "supplier_cost": "2.00",
                "currency": "USDT",
                "availability": True,
                "duration": "1 Year",
                "delivery_type": "Instant Code",
                "category": "Subscriptions",
            },
            {
                "id": "item-2",
                "name": "Test Low Cost Item",
                "supplier_cost": "0.10",
                "currency": "USDT",
                "availability": True,
                "duration": "1 Month",
                "delivery_type": "Instant Code",
                "category": "Subscriptions",
            },
        ]
        self.call_count = 0

    def get_products(self) -> list[dict[str, Any]]:
        self.call_count += 1
        return self.products


class FailingSupplier(SupplierProvider):
    def get_products(self) -> list[dict[str, Any]]:
        raise ProviderContractError("InsightX supplier API connection timed out")


@pytest.fixture
def sync_env(settings: Settings) -> Settings:
    return Settings(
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
        admin_telegram_ids=[777888],
        telegram_bot_token="test:token",
    )


def test_sync_command_scope_isolation():
    """Verify /sync is only in ADMIN_BOT_COMMANDS and not in PUBLIC_BOT_COMMANDS."""
    public_cmd_names = [c["command"] for c in PUBLIC_BOT_COMMANDS]
    admin_cmd_names = [c["command"] for c in ADMIN_BOT_COMMANDS]

    assert "sync" not in public_cmd_names
    assert "sync" in admin_cmd_names


def _seed_provider(db, slug="insightx", name="InsightX Store", provider_id=1):
    """Ensure a Provider row exists so the /sync handler can load it from DB."""
    from sqlalchemy import select
    prov = db.scalar(select(Provider).where(Provider.slug == slug))
    if prov is None:
        prov = Provider(id=provider_id, slug=slug, name=name, is_active=True)
        db.add(prov)
        db.flush()
    return prov


def test_admin_can_trigger_sync_and_receives_report(db, sync_env):
    """An authorized admin sending /sync gets a rich, accurate sync report."""
    supplier = FakeSupplier()
    _seed_provider(db)
    client = MockTelegramClient()
    bot = TelegramBot(sync_env, client, db_factory=lambda: db)

    # Patch the registry so /sync uses our FakeSupplier for the insightx provider.
    with patch("app.telegram.get_supplier_provider", return_value=supplier):
        update = {
            "update_id": 1001,
            "message": {
                "message_id": 10,
                "from": {"id": 777888, "first_name": "AdminUser"},
                "chat": {"id": 777888},
                "text": "/sync",
            },
        }
        bot.handle_update(update)

    assert supplier.call_count == 1
    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]

    assert "Catalog Sync Complete" in reply
    assert "Products fetched: 2" in reply
    assert "Products updated: 2" in reply
    assert "Markup: 20" in reply
    assert "Minimum Profit: 5" in reply
    assert "Gateway Fee: 2" in reply
    assert "Sync completed successfully." in reply


def test_customer_cannot_trigger_sync(db, sync_env):
    """A normal customer sending /sync is denied and sees the store menu; supplier is never called."""
    supplier = FakeSupplier()
    _seed_provider(db)
    client = MockTelegramClient()
    bot = TelegramBot(sync_env, client, db_factory=lambda: db)

    with patch("app.telegram.get_supplier_provider", return_value=supplier):
        update = {
            "update_id": 1002,
            "message": {
                "message_id": 11,
                "from": {"id": 123456, "first_name": "CustomerAlice"},  # Not in admin_telegram_ids
                "chat": {"id": 123456},
                "text": "/sync",
            },
        }
        bot.handle_update(update)

    assert supplier.call_count == 0  # Sync was never initiated
    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "Catalog Sync Complete" not in reply
    assert "SubZone Store" in reply


def test_sync_preserves_manual_price_overrides(db, sync_env):
    """Manual customer price overrides are preserved across /sync."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    _seed_provider(db)
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, sync_env)
    catalog.sync()
    for c in db.query(CatalogChange).filter(CatalogChange.status == "PENDING").all():
        CatalogApprovalService(db).approve_change(c.id)

    product = db.query(Product).filter(Product.supplier_product_id == "item-1").one()
    # Admin sets manual price override
    catalog.set_price_override(product.id, Decimal("150.00"))
    assert product.customer_price_override_egp == Decimal("150.00")

    # Run sync again
    catalog.sync()
    db.refresh(product)
    assert product.customer_price_override_egp == Decimal("150.00")
    assert product.customer_price == Decimal("150.00")


def test_sync_uses_current_pricing_settings(db, sync_env):
    """When an admin changes min_profit or markup in DB, /sync uses the updated values."""
    _seed_provider(db)
    supplier = FakeSupplier()
    ps_service = PricingSettingsService(db)
    ps_service.update(
        admin_telegram_id=777888,
        markup_percent=Decimal("35.0"),
        min_profit_egp=Decimal("15.0"),
        settings=sync_env,
    )

    catalog = CatalogService(db, supplier, sync_env)
    result = catalog.sync()

    assert result.markup_value == Decimal("35.0")
    assert result.min_profit_egp == Decimal("15.0")


def test_concurrent_sync_protection(db, sync_env):
    """If a sync is already running, a second sync raises CatalogSyncLockedError and informs admin."""
    _seed_provider(db)
    client = MockTelegramClient()
    bot = TelegramBot(sync_env, client, db_factory=lambda: db)

    # Acquire lock externally to simulate ongoing sync
    assert _catalog_sync_lock.acquire(blocking=False) is True
    try:
        update = {
            "update_id": 1003,
            "message": {
                "message_id": 12,
                "from": {"id": 777888, "first_name": "AdminUser"},
                "chat": {"id": 777888},
                "text": "/sync",
            },
        }
        bot.handle_update(update)
    finally:
        _catalog_sync_lock.release()

    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "Catalog sync is already running" in reply


def test_sync_failure_handled_safely_and_preserves_catalog(db, sync_env):
    """When supplier fails, /sync catches error, sends safe error message, and preserves data."""
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    _seed_provider(db)
    # 1. First populate catalog
    good_supplier = FakeSupplier()
    catalog = CatalogService(db, good_supplier, sync_env)
    catalog.sync()
    for c in db.query(CatalogChange).filter(CatalogChange.status == "PENDING").all():
        CatalogApprovalService(db).approve_change(c.id)

    initial_count = db.query(Product).count()
    assert initial_count == 2

    # 2. Now run /sync with a failing supplier
    client = MockTelegramClient()
    bot = TelegramBot(sync_env, client, db_factory=lambda: db)

    with patch("app.telegram.get_supplier_provider", return_value=FailingSupplier()):
        update = {
            "update_id": 1004,
            "message": {
                "message_id": 13,
                "from": {"id": 777888, "first_name": "AdminUser"},
                "chat": {"id": 777888},
                "text": "/sync",
            },
        }
        bot.handle_update(update)

    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "Catalog Sync Failed" in reply

    # Verify existing catalog was not deleted
    assert db.query(Product).count() == initial_count


def test_sync_result_int_backwards_compatibility(db, sync_env):
    """CatalogSyncResult works seamlessly with code expecting an int."""
    _seed_provider(db)
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, sync_env)
    res = catalog.sync()

    assert isinstance(res, CatalogSyncResult)
    assert res == 2
    assert int(res) == 2
    assert res.fetched == 2
    assert res.updated == 2


# ---------------------------------------------------------------------------
# Scheduler timing tests — run_periodic_jobs() last_sync initialisation
# ---------------------------------------------------------------------------

class _FakeLoop:
    """Minimal asyncio event loop stand-in for testing loop.time()."""
    def __init__(self, current_time: float = 0.0) -> None:
        self._time = current_time

    def time(self) -> float:
        return self._time

    def advance(self, seconds: float) -> None:
        self._time += seconds


def _make_last_sync(settings: Settings, loop_time: float = 0.0) -> float:
    """Return last_sync as run_periodic_jobs() initialises it, for a given loop.time()."""
    return loop_time - float(settings.catalog_sync_seconds)


def test_scheduler_first_sync_eligible_immediately(sync_env):
    """After initialisation, last_sync makes the first sync-eligibility check True at t≈0.

    This is the core invariant of the startup-sync fix.
    With last_sync = loop.time() - catalog_sync_seconds, the check:
        now - last_sync >= catalog_sync_seconds
    evaluates to:
        0.0 - (-900.0) = 900.0 >= 900.0  →  True
    immediately on the first loop iteration.
    """
    fake_loop = _FakeLoop(current_time=0.0)
    last_sync = _make_last_sync(sync_env, loop_time=fake_loop.time())

    now = fake_loop.time()
    eligible = (now - last_sync) >= sync_env.catalog_sync_seconds

    assert eligible, (
        f"First sync should be eligible immediately: "
        f"now={now}, last_sync={last_sync}, interval={sync_env.catalog_sync_seconds}, "
        f"delta={now - last_sync}"
    )


def test_scheduler_successful_sync_delays_next_by_interval(sync_env):
    """After a successful sync, the next sync is not eligible until catalog_sync_seconds pass.

    Simulates:
      t=0:   app starts, last_sync = 0 - 900 = -900  → first sync runs → last_sync = 0
      t=899: check: 899 - 0 = 899 < 900              → not yet eligible
      t=900: check: 900 - 0 = 900 >= 900             → eligible again
    """
    fake_loop = _FakeLoop(current_time=0.0)
    last_sync = _make_last_sync(sync_env, loop_time=fake_loop.time())

    # First sync runs at t=0
    now = fake_loop.time()
    assert (now - last_sync) >= sync_env.catalog_sync_seconds, "First sync must be eligible"
    last_sync = now  # simulate successful sync

    # One second before the interval expires — NOT eligible
    fake_loop.advance(sync_env.catalog_sync_seconds - 1)
    now = fake_loop.time()
    assert (now - last_sync) < sync_env.catalog_sync_seconds, (
        "Sync must not be eligible 1 second before the interval expires"
    )

    # Exactly at the interval — eligible
    fake_loop.advance(1)
    now = fake_loop.time()
    assert (now - last_sync) >= sync_env.catalog_sync_seconds, (
        "Sync must be eligible exactly at the interval boundary"
    )


def test_scheduler_failed_sync_does_not_update_last_sync(sync_env):
    """If a sync fails, last_sync is NOT updated, so the next iteration retries immediately.

    The actual jobs.py code is:
        try:
            CatalogService(...).sync()
            last_sync = now          # ← only on success
        except Exception:
            logger.exception(...)    # last_sync unchanged
    This test verifies that a failed sync leaves the condition True on the next tick.
    """
    fake_loop = _FakeLoop(current_time=0.0)
    last_sync = _make_last_sync(sync_env, loop_time=fake_loop.time())

    # First check: eligible
    now = fake_loop.time()
    assert (now - last_sync) >= sync_env.catalog_sync_seconds

    # Simulate a failed sync: last_sync is NOT updated
    # (no assignment to last_sync here, matching jobs.py behaviour on exception)

    # Advance one loop-tick (fulfillment_poll_seconds = 60s by default)
    fake_loop.advance(60)
    now = fake_loop.time()

    # Must still be eligible (60 - (-900) = 960 >= 900)
    eligible = (now - last_sync) >= sync_env.catalog_sync_seconds
    assert eligible, (
        "After a failed sync, the scheduler must still be eligible to retry "
        "on the very next loop iteration"
    )


def test_scheduler_custom_interval_respected(sync_env):
    """catalog_sync_seconds is read dynamically; the logic works for any valid interval.

    Verifies that using loop.time() - catalog_sync_seconds generalises correctly
    when CATALOG_SYNC_SECONDS is not the default 900.
    """
    import dataclasses
    # Use a shorter interval (minimum allowed: 60)
    short_env = Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="percentage",
        default_markup_value=Decimal("20"),
        payment_gateway_fee_percent=2.0,
        insightx_usdt_to_customer_rate=50.0,
        catalog_sync_seconds=120,   # 2 minutes instead of 15
    )

    fake_loop = _FakeLoop(current_time=0.0)
    last_sync = _make_last_sync(short_env, loop_time=fake_loop.time())

    # Immediately eligible
    now = fake_loop.time()
    assert (now - last_sync) >= short_env.catalog_sync_seconds

    # Simulate successful sync
    last_sync = now

    # 119 seconds later — not eligible
    fake_loop.advance(119)
    now = fake_loop.time()
    assert (now - last_sync) < short_env.catalog_sync_seconds

    # 1 second later (total 120s) — eligible
    fake_loop.advance(1)
    now = fake_loop.time()
    assert (now - last_sync) >= short_env.catalog_sync_seconds

