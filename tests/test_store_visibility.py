"""
Phase 0.9D — Admin Product Store Visibility Control Tests.

Tests:
1. Database model & migration has store_visible with default True.
2. /hideproduct hides product from customer store, creates AuditLog.
3. /showproduct makes product visible, creates AuditLog.
4. Normal customer cannot run /hideproduct or /showproduct.
5. Hidden product is excluded from CatalogService.list_products().
6. Hidden product fails OrderService.start_checkout() directly.
7. Hidden product fails Telegram callback buy:<id>.
8. CatalogService.sync() preserves store_visible=False and store_visible=True.
9. Pricing changes do not modify visibility, and visibility changes do not modify pricing.
10. /priceinfo reflects Store Visibility: VISIBLE / HIDDEN.
11. Command scope isolation (public vs admin).
12. Warning shown when /showproduct is run on a supplier-unavailable product.
13. Non-existent product ID returns safe error without exception.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog, Category, Product, User
from app.providers.base import SupplierProvider
from app.services.catalog import CatalogService
from app.services.orders import CheckoutError, OrderService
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
                "id": "item-vis-1",
                "name": "Gemini Pro 18 Months",
                "supplier_cost": "10.00",
                "currency": "USDT",
                "availability": True,
                "duration": "18 Months",
                "delivery_type": "Instant Code",
                "category": "AI Subscriptions",
            },
            {
                "id": "item-vis-2",
                "name": "ChatGPT Plus 1 Month",
                "supplier_cost": "20.00",
                "currency": "USDT",
                "availability": False,  # Supplier unavailable
                "duration": "1 Month",
                "delivery_type": "Instant Code",
                "category": "AI Subscriptions",
            },
        ]

    def get_products(self) -> list[dict[str, Any]]:
        return self.products


@pytest.fixture
def visibility_env() -> Settings:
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
        admin_telegram_ids=[999111],
        telegram_bot_token="test:token",
    )


def test_command_scope_isolation():
    """Verify hideproduct and showproduct are only in ADMIN_BOT_COMMANDS."""
    pub = [c["command"] for c in PUBLIC_BOT_COMMANDS]
    adm = [c["command"] for c in ADMIN_BOT_COMMANDS]

    assert "hideproduct" not in pub
    assert "showproduct" not in pub
    assert "hideproduct" in adm
    assert "showproduct" in adm


def _sync_and_approve(catalog: CatalogService, db) -> None:
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    catalog.sync()
    approval = CatalogApprovalService(db)
    for change in db.query(CatalogChange).filter(CatalogChange.status == "PENDING").all():
        approval.approve_change(change.id)


def test_product_model_default_store_visible(db, visibility_env):
    """New products default to store_visible=True upon approval."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)

    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    assert product.store_visible is True


def test_admin_hideproduct_command(db, visibility_env):
    """Admin /hideproduct sets store_visible=False and emits AuditLog."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)

    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    pid = product.id

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)

    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 1,
            "message": {
                "message_id": 101,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/hideproduct {pid}",
            },
        })

    db.refresh(product)
    assert product.store_visible is False

    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "Product Hidden" in reply
    assert "Gemini Pro 18 Months" in reply
    assert "Store visibility: Hidden" in reply

    # Verify AuditLog entry
    audit = db.query(AuditLog).filter(AuditLog.event_type == "PRODUCT_HIDDEN").first()
    assert audit is not None
    assert audit.actor_id == "999111"
    assert audit.details["product_id"] == pid
    assert audit.details["previous_visibility"] is True
    assert audit.details["new_visibility"] is False


def test_admin_hideproduct_already_hidden(db, visibility_env):
    """Running /hideproduct on already hidden product returns info message without error."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 2,
            "message": {
                "message_id": 102,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/hideproduct {product.id}",
            },
        })

    assert len(client.sent_messages) == 1
    assert "already hidden" in client.sent_messages[0]["text"]


def test_admin_showproduct_command(db, visibility_env):
    """Admin /showproduct sets store_visible=True and emits AuditLog."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 3,
            "message": {
                "message_id": 103,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/showproduct {product.id}",
            },
        })

    db.refresh(product)
    assert product.store_visible is True
    assert "Product Visible" in client.sent_messages[0]["text"]
    assert "Store visibility: Visible" in client.sent_messages[0]["text"]

    audit = db.query(AuditLog).filter(AuditLog.event_type == "PRODUCT_SHOWN").first()
    assert audit is not None
    assert audit.actor_id == "999111"
    assert audit.details["new_visibility"] is True


def test_admin_showproduct_warns_if_supplier_unavailable(db, visibility_env):
    """If a product is shown but currently unavailable from supplier, admin receives a warning note."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    # item-vis-2 has availability=False
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-2").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 4,
            "message": {
                "message_id": 104,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/showproduct {product.id}",
            },
        })

    reply = client.sent_messages[0]["text"]
    assert "Product Visible" in reply
    assert "currently unavailable from the supplier" in reply


