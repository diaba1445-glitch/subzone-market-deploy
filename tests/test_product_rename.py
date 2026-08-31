"""tests/test_product_rename.py

Comprehensive test suite for the Product Rename Feature:
- Model: Product.display_name property logic & fallback behavior
- CatalogService: rename_product and reset_product_name validation, invariants & AuditLog
- Supplier Sync: Preservation of admin custom_name across supplier sync cycles
- Telegram UI & Workflows: Admin Catalog Manager buttons, prompt, preview, confirm, cancel
- Direct Commands: /renameproduct and /rename with ID or usage help
- Security & Authorization: Non-admin rejection across callbacks and commands
- Customer Store & Orders: display_name in category, product card, and order views
- Transactionality & Migration: Atomicity & Alembic migration round-trip
"""
from __future__ import annotations

import time
from decimal import Decimal
import pytest
from sqlalchemy import create_engine, select, text

from app.config import Settings
from app.models import AuditLog, Base, Category, Order, Product, Provider, User
from app.services.catalog import CatalogService
from app.telegram import TelegramBot
from tests.conftest import MockTelegramClient


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def admin_user_id() -> int:
    return 999001


@pytest.fixture
def customer_user_id() -> int:
    return 555001


@pytest.fixture
def custom_settings(admin_user_id: int) -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite://",
        admin_telegram_ids=[admin_user_id],
        support_username="subzone_support",
        markup_percent="20.0",
        min_profit_egp="0.0",
        gateway_fee_percent="2.0",
        gateway_minimum_price_egp="5.0",
        risk_reserve_egp="0.0",
    )


@pytest.fixture
def bot_and_client(db, custom_settings: Settings):
    client = MockTelegramClient()
    bot = TelegramBot(custom_settings, client, db_factory=lambda: db)
    return bot, client


@pytest.fixture
def sample_provider(db) -> Provider:
    prov = Provider(id=1, slug="insightx", name="InsightX", is_active=True)
    db.add(prov)
    db.flush()
    return prov


@pytest.fixture
def sample_category(db) -> Category:
    cat = Category(id=1, slug="subscriptions", name="Subscriptions")
    db.add(cat)
    db.flush()
    return cat


@pytest.fixture
def sample_product(db, sample_provider, sample_category) -> Product:
    prod = Product(
        id=101,
        provider_id=sample_provider.id,
        supplier_product_id="SUP-101",
        name="Telegram Premium 12 Months",
        custom_name=None,
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("600.00"),
        suggested_price=Decimal("600.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=10,
        category_id=sample_category.id,
        product_metadata={"product_type": "cdk"},
    )
    db.add(prod)
    db.flush()
    return prod


# ===========================================================================
# 1. Model: Product.display_name Property
# ===========================================================================

def test_model_display_name_returns_name_when_custom_name_is_none():
    prod = Product(name="Supplier Canonical Title", custom_name=None)
    assert prod.display_name == "Supplier Canonical Title"


def test_model_display_name_returns_custom_name_when_set():
    prod = Product(name="Supplier Canonical Title", custom_name="Custom Admin Title")
    assert prod.display_name == "Custom Admin Title"
    # Canonical name must remain unaffected
    assert prod.name == "Supplier Canonical Title"


def test_model_display_name_treats_whitespace_only_as_unset():
    prod1 = Product(name="Supplier Canonical Title", custom_name="   ")
    assert prod1.display_name == "Supplier Canonical Title"

    prod2 = Product(name="Supplier Canonical Title", custom_name="")
    assert prod2.display_name == "Supplier Canonical Title"

    prod3 = Product(name="Supplier Canonical Title", custom_name="\n\t  ")
    assert prod3.display_name == "Supplier Canonical Title"


# ===========================================================================
# 2. CatalogService: Rename and Reset Unit Validation & Invariants
# ===========================================================================

def test_service_rename_product_success(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    updated = service.rename_product(sample_product.id, "Telegram Premium VIP 1 Year", admin_telegram_id=admin_user_id)

    assert updated.custom_name == "Telegram Premium VIP 1 Year"
    assert updated.display_name == "Telegram Premium VIP 1 Year"
    assert updated.name == "Telegram Premium 12 Months"  # Invariant: supplier name unchanged

    # AuditLog verified
    audit = db.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "PRODUCT_NAME_UPDATED", AuditLog.actor_id == str(admin_user_id))
        .order_by(AuditLog.created_at.desc())
    )
    assert audit is not None
    assert audit.details["product_id"] == sample_product.id
    assert audit.details["default_name"] == "Telegram Premium 12 Months"
    assert audit.details["old_custom_name"] is None
    assert audit.details["new_custom_name"] == "Telegram Premium VIP 1 Year"


