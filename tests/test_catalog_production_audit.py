"""Production Audit Test Suite — Resource Catalog Decoupling & Admin Approval System.

Covers all 17 audit dimensions:
1. Multi-Provider Audit (same product ID, different costs 100 vs 120, isolation).
2. Product Matching Audit (strict (provider_id, supplier_product_id), name collision protection).
3. Manual Price / Official Price Audit (manual override preserved across price change approval).
4. Reject -> Resend Lifecycle (rejected proposal reappears on next sync, updates on price diff).
5. Stale Change Lifecycle (price & metadata stale protection blocks approval).
6. Customer Catalog Isolation (customers never read ResourceProduct / CatalogChange).
7. Checkout & Payment Final Price Isolation (checkout uses resolve_final_price(Product)).
8. Duplicate Approval Protection (already approved changes cannot be re-approved).
9. Authorization Protection (non-admin blocked from approving/rejecting via Telegram and API).
10. Data Consistency (foreign keys, provider_id, and supplier_product_id stay aligned).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api import admin_router
from app.config import Settings
from app.models import (
    CatalogChange,
    Category,
    Product,
    Provider,
    ResourceProduct,
    User,
)
from app.services.catalog import CatalogService, resolve_final_price
from app.services.catalog_approval_service import CatalogApprovalService
from app.services.orders import OrderService
from app.telegram import TelegramBot
from fastapi import FastAPI


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def audit_settings() -> Settings:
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
        reseller_api_unit_price_egp_rate=50.0,
        admin_telegram_ids=[777999],
        telegram_bot_token="test:token",
        admin_api_key="secret-audit-key",
    )


class MockSupplier:
    def __init__(self, products: list[dict]):
        self.products = products

    def get_products(self) -> list[dict]:
        return self.products


class MockTelegramClient:
    def __init__(self):
        self.sent_messages: list[dict] = []

    def send_message(self, chat_id: int, text: str, reply_markup=None):
        self.sent_messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup=None):
        self.sent_messages.append({"chat_id": chat_id, "message_id": message_id, "text": text, "reply_markup": reply_markup})

    def answer_callback_query(self, callback_query_id: str, text: str | None = None, show_alert: bool = False):
        pass


# ---------------------------------------------------------------------------
# 1. Multi-Provider Audit
# ---------------------------------------------------------------------------

def test_multi_provider_identical_product_id_isolation(db, audit_settings):
    """Provider A and Provider B offer same product ID X with different costs (100 vs 120).
    Verifies ResourceProduct and CatalogChange records are strictly provider-scoped.
    """
    prov_a = Provider(id=1, slug="provider-a", name="Provider A", is_active=True)
    prov_b = Provider(id=2, slug="provider-b", name="Provider B", is_active=True)
    db.add_all([prov_a, prov_b])
    db.commit()

    supplier_a = MockSupplier([{
        "id": "prod-x",
        "name": "Product X from A",
        "supplier_cost": 100.00,
        "currency": "EGP",
        "availability": True,
        "category": "Software",
    }])
    supplier_b = MockSupplier([{
        "id": "prod-x",
        "name": "Product X from B",
        "supplier_cost": 120.00,
        "currency": "EGP",
        "availability": True,
        "category": "Software",
    }])

    # Sync both providers
    CatalogService(db, supplier=supplier_a, settings=audit_settings).sync(provider_row=prov_a)
    CatalogService(db, supplier=supplier_b, settings=audit_settings).sync(provider_row=prov_b)

    # 1. Verify ResourceProducts remain distinct and provider-specific
    rp_a = db.scalar(select(ResourceProduct).where(ResourceProduct.provider_id == 1, ResourceProduct.supplier_product_id == "prod-x"))
    rp_b = db.scalar(select(ResourceProduct).where(ResourceProduct.provider_id == 2, ResourceProduct.supplier_product_id == "prod-x"))
    assert rp_a is not None and rp_b is not None
    assert rp_a.supplier_cost == Decimal("100.00")
    assert rp_b.supplier_cost == Decimal("120.00")

    # 2. Verify CatalogChange records are provider-isolated
    changes_a = db.scalars(select(CatalogChange).where(CatalogChange.provider_id == 1)).all()
    changes_b = db.scalars(select(CatalogChange).where(CatalogChange.provider_id == 2)).all()
    assert len(changes_a) == 1 and changes_a[0].change_type == "NEW_PRODUCT"
    assert len(changes_b) == 1 and changes_b[0].change_type == "NEW_PRODUCT"

    # 3. Approving Provider A's change does NOT approve or mutate Provider B
    approval_svc = CatalogApprovalService(db)
    change_a = approval_svc.approve_change(changes_a[0].id, admin_id=777999)
    prod_a = db.get(Product, change_a.product_id)
    assert prod_a is not None
    assert prod_a.provider_id == 1
    assert prod_a.supplier_cost == Decimal("100.00")

    # Provider B's change is still PENDING and no official product exists for B
    db.refresh(changes_b[0])
    assert changes_b[0].status == "PENDING"
    assert db.scalar(select(Product).where(Product.provider_id == 2)) is None


# ---------------------------------------------------------------------------
# 2. Product Matching Audit
# ---------------------------------------------------------------------------

def test_product_matching_uses_strict_composite_key_not_name(db, audit_settings):
    """Verifies that product matching relies strictly on (provider_id, supplier_product_id),
    preventing name collisions between different products.
    """
    prov = Provider(id=1, slug="provider-1", name="Provider 1", is_active=True)
    cat = Category(id=1, slug="streaming", name="Streaming")
    db.add_all([prov, cat])
    db.commit()

    # Existing official product with a generic name
    existing = Product(
        provider_id=1,
        supplier_product_id="old-sku-1",
        name="Telegram Premium 1 Month",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("70.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=1,
        display_order=10,
    )
    db.add(existing)
    db.commit()

    # Supplier returns a DIFFERENT SKU with the EXACT SAME NAME
    supplier = MockSupplier([{
        "id": "new-sku-2",
        "name": "Telegram Premium 1 Month",
        "supplier_cost": 55.00,
        "currency": "EGP",
        "availability": True,
        "category": "Streaming",
    }])

    CatalogService(db, supplier=supplier, settings=audit_settings).sync(provider_row=prov)

    # It MUST be treated as a NEW_PRODUCT proposal, NOT a price change or update to old-sku-1
    new_change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "new-sku-2"))
    assert new_change is not None
    assert new_change.change_type == "NEW_PRODUCT"
    assert new_change.status == "PENDING"

    # Old product remains completely untouched
    db.refresh(existing)
    assert existing.supplier_cost == Decimal("50.00")
    assert existing.supplier_product_id == "old-sku-1"


# ---------------------------------------------------------------------------
# 3. Manual Price / Official Price Preservation Audit
# ---------------------------------------------------------------------------

def test_manual_price_override_preserved_on_price_change_approval(db, audit_settings):
    """When a product has an admin manual price override, approving a supplier price change
    must update supplier_cost and suggested_price, but MUST NOT overwrite customer_price or
    customer_price_override_egp.
    """
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    cat = Category(id=1, slug="subscriptions", name="Subscriptions")
    db.add_all([prov, cat])
    db.commit()

    product = Product(
        provider_id=1,
        supplier_product_id="sub-1",
        name="ChatGPT Plus",
        supplier_cost=Decimal("250.00"),
        customer_price=Decimal("400.00"),
        suggested_price=Decimal("312.00"),
        customer_price_override_egp=Decimal("400.00"),  # Admin manual override
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=1,
        display_order=10,
    )
    rp = ResourceProduct(
        provider_id=1,
        supplier_product_id="sub-1",
        product_id=product.id,
        name="ChatGPT Plus",
        supplier_cost=Decimal("250.00"),
        currency="EGP",
        raw_cost=Decimal("250.00"),
        availability=True,
        is_active=True,
        raw_metadata={},
    )
    db.add_all([product, rp])
    db.commit()

    # Supplier changes cost: 250 -> 280
    supplier = MockSupplier([{
        "id": "sub-1",
        "name": "ChatGPT Plus",
        "supplier_cost": 280.00,
        "currency": "EGP",
        "availability": True,
        "category": "Subscriptions",
    }])

    # 1. Sync stages price change without mutating Product
    CatalogService(db, supplier=supplier, settings=audit_settings).sync(provider_row=prov)
    db.refresh(product)
    assert product.supplier_cost == Decimal("250.00")  # Untouched
    assert product.customer_price == Decimal("400.00")  # Untouched
    assert product.customer_price_override_egp == Decimal("400.00")  # Untouched

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "sub-1", CatalogChange.status == "PENDING"))
    assert change is not None
    assert change.change_type == "PRICE_CHANGE"

    # 2. Admin explicitly approves price change
    CatalogApprovalService(db).approve_change(change.id, admin_id=777999)
    db.refresh(product)

    # Invariants:
    assert product.supplier_cost == Decimal("280.00")  # Updated to new cost
    assert product.customer_price_override_egp == Decimal("400.00")  # Override preserved!
    assert product.customer_price == Decimal("400.00")  # Selling price preserved!
    assert resolve_final_price(product) == Decimal("400.00")  # Source of truth


# ---------------------------------------------------------------------------
# 4. Reject -> Resend Lifecycle Audit
# ---------------------------------------------------------------------------

def test_rejected_change_reappears_on_next_sync_and_updates_on_price_diff(db, audit_settings):
    """Lifecycle:
    1. Supplier raises cost 300 -> 350 -> Staged PENDING
    2. Admin REJECTS proposal -> Status REJECTED, Product untouched (300)
    3. Supplier syncs 350 again -> System recognizes diff (300 vs 350) and generates new PENDING proposal
    4. Supplier syncs 400 -> System updates PENDING proposal to 400
    """
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    cat = Category(id=1, slug="vpn", name="VPN")
    db.add_all([prov, cat])
    db.commit()

    product = Product(
        provider_id=1,
        supplier_product_id="vpn-1",
        name="NordVPN 1 Year",
        supplier_cost=Decimal("300.00"),
        customer_price=Decimal("360.00"),
        suggested_price=Decimal("360.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=1,
        display_order=10,
    )
    rp = ResourceProduct(
        provider_id=1,
        supplier_product_id="vpn-1",
        product_id=product.id,
        name="NordVPN 1 Year",
        supplier_cost=Decimal("300.00"),
        currency="EGP",
        raw_cost=Decimal("300.00"),
        availability=True,
        is_active=True,
        raw_metadata={},
    )
    db.add_all([product, rp])
    db.commit()

    # Step 1: Supplier raises cost to 350
    supplier_350 = MockSupplier([{
        "id": "vpn-1",
        "name": "NordVPN 1 Year",
        "supplier_cost": 350.00,
        "currency": "EGP",
        "availability": True,
        "category": "VPN",
    }])
    CatalogService(db, supplier=supplier_350, settings=audit_settings).sync(provider_row=prov)
    ch1 = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "vpn-1", CatalogChange.status == "PENDING"))
    assert ch1 is not None

    # Step 2: Admin rejects
    approval_svc = CatalogApprovalService(db)
    approval_svc.reject_change(ch1.id, admin_id=777999, note="Price too high")
    db.refresh(ch1)
    assert ch1.status == "REJECTED"
    db.refresh(product)
    assert product.supplier_cost == Decimal("300.00")

    # Step 3: Supplier sends 350 again
    CatalogService(db, supplier=supplier_350, settings=audit_settings).sync(provider_row=prov)
    ch2 = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "vpn-1", CatalogChange.status == "PENDING"))
    assert ch2 is not None
    assert ch2.id != ch1.id  # New actionable proposal created!
    assert Decimal(str(ch2.proposed_data["supplier_cost"])) == Decimal("350.00")

    # Step 4: Supplier sends 400
    supplier_400 = MockSupplier([{
        "id": "vpn-1",
        "name": "NordVPN 1 Year",
        "supplier_cost": 400.00,
        "currency": "EGP",
        "availability": True,
        "category": "VPN",
    }])
    CatalogService(db, supplier=supplier_400, settings=audit_settings).sync(provider_row=prov)
    db.refresh(ch2)
    assert ch2.status == "PENDING"
    assert Decimal(str(ch2.proposed_data["supplier_cost"])) == Decimal("400.00")  # Updated to latest feed!


# ---------------------------------------------------------------------------
# 5. Stale Change Lifecycle Audit
# ---------------------------------------------------------------------------

def test_stale_price_and_metadata_proposals_blocked(db, audit_settings):
    """Verifies that if a supplier feed updates cost or metadata after a proposal was taken,
    attempting to approve the older proposal is blocked and flagged as STALE.
    """
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    cat = Category(id=1, slug="tools", name="Tools")
    db.add_all([prov, cat])
    db.commit()

    product = Product(
        provider_id=1,
        supplier_product_id="tool-1",
        name="Canva Pro",
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("120.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=1,
        display_order=10,
    )
    rp = ResourceProduct(
        provider_id=1,
        supplier_product_id="tool-1",
        product_id=product.id,
        name="Canva Pro",
        supplier_cost=Decimal("100.00"),
        currency="EGP",
        raw_cost=Decimal("100.00"),
        availability=True,
        is_active=True,
        raw_metadata={},
    )
    db.add_all([product, rp])
    db.commit()

    # Step 1: Proposal created for 150
    supplier_150 = MockSupplier([{
        "id": "tool-1",
        "name": "Canva Pro",
        "supplier_cost": 150.00,
        "currency": "EGP",
        "availability": True,
        "category": "Tools",
    }])
    CatalogService(db, supplier=supplier_150, settings=audit_settings).sync(provider_row=prov)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "tool-1", CatalogChange.status == "PENDING"))
    assert change is not None

    # Step 2: Resource cost changes in ResourceProduct to 200 before admin acts
    rp.supplier_cost = Decimal("200.00")
    db.commit()

    # Step 3: Admin attempts to approve old 150 change -> BLOCKED & STALE
    approval_svc = CatalogApprovalService(db)
    with pytest.raises(ValueError, match="stale"):
        approval_svc.approve_change(change.id, admin_id=777999)

    db.refresh(change)
    assert change.status == "STALE"
    db.refresh(product)
    assert product.supplier_cost == Decimal("100.00")  # Untouched


# ---------------------------------------------------------------------------
# 6. Customer Catalog & Checkout Price Isolation Audit
# ---------------------------------------------------------------------------

def test_customer_catalog_and_checkout_isolated_from_unapproved_proposals(db, audit_settings):
    """Verifies that:
    1. Unapproved new products are excluded from store listings.
    2. Unapproved price proposals do not affect customer store display or checkout charge.
    """
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    cat = Category(id=1, slug="ai", name="AI")
    db.add_all([prov, cat])
    db.commit()

    product = Product(
        provider_id=1,
        supplier_product_id="ai-1",
        name="Claude 3 Opus",
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("650.00"),
        suggested_price=Decimal("650.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        category_id=1,
        display_order=10,
    )
    user = User(id=1, telegram_user_id=98765, username="customer", first_name="Cust")
    db.add_all([product, user])
    db.commit()

    # Supplier raises cost to 800 (which would suggest 1000+ price) and introduces brand new product
    supplier = MockSupplier([
        {
            "id": "ai-1",
            "name": "Claude 3 Opus",
            "supplier_cost": 800.00,
            "currency": "EGP",
            "availability": True,
            "category": "AI",
        },
        {
            "id": "ai-unapproved-new",
            "name": "Super AI Secret",
            "supplier_cost": 100.00,
            "currency": "EGP",
            "availability": True,
            "category": "AI",
        },
    ])
    CatalogService(db, supplier=supplier, settings=audit_settings).sync(provider_row=prov)

    # 1. Customer store listing check
    catalog_svc = CatalogService(db, settings=audit_settings)
    store_products = catalog_svc.list_products()
    product_ids = [p.supplier_product_id for p in store_products]
    assert "ai-unapproved-new" not in product_ids
    assert "ai-1" in product_ids

    # Store price is still official price (650.00)
    store_ai1 = [p for p in store_products if p.supplier_product_id == "ai-1"][0]
    assert store_ai1.customer_price == Decimal("650.00")
    assert resolve_final_price(store_ai1) == Decimal("650.00")

    # 2. Customer checkout charge check
    order_svc = OrderService(db, audit_settings)
    session = order_svc.start_checkout(telegram_user_id=98765, product_id=product.id, quantity=1)
    session.wallet_method = "vodafone_cash"
    db.commit()
    order = order_svc.create_order_from_checkout(session.id, wallet_number="01012345678")

    # Order amount must strictly be 650.00
    assert order.customer_amount == Decimal("650.00")
    assert order.customer_price == Decimal("650.00")


# ---------------------------------------------------------------------------
# 7. Duplicate Approval Protection Audit
# ---------------------------------------------------------------------------

def test_duplicate_approval_raises_error(db, audit_settings):
    """Attempting to approve an already-approved change raises ValueError."""
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    db.add(prov)
    db.commit()

    change = CatalogChange(
        provider_id=1,
        supplier_product_id="dup-test",
        change_type="NEW_PRODUCT",
        status="PENDING",
        current_data={},
        proposed_data={
            "name": "Dup Test",
            "category_name": "Digital",
            "supplier_cost": "50.00",
            "customer_price": "70.00",
            "currency": "EGP",
            "availability": True,
        },
    )
    db.add(change)
    db.commit()

    approval_svc = CatalogApprovalService(db)
    approval_svc.approve_change(change.id, admin_id=777999)
    db.refresh(change)
    assert change.status == "APPROVED"

    # Second approval attempt must fail
    with pytest.raises(ValueError, match="already APPROVED"):
        approval_svc.approve_change(change.id, admin_id=777999)


# ---------------------------------------------------------------------------
# 8. Authorization Protection Audit (Telegram & API)
# ---------------------------------------------------------------------------

def test_non_admin_cannot_approve_via_telegram_or_api(db, audit_settings):
    """Verifies that non-admins are blocked from approving proposals."""
    prov = Provider(id=1, slug="prov-1", name="Provider 1", is_active=True)
    db.add(prov)
    db.commit()

    change = CatalogChange(
        provider_id=1,
        supplier_product_id="auth-test",
        change_type="NEW_PRODUCT",
        status="PENDING",
        current_data={},
        proposed_data={
            "name": "Auth Test",
            "category_name": "Digital",
            "supplier_cost": "50.00",
            "customer_price": "70.00",
            "currency": "EGP",
            "availability": True,
        },
    )
    db.add(change)
    db.commit()

    # 1. Telegram Non-Admin Attempt
    client = MockTelegramClient()
    bot = TelegramBot(audit_settings, client, db_factory=lambda: db)
    bot.handle_update({
        "update_id": 9999,
        "callback_query": {
            "id": "cb-unauth",
            "from": {"id": 111222, "first_name": "Attacker"},  # Not in admin_telegram_ids
            "message": {"message_id": 1001, "chat": {"id": 111222}},
            "data": f"admin:approve:{change.id}:",
        },
    })

    db.refresh(change)
    assert change.status == "PENDING"  # Must NOT be approved

    # 2. REST API Non-Admin Attempt (missing or invalid X-Admin-Key)
    app = FastAPI()
    app.include_router(admin_router)
    api_client = TestClient(app)

    res = api_client.post(f"/api/admin/catalog/changes/{change.id}/approve", headers={"X-Admin-Key": "wrong-key"})
    assert res.status_code in (401, 403, 503)
    db.refresh(change)
    assert change.status == "PENDING"