def test_customer_cannot_change_visibility(db, visibility_env):
    """Normal customer sending /hideproduct or /showproduct is ignored and cannot change visibility."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 5,
            "message": {
                "message_id": 105,
                "from": {"id": 12345, "first_name": "Customer"},
                "chat": {"id": 12345},
                "text": f"/hideproduct {product.id}",
            },
        })

    db.refresh(product)
    assert product.store_visible is True  # Unchanged
    assert "Product Hidden" not in client.sent_messages[0]["text"]


def test_hidden_product_excluded_from_catalog_list(db, visibility_env):
    """CatalogService.list_products() excludes products where store_visible=False."""
    single_item = [
        {
            "id": "item-vis-1",
            "name": "Gemini Pro 18 Months",
            "supplier_cost": "10.00",
            "currency": "USDT",
            "availability": True,
            "duration": "18 Months",
            "delivery_type": "Instant Code",
            "category": "AI Subscriptions",
        }
    ]
    supplier = FakeSupplier(single_item)
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()

    visible_before = catalog.list_products()
    assert len(visible_before) == 1
    assert visible_before[0].id == product.id

    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    visible_after = catalog.list_products()
    assert len(visible_after) == 0


def test_hidden_product_cannot_start_checkout(db, visibility_env):
    """OrderService.start_checkout() raises CheckoutError for hidden products."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    orders = OrderService(db, visibility_env)
    with pytest.raises(CheckoutError, match="This product is currently unavailable"):
        orders.start_checkout(telegram_user_id=12345, product_id=product.id)


def test_hidden_product_callback_protection(db, visibility_env):
    """Constructed callback data 'buy:<id>' for hidden product is rejected safely."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    bot.handle_update({
        "update_id": 6,
        "callback_query": {
            "id": "cb1",
            "from": {"id": 12345, "first_name": "Customer"},
            "message": {"message_id": 201, "chat": {"id": 12345}},
            "data": f"buy:{product.id}",
        },
    })

    assert len(client.sent_messages) == 1
    reply = client.sent_messages[0]["text"]
    assert "This product is currently unavailable" in reply


def test_sync_preserves_store_visibility(db, visibility_env):
    """CatalogService.sync() preserves store_visible=False and store_visible=True."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)

    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)
    assert product.store_visible is False

    # Sync again
    catalog.sync()
    db.refresh(product)
    assert product.store_visible is False

    # Make visible again
    catalog.set_product_visibility(product.id, True, admin_telegram_id=999111)
    assert product.store_visible is True

    # Sync again
    catalog.sync()
    db.refresh(product)
    assert product.store_visible is True


def test_pricing_and_visibility_independence(db, visibility_env):
    """Pricing changes do not affect store_visible, and visibility changes do not affect pricing."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()

    # 1. Update pricing settings in DB
    ps = PricingSettingsService(db)
    ps.update(admin_telegram_id=999111, markup_percent=Decimal("45.0"), settings=visibility_env)
    db.refresh(product)
    assert product.store_visible is True  # Visibility untouched

    # 2. Hide product
    old_price = product.customer_price
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)
    db.refresh(product)
    assert product.customer_price == old_price  # Price untouched


def test_priceinfo_displays_visibility_to_admin(db, visibility_env):
    """Admin /priceinfo includes Store Visibility: Visible / Hidden."""
    supplier = FakeSupplier()
    catalog = CatalogService(db, supplier, visibility_env)
    _sync_and_approve(catalog, db)
    product = db.query(Product).filter(Product.supplier_product_id == "item-vis-1").one()

    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)

    # Check visible product
    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 7,
            "message": {
                "message_id": 107,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/priceinfo {product.id}",
            },
        })
    assert "Store Visibility:   Visible" in client.sent_messages[0]["text"]
    assert "Supplier Avail:     Available" in client.sent_messages[0]["text"]

    # Now hide and check again
    catalog.set_product_visibility(product.id, False, admin_telegram_id=999111)
    client.sent_messages.clear()

    with patch("app.telegram.InsightXProvider", return_value=supplier):
        bot.handle_update({
            "update_id": 8,
            "message": {
                "message_id": 108,
                "from": {"id": 999111, "first_name": "Admin"},
                "chat": {"id": 999111},
                "text": f"/priceinfo {product.id}",
            },
        })
    assert "Store Visibility:   Hidden" in client.sent_messages[0]["text"]


def test_nonexistent_product_visibility_error(db, visibility_env):
    """Hiding or showing a nonexistent product returns a clean error message."""
    client = MockTelegramClient()
    bot = TelegramBot(visibility_env, client, db_factory=lambda: db)
    bot.handle_update({
        "update_id": 9,
        "message": {
            "message_id": 109,
            "from": {"id": 999111, "first_name": "Admin"},
            "chat": {"id": 999111},
            "text": "/hideproduct 99999",
        },
    })
    assert len(client.sent_messages) == 1
    assert "Product 99999 not found" in client.sent_messages[0]["text"]