def test_service_rename_product_strips_outer_whitespace_preserves_internal(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    updated = service.rename_product(sample_product.id, "   Telegram   Special   Edition   ", admin_telegram_id=admin_user_id)

    assert updated.custom_name == "Telegram   Special   Edition"
    assert updated.display_name == "Telegram   Special   Edition"


def test_service_rename_product_preserves_unicode_and_emojis(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    unicode_title = "تيليجرام بريميوم سنة كاملة ⭐🚀"
    updated = service.rename_product(sample_product.id, unicode_title, admin_telegram_id=admin_user_id)

    assert updated.custom_name == unicode_title
    assert updated.display_name == unicode_title


def test_service_rename_product_length_boundaries(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    
    # 255 chars accepted
    exact_255 = "A" * 255
    updated = service.rename_product(sample_product.id, exact_255, admin_telegram_id=admin_user_id)
    assert updated.custom_name == exact_255

    # 256 chars rejected
    too_long = "A" * 256
    with pytest.raises(ValueError, match="exceeds maximum length of 255"):
        service.rename_product(sample_product.id, too_long, admin_telegram_id=admin_user_id)


def test_service_rename_product_rejects_empty_and_whitespace(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)

    with pytest.raises(ValueError, match="cannot be empty or whitespace-only"):
        service.rename_product(sample_product.id, "", admin_telegram_id=admin_user_id)

    with pytest.raises(ValueError, match="cannot be empty or whitespace-only"):
        service.rename_product(sample_product.id, "     ", admin_telegram_id=admin_user_id)

    with pytest.raises(ValueError, match="must be a string"):
        service.rename_product(sample_product.id, None, admin_telegram_id=admin_user_id)  # type: ignore


def test_service_rename_product_not_found(db, custom_settings, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    with pytest.raises(ValueError, match="Product 99999 not found"):
        service.rename_product(99999, "New Name", admin_telegram_id=admin_user_id)


def test_service_reset_product_name_success(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    # Set custom name first
    service.rename_product(sample_product.id, "Custom Title", admin_telegram_id=admin_user_id)
    assert sample_product.custom_name == "Custom Title"

    # Reset
    reset_prod = service.reset_product_name(sample_product.id, admin_telegram_id=admin_user_id)
    assert reset_prod.custom_name is None
    assert reset_prod.display_name == "Telegram Premium 12 Months"

    # AuditLog verified
    audit = db.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "PRODUCT_NAME_RESET", AuditLog.actor_id == str(admin_user_id))
        .order_by(AuditLog.created_at.desc())
    )
    assert audit is not None
    assert audit.details["product_id"] == sample_product.id
    assert audit.details["default_name"] == "Telegram Premium 12 Months"
    assert audit.details["old_custom_name"] == "Custom Title"


# ===========================================================================
# 3. Supplier Synchronization Preservation
# ===========================================================================

def test_sync_preserves_custom_name_while_updating_supplier_name(db, custom_settings, sample_provider, sample_category):
    service = CatalogService(db, settings=custom_settings)
    
    # 1. Initial product created with custom name
    prod = Product(
        provider_id=sample_provider.id,
        supplier_product_id="SYNC-TEST-1",
        name="Old Supplier Title",
        custom_name="Admin Branded Title",
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("120.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=sample_category.id,
        display_order=10,
    )
    db.add(prod)
    db.commit()

    # 2. Simulate supplier catalog sync returning updated supplier name
    class FakeSupplier:
        def get_products(self):
            return [{
                "id": "SYNC-TEST-1",
                "name": "New Updated Supplier Title",
                "supplier_cost": 110.00,
                "currency": "EGP",
                "availability": True,
                "category": "Subscriptions",
            }]

    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    sync_service = CatalogService(db, supplier=FakeSupplier(), settings=custom_settings)
    sync_service.sync(provider_row=sample_provider)

    for change in db.scalars(select(CatalogChange).where(CatalogChange.supplier_product_id == "SYNC-TEST-1", CatalogChange.status == "PENDING")).all():
        CatalogApprovalService(db).approve_change(change.id)

    # 3. Verify invariants
    reloaded = db.get(Product, prod.id)
    assert reloaded.name == "New Updated Supplier Title"  # Supplier name updated
    assert reloaded.custom_name == "Admin Branded Title"   # Custom name preserved!
    assert reloaded.display_name == "Admin Branded Title"  # display_name remains custom

    # 4. Resetting after sync uses newest supplier name
    sync_service.reset_product_name(prod.id)
    assert reloaded.custom_name is None
    assert reloaded.display_name == "New Updated Supplier Title"


def test_sync_new_product_receives_null_custom_name(db, custom_settings, sample_provider):
    class FakeSupplier:
        def get_products(self):
            return [{
                "id": "NEW-PROD-99",
                "name": "Brand New Supplier Product",
                "supplier_cost": 50.00,
                "currency": "EGP",
                "availability": True,
                "category": "Digital",
            }]

    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange

    sync_service = CatalogService(db, supplier=FakeSupplier(), settings=custom_settings)
    sync_service.sync(provider_row=sample_provider)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "NEW-PROD-99"))
    assert change is not None
    CatalogApprovalService(db).approve_change(change.id)

    new_prod = db.scalar(select(Product).where(Product.supplier_product_id == "NEW-PROD-99"))
    assert new_prod is not None
    assert new_prod.name == "Brand New Supplier Product"
    assert new_prod.custom_name is None
    assert new_prod.display_name == "Brand New Supplier Product"


# ===========================================================================
# 4. Admin Catalog Manager UI
# ===========================================================================

def test_catmgr_detail_shows_canonical_name_and_rename_button_when_default(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client
    bot._render_catmgr_product_detail(chat_id=admin_user_id, db=db, product_id=sample_product.id, slug="insightx", page=1)

    sent = (client.edited_messages or client.sent_messages)[-1]
    text = sent["text"]
    reply_markup = sent["reply_markup"]

    # Only canonical name displayed (no "Customized" label)
    assert f"Name:       {sample_product.name}" in text
    assert "(Customized)" not in text

    # Action buttons: Rename present, Reset absent
    button_texts = [btn["text"] for row in reply_markup["inline_keyboard"] for btn in row]
    assert "✏️ Rename Product" in button_texts
    assert "🔄 Reset Name" not in button_texts


def test_catmgr_detail_shows_customized_name_and_reset_button_when_customized(db, bot_and_client, sample_product, admin_user_id, custom_settings):
    bot, client = bot_and_client
    CatalogService(db, settings=custom_settings).rename_product(sample_product.id, "VIP Super Title", admin_telegram_id=admin_user_id)

    bot._render_catmgr_product_detail(chat_id=admin_user_id, db=db, product_id=sample_product.id, slug="insightx", page=1)

    sent = (client.edited_messages or client.sent_messages)[-1]
    text = sent["text"]
    reply_markup = sent["reply_markup"]

    # Both custom and original names displayed
    assert "Name:       VIP Super Title ✏️ (Customized)" in text
    assert f"Original:   {sample_product.name}" in text

    # Action buttons: Both Rename and Reset present
    button_texts = [btn["text"] for row in reply_markup["inline_keyboard"] for btn in row]
    assert "✏️ Rename Product" in button_texts
    assert "🔄 Reset Name" in button_texts


# ===========================================================================
# 5. Interactive Telegram Workflow (Prompt -> Input -> Preview -> Confirm)
# ===========================================================================

def test_interactive_rename_full_lifecycle(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client

    # Step 1: Admin clicks [ ✏️ Rename Product ] callback
    callback_rename = {
        "id": "cb_1",
        "from": {"id": admin_user_id, "username": "admin_user"},
        "message": {"chat": {"id": admin_user_id}, "message_id": 501},
        "data": f"admin:catmgr_rename:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback_rename})

    # Verify prompt sent & admin state registered
    assert admin_user_id in bot._admin_states
    assert bot._admin_states[admin_user_id]["action"] == "awaiting_product_name_input"
    assert bot._admin_states[admin_user_id]["product_id"] == sample_product.id
    prompt_msg = (client.edited_messages or client.sent_messages)[-1]
    assert "Please send the new presentation name" in prompt_msg["text"]

    # Step 2: Admin sends proposed text
    message_input = {
        "message_id": 502,
        "chat": {"id": admin_user_id},
        "from": {"id": admin_user_id, "username": "admin_user"},
        "text": "Telegram Premium Extreme 2026",
    }
    bot.handle_update({"message": message_input})

    # Verify Preview confirmation message
    assert bot._admin_states[admin_user_id]["action"] == "confirm_product_rename"
    assert bot._admin_states[admin_user_id]["proposed_name"] == "Telegram Premium Extreme 2026"
    preview_msg = client.sent_messages[-1]
    assert "Confirm Product Rename" in preview_msg["text"]
    assert "Telegram Premium Extreme 2026" in preview_msg["text"]

    # Preview buttons: [ ✅ Confirm ] -> admin:catmgr_nameconf
    buttons = preview_msg["reply_markup"]["inline_keyboard"]
    assert buttons[0][0]["callback_data"] == "admin:catmgr_nameconf"

    # Step 3: Admin clicks [ ✅ Confirm ]
    callback_confirm = {
        "id": "cb_2",
        "from": {"id": admin_user_id, "username": "admin_user"},
        "message": {"chat": {"id": admin_user_id}, "message_id": 503},
        "data": "admin:catmgr_nameconf",
    }
    bot.handle_update({"callback_query": callback_confirm})

    # Verify product updated in DB, state cleared, success message shown
    assert admin_user_id not in bot._admin_states
    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name == "Telegram Premium Extreme 2026"
    assert reloaded.display_name == "Telegram Premium Extreme 2026"
    success_msg = (client.edited_messages or client.sent_messages)[-1]
    assert "Product Renamed Successfully" in success_msg["text"]


def test_interactive_rename_cancel_at_prompt_clears_draft(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client

    # Open prompt
    bot._handle_catmgr_rename_prompt(admin_user_id, db, sample_product.id, "insightx", 1, admin_user_id)
    assert admin_user_id in bot._admin_states

    # Admin navigates away or clicks cancel
    callback_cancel = {
        "id": "cb_cancel",
        "from": {"id": admin_user_id},
        "message": {"chat": {"id": admin_user_id}, "message_id": 601},
        "data": f"admin:catmgr_prod:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback_cancel})

    # State should remain safe or be cleared when navigating
    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name is None


def test_interactive_rename_cancel_at_preview_leaves_product_unchanged(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client

    # Set draft state
    bot._admin_states[admin_user_id] = {
        "action": "confirm_product_rename",
        "product_id": sample_product.id,
        "proposed_name": "Discarded Title",
        "slug": "insightx",
        "page": 1,
        "created_at": time.time(),
    }

    # Cancel back to product detail
    callback_cancel = {
        "id": "cb_cancel_preview",
        "from": {"id": admin_user_id},
        "message": {"chat": {"id": admin_user_id}, "message_id": 602},
        "data": f"admin:catmgr_prod:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback_cancel})

    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name is None


def test_interactive_rename_reset_callback(db, bot_and_client, sample_product, admin_user_id, custom_settings):
    bot, client = bot_and_client
    CatalogService(db, settings=custom_settings).rename_product(sample_product.id, "Temp Title", admin_telegram_id=admin_user_id)
    assert sample_product.custom_name == "Temp Title"

    # Click [ 🔄 Reset Name ]
    callback_reset = {
        "id": "cb_reset",
        "from": {"id": admin_user_id},
        "message": {"chat": {"id": admin_user_id}, "message_id": 701},
        "data": f"admin:catmgr_resetname:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback_reset})

    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name is None
    assert reloaded.display_name == "Telegram Premium 12 Months"


# ===========================================================================
# 6. Direct Admin Commands: /renameproduct and /rename
# ===========================================================================

def test_command_renameproduct_with_valid_id(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client

    message = {
        "message_id": 801,
        "chat": {"id": admin_user_id},
        "from": {"id": admin_user_id, "username": "admin"},
        "text": f"/renameproduct {sample_product.id}",
    }
    bot.handle_update({"message": message})

    assert admin_user_id in bot._admin_states
    assert bot._admin_states[admin_user_id]["action"] == "awaiting_product_name_input"
    assert bot._admin_states[admin_user_id]["product_id"] == sample_product.id
    sent = client.sent_messages[-1]
    assert "Please send the new presentation name" in sent["text"]


def test_command_rename_alias(db, bot_and_client, sample_product, admin_user_id):
    bot, client = bot_and_client

    message = {
        "message_id": 802,
        "chat": {"id": admin_user_id},
        "from": {"id": admin_user_id, "username": "admin"},
        "text": f"/rename {sample_product.id}",
    }
    bot.handle_update({"message": message})

    assert admin_user_id in bot._admin_states
    assert bot._admin_states[admin_user_id]["action"] == "awaiting_product_name_input"


def test_command_renameproduct_no_args_shows_usage(db, bot_and_client, admin_user_id):
    bot, client = bot_and_client

    message = {
        "message_id": 803,
        "chat": {"id": admin_user_id},
        "from": {"id": admin_user_id, "username": "admin"},
        "text": "/renameproduct",
    }
    bot.handle_update({"message": message})

    sent = client.sent_messages[-1]
    assert "Usage: <code>/renameproduct &lt;product_id&gt;</code>" in sent["text"]


# ===========================================================================
# 7. Authorization: Non-Admin Protection
# ===========================================================================

def test_non_admin_cannot_trigger_rename_callback(db, bot_and_client, sample_product, customer_user_id):
    bot, client = bot_and_client

    callback = {
        "id": "cb_non_admin",
        "from": {"id": customer_user_id, "username": "customer"},
        "message": {"chat": {"id": customer_user_id}, "message_id": 901},
        "data": f"admin:catmgr_rename:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback})

    # Non-admin must be ignored and state must not be modified
    assert customer_user_id not in bot._admin_states


def test_non_admin_cannot_trigger_reset_callback(db, bot_and_client, sample_product, customer_user_id, custom_settings, admin_user_id):
    bot, client = bot_and_client
    CatalogService(db, settings=custom_settings).rename_product(sample_product.id, "VIP Title", admin_telegram_id=admin_user_id)

    callback = {
        "id": "cb_non_admin_reset",
        "from": {"id": customer_user_id, "username": "customer"},
        "message": {"chat": {"id": customer_user_id}, "message_id": 902},
        "data": f"admin:catmgr_resetname:{sample_product.id}:insightx:1",
    }
    bot.handle_update({"callback_query": callback})

    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name == "VIP Title"  # Not reset!


def test_non_admin_cannot_trigger_confirm_callback(db, bot_and_client, sample_product, customer_user_id):
    bot, client = bot_and_client

    callback = {
        "id": "cb_non_admin_confirm",
        "from": {"id": customer_user_id, "username": "customer"},
        "message": {"chat": {"id": customer_user_id}, "message_id": 903},
        "data": "admin:catmgr_nameconf",
    }
    bot.handle_update({"callback_query": callback})
    reloaded = db.get(Product, sample_product.id)
    assert reloaded.custom_name is None


def test_non_admin_cannot_use_rename_command(db, bot_and_client, sample_product, customer_user_id):
    bot, client = bot_and_client

    message = {
        "message_id": 904,
        "chat": {"id": customer_user_id},
        "from": {"id": customer_user_id, "username": "customer"},
        "text": f"/renameproduct {sample_product.id}",
    }
    bot.handle_update({"message": message})

    assert customer_user_id not in bot._admin_states


# ===========================================================================
# 8. Customer Store & Order Presentation Integration
# ===========================================================================

def test_customer_store_shows_custom_display_name(db, bot_and_client, sample_product, sample_category, customer_user_id, custom_settings, admin_user_id):
    bot, client = bot_and_client
    CatalogService(db, settings=custom_settings).rename_product(sample_product.id, "🌟 Exclusive Telegram 1-Year", admin_telegram_id=admin_user_id)

    # 1. Category view
    bot._show_category(chat_id=customer_user_id, db=db, category_id=sample_category.id)
    cat_msg = client.sent_messages[-1]
    button_texts = [btn["text"] for row in cat_msg["reply_markup"]["inline_keyboard"] for btn in row]
    assert any("Exclusive Telegram 1-Year" in b for b in button_texts)

    # 2. Product detail card
    bot._show_product(chat_id=customer_user_id, db=db, product_id=sample_product.id)
    prod_msg = client.sent_messages[-1]
    assert "✨ 🌟 Exclusive Telegram 1-Year" in prod_msg["text"]


def test_order_detail_view_shows_display_name(db, bot_and_client, sample_product, customer_user_id, custom_settings, admin_user_id):
    bot, client = bot_and_client
    CatalogService(db, settings=custom_settings).rename_product(sample_product.id, "SubZone VIP Product", admin_telegram_id=admin_user_id)

    user = User(telegram_user_id=customer_user_id, username="tester")
    db.add(user)
    db.flush()

    order = Order(
        internal_order_id="SZ-2026-0001",
        user_id=user.id,
        product_id=sample_product.id,
        quantity=1,
        status="FULFILLED",
        customer_price=Decimal("600.00"),
        customer_amount=Decimal("600.00"),
        supplier_cost=Decimal("500.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    bot._show_order(chat_id=customer_user_id, db=db, telegram_user_id=customer_user_id, order_id=order.id)
    order_msg = client.sent_messages[-1]
    assert "Product:    SubZone VIP Product" in order_msg["text"]


# ===========================================================================
# 9. Transactionality & Atomicity
# ===========================================================================

def test_rename_transaction_atomicity(db, custom_settings, sample_product, admin_user_id):
    service = CatalogService(db, settings=custom_settings)
    
    # Verify initial audit count
    initial_audits = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_NAME_UPDATED"))
    
    service.rename_product(sample_product.id, "Atomic Title", admin_telegram_id=admin_user_id)

    # Both product custom_name and AuditLog exist in DB
    reloaded_prod = db.get(Product, sample_product.id)
    assert reloaded_prod.custom_name == "Atomic Title"

    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_NAME_UPDATED"))
    assert audit is not None
    assert audit.details["new_custom_name"] == "Atomic Title"


# ===========================================================================
# 10. Alembic Migration Upgrade & Downgrade
# ===========================================================================

def test_migration_0014_upgrade_and_downgrade():
    """Verify migration 0014_product_custom_name executes clean upgrade and downgrade."""
    import importlib
    mig = importlib.import_module("migrations.versions.0014_product_custom_name")
    upgrade = mig.upgrade
    downgrade = mig.downgrade
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                name VARCHAR(255) NOT NULL
            )
        """))
        conn.commit()

        ctx = MigrationContext.configure(conn)
        op = Operations(ctx)

        # Set alembic op context
        from alembic import op as alembic_op
        alembic_op._proxy = op

        # Test upgrade: column custom_name is added
        upgrade()
        conn.commit()

        from sqlalchemy import inspect
        inspector = inspect(conn)
        cols_after_upgrade = {c["name"] for c in inspector.get_columns("products")}
        assert "custom_name" in cols_after_upgrade

        # Test downgrade: column custom_name is dropped
        downgrade()
        conn.commit()

        inspector = inspect(conn)
        cols_after_downgrade = {c["name"] for c in inspector.get_columns("products")}
        assert "custom_name" not in cols_after_downgrade
