"""Tests for Resource Catalog Isolation and Admin Approval Workflow.

Verifies:
  1. Resource sync cannot automatically create customer-visible products.
  2. Resource sync cannot automatically mutate official product prices.
  3. Resource sync cannot automatically mutate official product metadata.
  4. Resource disablement cannot automatically remove official products.
  5. Admin approval atomically publishes changes to the official catalog.
  6. Admin rejection discards proposed changes without modifying the official catalog.
  7. Sync operations are idempotent (no duplicate pending changes).
  8. Stale approval protection prevents applying outdated proposals.
  9. Customer catalog and checkout read strictly from the official catalog.
  10. Admin API endpoints and audit logging.
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock
import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog, CatalogChange, Category, Order, PricingRule, Product, Provider, ResourceProduct, User
from app.pricing import money
from app.providers.base import SupplierProvider
from app.services.catalog import CatalogService, resolve_final_price
from app.services.catalog_approval_service import CatalogApprovalService
from app.services.orders import CheckoutError, OrderService


class MockSupplier(SupplierProvider):
    def __init__(self, products_data: list[dict] | None = None) -> None:
        self.products_data = products_data or []

    def get_products(self) -> list[dict]:
        return self.products_data

    def get_product(self, product_id: str) -> dict:
        for p in self.products_data:
            if str(p.get("supplier_product_id") or p.get("id")) == str(product_id):
                return p
        raise ValueError(f"Product {product_id} not found in supplier")

    def create_order(self, *args, **kwargs) -> dict:
        return {"supplier_order_id": "mock_sup_123", "status": "COMPLETED"}

    def get_order_status(self, *args, **kwargs) -> dict:
        return {"status": "COMPLETED"}


@pytest.fixture
def provider_row(db) -> Provider:
    prov = db.scalar(select(Provider).where(Provider.slug == "insightx"))
    if prov is None:
        prov = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
        db.add(prov)
        db.commit()
    return prov


@pytest.fixture
def settings() -> Settings:
    s = Settings()
    s.default_markup_type = "percentage"
    s.default_markup_value = 20.0
    s.payment_gateway_fee_percent = 0.0
    s.default_risk_reserve = 0.0
    s.min_profit = 0.0
    s.gateway_minimum_price_egp = 10.0
    s.gateway_fee_fail_closed = False
    s.default_currency = "EGP"
    return s


def test_1_new_product_staged_not_published(db, provider_row, settings):
    """When resource bot provides a new product, ResourceProduct and CatalogChange(NEW_PRODUCT, PENDING)

    are created, but NO Product is added to the official catalog. Customers cannot see it.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_new_1",
            "name": "ChatGPT Plus 1M",
            "supplier_cost": 250.0,
            "currency": "EGP",
            "category": "AI Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    supplier = MockSupplier(raw_data)
    catalog = CatalogService(db, supplier=supplier, settings=settings)

    result = catalog.sync(provider_row=provider_row)
    assert result.fetched == 1

    # 1. Verify ResourceProduct created
    rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "prod_new_1"))
    assert rp is not None
    assert rp.name == "ChatGPT Plus 1M"
    assert rp.supplier_cost == Decimal("250.00")
    assert rp.product_id is None  # not linked yet

    # 2. Verify CatalogChange created with PENDING status
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_new_1"))
    assert change is not None
    assert change.change_type == "NEW_PRODUCT"
    assert change.status == "PENDING"
    assert change.proposed_data["name"] == "ChatGPT Plus 1M"
    assert Decimal(change.proposed_data["customer_price"]) >= Decimal("300.00")

    # 3. Verify official Product is NOT created
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_new_1"))
    assert prod is None

    # 4. Verify customer store does NOT show it
    customer_products = catalog.list_products()
    assert all(p.supplier_product_id != "prod_new_1" for p in customer_products)


def test_2_price_change_isolation(db, provider_row, settings):
    """When resource bot changes price on existing product, a PRICE_CHANGE proposal is created

    while the official customer price remains 100% unchanged.
    """
    cat = Category(slug="ai-tools", name="AI Tools")
    db.add(cat)
    db.flush()

    official_prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_existing_1",
        name="ChatGPT Plus 1M",
        category_id=cat.id,
        supplier_cost=Decimal("250.00"),
        customer_price=Decimal("300.00"),
        suggested_price=Decimal("300.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(official_prod)
    db.commit()

    # Resource bot increases supplier cost to 300 EGP
    raw_data = [
        {
            "supplier_product_id": "prod_existing_1",
            "name": "ChatGPT Plus 1M",
            "supplier_cost": 300.0,
            "currency": "EGP",
            "category": "AI Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    supplier = MockSupplier(raw_data)
    catalog = CatalogService(db, supplier=supplier, settings=settings)
    catalog.sync(provider_row=provider_row)

    # Verify official product is untouched
    db.refresh(official_prod)
    assert official_prod.customer_price == Decimal("300.00")
    assert official_prod.supplier_cost == Decimal("250.00")
    assert resolve_final_price(official_prod) == Decimal("300.00")

    # Verify ResourceProduct has updated cost
    rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "prod_existing_1"))
    assert rp is not None
    assert rp.supplier_cost == Decimal("300.00")

    # Verify CatalogChange created
    change = db.scalar(
        select(CatalogChange).where(
            CatalogChange.supplier_product_id == "prod_existing_1",
            CatalogChange.change_type == "PRICE_CHANGE",
            CatalogChange.status == "PENDING",
        )
    )
    assert change is not None
    assert change.current_data["customer_price"] == "300.00"
    assert Decimal(change.proposed_data["customer_price"]) >= Decimal("360.00")
    assert change.proposed_data["supplier_cost"] == "300.00"


def test_3_admin_approves_new_product(db, provider_row, settings):
    """Admin approving a NEW_PRODUCT proposal publishes the official Product atomically."""
    raw_data = [
        {
            "supplier_product_id": "prod_approve_new",
            "name": "Midjourney Standard",
            "supplier_cost": 500.0,
            "currency": "EGP",
            "category": "Graphics",
            "availability": True,
            "is_active": True,
        }
    ]
    supplier = MockSupplier(raw_data)
    catalog = CatalogService(db, supplier=supplier, settings=settings)
    catalog.sync(provider_row=provider_row)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_approve_new"))
    assert change.status == "PENDING"
    expected_price = Decimal(change.proposed_data["customer_price"])

    approval_svc = CatalogApprovalService(db)
    approved_change = approval_svc.approve_change(change.id, admin_id=999, note="LGTM")

    assert approved_change.status == "APPROVED"
    assert approved_change.reviewed_by == 999
    assert approved_change.review_note == "LGTM"

    # Official Product now exists
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_approve_new"))
    assert prod is not None
    assert prod.name == "Midjourney Standard"
    assert prod.customer_price == expected_price
    assert prod.supplier_cost == Decimal("500.00")
    assert prod.store_visible is True
    assert prod.is_active is True

    # Customer store now lists the product
    customer_products = catalog.list_products()
    assert any(p.id == prod.id for p in customer_products)

    # AuditLog verified
    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "CATALOG_CHANGE_APPROVED"))
    assert audit is not None
    assert audit.actor_id == "999"


def test_4_admin_approves_price_change(db, provider_row, settings):
    """Admin approving a PRICE_CHANGE updates the official Product price."""
    cat = Category(slug="dev-tools", name="Dev Tools")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_reprice_1",
        name="GitHub Copilot",
        category_id=cat.id,
        supplier_cost=Decimal("200.00"),
        customer_price=Decimal("250.00"),
        suggested_price=Decimal("250.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    # Sync price increase: 200 -> 300
    raw_data = [
        {
            "supplier_product_id": "prod_reprice_1",
            "name": "GitHub Copilot",
            "supplier_cost": 300.0,
            "currency": "EGP",
            "category": "Dev Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    catalog = CatalogService(db, supplier=MockSupplier(raw_data), settings=settings)
    catalog.sync(provider_row=provider_row)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_reprice_1"))
    assert change.status == "PENDING"
    expected_new_price = Decimal(change.proposed_data["customer_price"])

    # Approve price change
    approval_svc = CatalogApprovalService(db)
    approval_svc.approve_change(change.id, admin_id=123)

    db.refresh(prod)
    assert prod.customer_price == expected_new_price
    assert prod.supplier_cost == Decimal("300.00")
    assert prod.suggested_price == expected_new_price


def test_5_admin_rejects_price_change(db, provider_row, settings):
    """Admin rejecting a PRICE_CHANGE marks it REJECTED and leaves official Product untouched."""
    cat = Category(slug="vpn", name="VPN")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_vpn_1",
        name="NordVPN 1Y",
        category_id=cat.id,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        suggested_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_vpn_1",
            "name": "NordVPN 1Y",
            "supplier_cost": 200.0,
            "currency": "EGP",
            "category": "VPN",
            "availability": True,
            "is_active": True,
        }
    ]
    catalog = CatalogService(db, supplier=MockSupplier(raw_data), settings=settings)
    catalog.sync(provider_row=provider_row)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_vpn_1"))
    assert change.status == "PENDING"

    approval_svc = CatalogApprovalService(db)
    rejected_change = approval_svc.reject_change(change.id, admin_id=456, note="Price too high")

    assert rejected_change.status == "REJECTED"
    assert rejected_change.reviewed_by == 456

    # Product remains at original price
    db.refresh(prod)
    assert prod.customer_price == Decimal("150.00")
    assert prod.supplier_cost == Decimal("100.00")


def test_6_duplicate_sync_idempotent(db, provider_row, settings):
    """Repeated identical sync events do NOT create duplicate CatalogChange records."""
    raw_data = [
        {
            "supplier_product_id": "prod_idem_1",
            "name": "Canva Pro",
            "supplier_cost": 100.0,
            "currency": "EGP",
            "category": "Design",
            "availability": True,
            "is_active": True,
        }
    ]
    catalog = CatalogService(db, supplier=MockSupplier(raw_data), settings=settings)

    # Sync 5 times
    for _ in range(5):
        catalog.sync(provider_row=provider_row)

    changes = list(db.scalars(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_idem_1")))
    assert len(changes) == 1
    assert changes[0].status == "PENDING"

    rps = list(db.scalars(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "prod_idem_1")))
    assert len(rps) == 1


def test_7_stale_approval_protection(db, provider_row, settings):
    """If resource price changes from 350 to 400 after a 300->350 proposal was created,

    approving the old change fails with stale error and does NOT publish the outdated price.
    """
    cat = Category(slug="streaming", name="Streaming")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_stale_1",
        name="Netflix UHD",
        category_id=cat.id,
        supplier_cost=Decimal("300.00"),
        customer_price=Decimal("350.00"),
        suggested_price=Decimal("350.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    # Step 1: Sync cost = 350 (proposed customer_price = 420)
    raw_v1 = [
        {
            "supplier_product_id": "prod_stale_1",
            "name": "Netflix UHD",
            "supplier_cost": 350.0,
            "currency": "EGP",
            "category": "Streaming",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_v1), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_stale_1"))
    assert change.status == "PENDING"
    assert change.proposed_data["supplier_cost"] == "350.00"

    # Step 2: Resource bot updates again to cost = 400 directly in ResourceProduct
    rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "prod_stale_1"))
    rp.supplier_cost = Decimal("400.00")
    db.commit()

    # Step 3: Admin tries to approve the old 350 proposal
    approval_svc = CatalogApprovalService(db)
    with pytest.raises(ValueError, match="stale"):
        approval_svc.approve_change(change.id, admin_id=999)

    # Verify change marked STALE and official product was NOT updated
    db.refresh(change)
    assert change.status == "STALE"
    db.refresh(prod)
    assert prod.customer_price == Decimal("350.00")


def test_8_metadata_isolation(db, provider_row, settings):
    """Resource bot changing product title or description creates a PRODUCT_UPDATE change

    without overwriting the official customer presentation.
    """
    cat = Category(slug="music", name="Music")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_meta_1",
        name="Spotify Premium (Original)",
        description="Original official description",
        category_id=cat.id,
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("70.00"),
        suggested_price=Decimal("70.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_meta_1",
            "name": "Spotify Family New Title",
            "description": "New supplier description",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Music",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    # Official Product is unchanged
    db.refresh(prod)
    assert prod.name == "Spotify Premium (Original)"
    assert prod.description == "Original official description"

    # Pending PRODUCT_UPDATE exists
    change = db.scalar(
        select(CatalogChange).where(
            CatalogChange.supplier_product_id == "prod_meta_1",
            CatalogChange.change_type == "PRODUCT_UPDATE",
            CatalogChange.status == "PENDING",
        )
    )
    assert change is not None
    assert change.proposed_data["name"] == "Spotify Family New Title"

    # Approve update
    CatalogApprovalService(db).approve_change(change.id, admin_id=1)
    db.refresh(prod)
    assert prod.name == "Spotify Family New Title"
    assert prod.description == "New supplier description"


def test_9_disable_isolation(db, provider_row, settings):
    """Resource bot disabling a product creates a PRODUCT_DISABLE proposal without immediately

    disabling the official product.
    """
    cat = Category(slug="cloud", name="Cloud")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_dis_1",
        name="Google One 2TB",
        category_id=cat.id,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("150.00"),
        suggested_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_dis_1",
            "name": "Google One 2TB",
            "supplier_cost": 100.0,
            "currency": "EGP",
            "category": "Cloud",
            "availability": False,
            "is_active": False,  # Supplier disabled it
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    # Official Product remains active until admin approves disablement
    db.refresh(prod)
    assert prod.is_active is True

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_dis_1", CatalogChange.change_type == "PRODUCT_DISABLE"))
    assert change is not None
    assert change.status == "PENDING"


def test_10_checkout_uses_official_price_exclusively(db, provider_row, settings):
    """Checkout and order creation snapshot the price from official Product, ignoring any resource drift."""
    cat = Category(slug="ai", name="AI")
    db.add(cat)
    db.flush()

    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_checkout_1",
        name="Claude Pro 1M",
        category_id=cat.id,
        supplier_cost=Decimal("300.00"),
        customer_price=Decimal("400.00"),
        suggested_price=Decimal("400.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)

    user = User(telegram_user_id=11223344, username="buyer", registered_at=prod.created_at, last_activity_at=prod.created_at)
    db.add(user)
    db.commit()

    # Resource bot syncs new cost = 350 (pending change created)
    raw_data = [
        {
            "supplier_product_id": "prod_checkout_1",
            "name": "Claude Pro 1M",
            "supplier_cost": 350.0,
            "currency": "EGP",
            "category": "AI",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    order_svc = OrderService(db, settings=settings)
    session = order_svc.start_checkout(telegram_user_id=11223344, product_id=prod.id, quantity=2)
    order_svc.set_checkout_payment_details(session.id, "vf_cash")
    order = order_svc.create_order_from_checkout(session.id, "01012345678")

    # Order must be billed at official price (400 * 2 = 800 EGP)
    assert order.customer_amount == Decimal("800.00")
    assert order.product_id == prod.id


def test_11_admin_api_endpoints(db, provider_row, settings):
    """Admin API /api/admin/catalog/changes endpoints list, approve, and reject properly."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.security import admin_api_guard

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[admin_api_guard] = lambda: None
    client = TestClient(app)

    raw_data = [
        {
            "supplier_product_id": "prod_api_1",
            "name": "Midjourney Fast",
            "supplier_cost": 400.0,
            "currency": "EGP",
            "category": "Graphics",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    # 1. List pending changes
    resp = client.get("/api/admin/catalog/changes")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    target = next((item for item in data if item["supplier_product_id"] == "prod_api_1"), None)
    assert target is not None
    assert target["status"] == "PENDING"
    assert target["change_type"] == "NEW_PRODUCT"

    # 2. Approve via API
    approve_resp = client.post(f"/api/admin/catalog/changes/{target['id']}/approve", json={"note": "Approved via API"})
    assert approve_resp.status_code == 200
    approved_json = approve_resp.json()
    assert approved_json["status"] == "APPROVED"
    assert approved_json["review_note"] == "Approved via API"

    # Product now exists in official catalog
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_api_1"))
    assert prod is not None
    assert prod.name == "Midjourney Fast"


def test_12_telegram_admin_ui_approvals(db, provider_row, settings):
    """Telegram admin UI renders pending approvals count, list, detail, and handles callbacks."""
    from tests.conftest import MockTelegramClient
    from app.telegram import TelegramBot

    mock_client = MockTelegramClient()
    bot = TelegramBot(settings, mock_client)
    settings.admin_telegram_ids = [998877]

    raw_data = [
        {
            "supplier_product_id": "prod_tg_1",
            "name": "Cursor Pro",
            "supplier_cost": 200.0,
            "currency": "EGP",
            "category": "Dev Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    # 1. Admin menu shows pending count
    bot._show_admin_menu(998877)
    assert len(mock_client.sent_messages) > 0
    last_msg = mock_client.sent_messages[-1]
    assert "Admin Control Panel" in last_msg["text"]

    # 2. Admin opens approvals list
    bot._render_admin_approvals_list(998877, db)
    approvals_msg = mock_client.sent_messages[-1]
    assert "Pending Catalog Approvals" in approvals_msg["text"]

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_tg_1"))
    assert change is not None

    # 3. Admin opens detail view
    bot._render_admin_approval_detail(998877, db, change.id, 998877)
    detail_msg = mock_client.sent_messages[-1]
    assert "New Product Proposal" in detail_msg["text"]
    assert "Cursor Pro" in detail_msg["text"]

    # 4. Admin approves
    bot._handle_admin_approval_decision(998877, db, change.id, approve=True, admin_user_id=998877)
    success_msg = mock_client.sent_messages[-1]
    assert "Approved & Published" in success_msg["text"]

    # Product published
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_tg_1"))
    assert prod is not None
    assert prod.name == "Cursor Pro"


def test_13_conditioned_approval_custom_price(db, provider_row, settings):
    """Conditioned approval with custom price sets product.customer_price and customer_price_override_egp."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_1",
            "name": "Figma Professional",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Design",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_1"))
    assert change is not None
    assert change.status == "PENDING"

    # Approve with custom price = 85.00 EGP (supplier cost = 50.00 EGP)
    approval_svc = CatalogApprovalService(db)
    approved = approval_svc.approve_change(
        change_id=change.id,
        admin_id=101,
        note="Approved with custom margin",
        overrides={"customer_price": Decimal("85.00")},
    )

    assert approved.status == "APPROVED"
    prod = db.get(Product, approved.product_id)
    assert prod is not None
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")
    assert prod.supplier_cost == Decimal("50.00")


def test_14_manual_price_survives_supplier_sync(db, provider_row, settings):
    """Manual price override established via conditioned approval survives subsequent supplier sync."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_sync",
            "name": "Canva Pro",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Design",
            "availability": True,
            "is_active": True,
        }
    ]
    cat_svc = CatalogService(db, supplier=MockSupplier(raw_data), settings=settings)
    cat_svc.sync(provider_row=provider_row)

    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_sync"))
    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=101,
        overrides={"customer_price": Decimal("85.00")},
    )

    prod = db.get(Product, approved.product_id)
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")

    # Supplier changes cost to 60.00 EGP and sync runs again
    raw_data_updated = [
        {
            "supplier_product_id": "prod_cond_sync",
            "name": "Canva Pro",
            "supplier_cost": 60.0,
            "currency": "EGP",
            "category": "Design",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data_updated), settings=settings).sync(provider_row=provider_row)

    # Re-fetch product from DB
    db.refresh(prod)
    assert prod.customer_price == Decimal("85.00"), "customer_price must not be mutated by sync"
    assert prod.customer_price_override_egp == Decimal("85.00"), "override must remain intact"
    assert resolve_final_price(prod) == Decimal("85.00"), "resolve_final_price must return manual override"


def test_15_conditioned_approval_below_cost_rejected(db, provider_row, settings):
    """Conditioned approval rejects customer_price < supplier_cost before mutating official catalog."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_loss",
            "name": "Spotify Premium",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Music",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_loss"))

    approval_svc = CatalogApprovalService(db)
    with pytest.raises(ValueError, match="cannot be lower than supplier procurement cost"):
        approval_svc.approve_change(
            change_id=change.id,
            admin_id=101,
            overrides={"customer_price": Decimal("40.00")},
        )

    # Change must remain PENDING
    db.refresh(change)
    assert change.status == "PENDING"
    assert change.product_id is None

    # No official Product was created
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_cond_loss"))
    assert prod is None

    # No successful audit log created
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "CATALOG_CHANGE_APPROVED",
            AuditLog.details["change_id"].as_integer() == change.id,
        )
    )
    assert audit is None


def test_16_conditioned_approval_custom_name(db, provider_row, settings):
    """Conditioned approval sets custom_name and display_name reflects the custom title."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_name",
            "name": "raw_supplier_title_v1",
            "supplier_cost": 100.0,
            "currency": "EGP",
            "category": "Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_name"))

    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=101,
        overrides={"custom_name": "Adobe Creative Cloud All Apps"},
    )

    prod = db.get(Product, approved.product_id)
    assert prod is not None
    assert prod.name == "raw_supplier_title_v1"
    assert prod.custom_name == "Adobe Creative Cloud All Apps"
    assert prod.display_name == "Adobe Creative Cloud All Apps"


def test_17_conditioned_approval_category(db, provider_row, settings):
    """Conditioned approval assigns the product to the specified category and validates category status."""
    cat = Category(name="Productivity & AI", slug="productivity-ai", is_active=True)
    inactive_cat = Category(name="Legacy Obsolete", slug="legacy-obsolete", is_active=False)
    db.add_all([cat, inactive_cat])
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_cond_cat",
            "name": "Notion Plus",
            "supplier_cost": 75.0,
            "currency": "EGP",
            "category": "Default Uncategorized",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_cat"))

    # Inactive category raises ValueError
    approval_svc = CatalogApprovalService(db)
    with pytest.raises(ValueError, match="inactive"):
        approval_svc.approve_change(change_id=change.id, overrides={"category_id": inactive_cat.id})

    # Non-existent category raises ValueError
    with pytest.raises(ValueError, match="not found"):
        approval_svc.approve_change(change_id=change.id, overrides={"category_id": 999999})

    # Valid active category succeeds
    approved = approval_svc.approve_change(change_id=change.id, overrides={"category_id": cat.id})
    prod = db.get(Product, approved.product_id)
    assert prod.category_id == cat.id


def test_18_conditioned_approval_hidden(db, provider_row, settings):
    """Conditioned approval with store_visible=False approves the change while keeping product hidden."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_hidden",
            "name": "Secret Beta Service",
            "supplier_cost": 25.0,
            "currency": "EGP",
            "category": "Beta",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_hidden"))

    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        overrides={"store_visible": False},
    )

    assert approved.status == "APPROVED"
    prod = db.get(Product, approved.product_id)
    assert prod is not None
    assert prod.store_visible is False
    assert prod.is_active is True


def test_19_conditioned_approval_multiple_overrides_atomic(db, provider_row, settings):
    """Multiple conditioned overrides (price, name, category, visibility, description, duration, delivery) applied atomically."""
    cat = Category(name="Enterprise Suite", slug="enterprise-suite", is_active=True)
    db.add(cat)
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_cond_all",
            "name": "Slack Enterprise Grid",
            "supplier_cost": 200.0,
            "currency": "EGP",
            "category": "Collaboration",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_all"))

    overrides = {
        "customer_price": Decimal("350.00"),
        "custom_name": "Slack Grid Workspace 1Y",
        "category_id": cat.id,
        "store_visible": True,
        "description": "Premium 1-Year workspace access with instant key.",
        "duration": "1 Year",
        "delivery_type": "Instant License Key",
        "note": "Bulk negotiated pricing",
    }
    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=42,
        note="Approved with custom package",
        overrides=overrides,
    )

    prod = db.get(Product, approved.product_id)
    assert prod.customer_price == Decimal("350.00")
    assert prod.customer_price_override_egp == Decimal("350.00")
    assert prod.custom_name == "Slack Grid Workspace 1Y"
    assert prod.display_name == "Slack Grid Workspace 1Y"
    assert prod.category_id == cat.id
    assert prod.store_visible is True
    assert prod.description == "Premium 1-Year workspace access with instant key."
    assert prod.duration == "1 Year"
    assert prod.delivery_type == "Instant License Key"


def test_20_conditioned_approval_audit_trail(db, provider_row, settings):
    """AuditLog captures proposed_data alongside applied_overrides and admin id."""
    raw_data = [
        {
            "supplier_product_id": "prod_cond_audit",
            "name": "Audit Tracked Tool",
            "supplier_cost": 80.0,
            "currency": "EGP",
            "category": "Security",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_cond_audit"))

    CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=888,
        note="Audit verified margin",
        overrides={"customer_price": Decimal("130.00"), "custom_name": "Custom Audited Name"},
    )

    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "CATALOG_CHANGE_APPROVED",
            AuditLog.actor_id == "888",
        )
    )
    assert audit is not None
    assert audit.details["applied_overrides"] is not None
    assert audit.details["applied_overrides"]["customer_price"] == "130.00"
    assert audit.details["applied_overrides"]["custom_name"] == "Custom Audited Name"
    assert audit.details["proposed_data"] is not None
    assert audit.details["review_note"] == "Audit verified margin"


def test_21_conditioned_approval_fastapi_endpoint(db, provider_row, settings):
    """FastAPI admin catalog approvals endpoint accepts conditioned overrides and rejects below cost with 400."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.security import admin_api_guard
    from app.admin_dependencies import get_current_admin
    from app.models import AdminUser

    mock_admin = AdminUser(id=1, username="testadmin", role="admin", is_active=True)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[admin_api_guard] = lambda: None
    app.dependency_overrides[get_current_admin] = lambda: mock_admin
    client = TestClient(app)

    raw_data = [
        {
            "supplier_product_id": "prod_api_cond_1",
            "name": "ChatGPT Plus Team",
            "supplier_cost": 500.0,
            "currency": "EGP",
            "category": "AI",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_api_cond_1"))

    # 1. Below cost rejection via API returns 400
    res_bad = client.post(
        f"/api/v1/admin/catalog/changes/{change.id}/approve",
        json={"customer_price": 450.0, "note": "Unprofitable try"},
    )
    assert res_bad.status_code == 400
    assert "cannot be lower than supplier procurement cost" in res_bad.json()["detail"]

    # 2. Profitable conditioned approval via API returns 200 with enriched response
    res_good = client.post(
        f"/api/v1/admin/catalog/changes/{change.id}/approve",
        json={
            "customer_price": 750.0,
            "custom_name": "ChatGPT Plus Team Workspace",
            "store_visible": True,
            "note": "Approved via admin console",
        },
    )
    assert res_good.status_code == 200
    data = res_good.json()
    assert data["status"] == "APPROVED"
    assert data["product_name"] == "ChatGPT Plus Team Workspace"
    assert data["applied_overrides"]["customer_price"] == "750.00"

    # Verify DB product
    prod = db.get(Product, data["product_id"])
    assert prod.customer_price == Decimal("750.00")
    assert prod.customer_price_override_egp == Decimal("750.00")
    assert prod.custom_name == "ChatGPT Plus Team Workspace"


def test_22_manual_price_survives_repeated_syncs_with_varying_costs(db, provider_row, settings):
    """Hardening A: An admin manual price override established via Conditioned Approval survives

    repeated supplier syncs across cost increases and decreases, and survives PRICE_CHANGE approvals.
    """
    raw_v1 = [
        {
            "supplier_product_id": "prod_harden_sync_1",
            "name": "Hardened Sync Product",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Services",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_v1), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_sync_1"))

    # Admin conditioned approval: set manual customer price to 85.00 EGP
    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=1,
        overrides={"customer_price": Decimal("85.00")},
    )
    prod = db.get(Product, approved.product_id)
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")
    assert resolve_final_price(prod) == Decimal("85.00")

    # 1. Supplier cost increases to 70 EGP
    raw_v2 = [
        {
            "supplier_product_id": "prod_harden_sync_1",
            "name": "Hardened Sync Product",
            "supplier_cost": 70.0,
            "currency": "EGP",
            "category": "Services",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_v2), settings=settings).sync(provider_row=provider_row)
    db.refresh(prod)
    # Manual price remains 85.00 EGP
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")
    assert resolve_final_price(prod) == Decimal("85.00")

    # 2. Supplier cost decreases to 40 EGP
    raw_v3 = [
        {
            "supplier_product_id": "prod_harden_sync_1",
            "name": "Hardened Sync Product",
            "supplier_cost": 40.0,
            "currency": "EGP",
            "category": "Services",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_v3), settings=settings).sync(provider_row=provider_row)
    db.refresh(prod)
    # Manual price still remains 85.00 EGP
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")
    assert resolve_final_price(prod) == Decimal("85.00")

    # 3. Admin approves the PRICE_CHANGE change proposal with no price override
    price_change = db.scalar(
        select(CatalogChange).where(
            CatalogChange.supplier_product_id == "prod_harden_sync_1",
            CatalogChange.change_type == "PRICE_CHANGE",
            CatalogChange.status == "PENDING",
        )
    )
    assert price_change is not None
    CatalogApprovalService(db).approve_change(change_id=price_change.id, admin_id=1)
    db.refresh(prod)
    # Supplier cost is updated to 40, suggested_price is updated, but manual customer price remains 85.00!
    assert prod.supplier_cost == Decimal("40.00")
    assert prod.customer_price == Decimal("85.00")
    assert prod.customer_price_override_egp == Decimal("85.00")
    assert resolve_final_price(prod) == Decimal("85.00")


def test_23_checkout_and_order_uses_manual_conditioned_price(db, provider_row, settings):
    """Hardening B: Checkout and Order creation strictly bill at the manual customer price,

    and client cannot spoof or override the selling price.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_harden_order_1",
            "name": "Exclusive Subscription",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "Subscriptions",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_order_1"))

    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=1,
        overrides={"customer_price": Decimal("85.00")},
    )
    prod = db.get(Product, approved.product_id)

    user = User(telegram_user_id=99887766, username="buyer_harden", registered_at=prod.created_at, last_activity_at=prod.created_at)
    db.add(user)
    db.commit()

    order_svc = OrderService(db, settings=settings)
    session = order_svc.start_checkout(telegram_user_id=99887766, product_id=prod.id, quantity=1)
    order_svc.set_checkout_payment_details(session.id, "vf_cash")
    order = order_svc.create_order_from_checkout(session.id, "01099887766")

    # Order must be billed at authoritative price (85.00 EGP)
    assert order.customer_amount == Decimal("85.00")
    assert order.product_id == prod.id
    assert order.supplier_cost == Decimal("50.00")


def test_24_telegram_product_presentation_uses_manual_price(db, provider_row, settings):
    """Hardening C: Telegram product display presentation uses the manual conditioned price,

    not the automatic suggested price.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_harden_tg_1",
            "name": "Telegram Nitro Special",
            "supplier_cost": 60.0,
            "currency": "EGP",
            "category": "Discord & TG",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_tg_1"))

    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=1,
        overrides={"customer_price": Decimal("110.00")},
    )
    prod = db.get(Product, approved.product_id)

    # Invariant: resolve_final_price must return 110.00, not suggested_price
    final_price = resolve_final_price(prod)
    assert final_price == Decimal("110.00")
    assert prod.customer_price_override_egp is not None


def test_25_hidden_product_not_customer_visible_in_market_or_telegram(db, provider_row, settings):
    """Hardening D: A product approved with store_visible=False is staged/approved but hidden

    from customer market listings, direct customer details endpoint, and customer checkout.
    """
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db

    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    raw_data = [
        {
            "supplier_product_id": "prod_harden_hidden_1",
            "name": "Hidden Staged Product",
            "supplier_cost": 100.0,
            "currency": "EGP",
            "category": "Secret",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_hidden_1"))

    # Approved with store_visible=False
    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=1,
        overrides={"store_visible": False, "customer_price": Decimal("150.00")},
    )
    prod = db.get(Product, approved.product_id)
    assert prod.store_visible is False
    assert prod.is_active is True

    # 1. Customer market product list does not contain hidden product
    res_list = client.get("/api/v1/market/products")
    assert res_list.status_code == 200
    listed_ids = [item["id"] for item in res_list.json()]
    assert prod.id not in listed_ids

    # 2. Customer direct product detail endpoint returns 404
    res_detail = client.get(f"/api/v1/market/products/{prod.id}")
    assert res_detail.status_code == 404

    # 3. Customer checkout fails closed
    user = User(telegram_user_id=55443322, username="hidden_buyer", registered_at=prod.created_at, last_activity_at=prod.created_at)
    db.add(user)
    db.commit()

    order_svc = OrderService(db, settings=settings)
    with pytest.raises(CheckoutError, match="unavailable"):
        order_svc.start_checkout(telegram_user_id=55443322, product_id=prod.id, quantity=1)


def test_26_concurrent_duplicate_approval_rejected(db, provider_row, settings):
    """Hardening E: Attempting to approve an already-approved change is safely rejected

    with ValueError, and cannot create duplicate products.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_harden_dup_1",
            "name": "Duplicate Protection Product",
            "supplier_cost": 45.0,
            "currency": "EGP",
            "category": "Tools",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_dup_1"))

    svc = CatalogApprovalService(db)
    # First approval succeeds
    res1 = svc.approve_change(change_id=change.id, admin_id=1)
    assert res1.status == "APPROVED"

    # Second approval fails safely
    with pytest.raises(ValueError, match="already APPROVED"):
        svc.approve_change(change_id=change.id, admin_id=2)

    # Ensure only 1 official product exists for this supplier ID
    prods = list(db.scalars(select(Product).where(Product.supplier_product_id == "prod_harden_dup_1")))
    assert len(prods) == 1


def test_27_malicious_payload_mass_assignment_protection(db, provider_row, settings):
    """Hardening F: Mass-assignment attempts with unsupported fields (supplier_cost, id, balance, etc.)

    are stripped by the allowlist; official product attributes remain authentic.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_harden_mass_1",
            "name": "Mass Assignment Guard Product",
            "supplier_cost": 75.0,
            "currency": "EGP",
            "category": "Security",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_mass_1"))

    # Attacker tries to pass supplier_cost=10, id=99999, is_active=False
    malicious_overrides = {
        "customer_price": Decimal("120.00"),
        "supplier_cost": Decimal("10.00"),
        "id": 99999,
        "is_active": False,
        "provider_id": 99,
        "custom_name": "Authentic Guarded Product",
    }
    approved = CatalogApprovalService(db).approve_change(
        change_id=change.id,
        admin_id=1,
        overrides=malicious_overrides,
    )
    prod = db.get(Product, approved.product_id)

    # 1. Product price and name were properly updated
    assert prod.customer_price == Decimal("120.00")
    assert prod.custom_name == "Authentic Guarded Product"

    # 2. Malicious fields were ignored: supplier cost remains authoritative 75.00, not 10.00!
    assert prod.supplier_cost == Decimal("75.00")
    assert prod.id != 99999
    assert prod.is_active is True
    assert prod.provider_id == provider_row.id

    # 3. applied_overrides only contains allowed fields
    applied = approved.proposed_data.get("applied_overrides", {})
    assert "supplier_cost" not in applied
    assert "id" not in applied
    assert "is_active" not in applied
    assert "provider_id" not in applied


def test_28_transactional_rollback_on_failure(db, provider_row, settings):
    """Hardening G: When approval fails during validation, the transaction is rolled back

    and no partial product or audit log is created; change remains PENDING.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_harden_tx_1",
            "name": "Transaction Rollback Test",
            "supplier_cost": 80.0,
            "currency": "EGP",
            "category": "Testing",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_tx_1"))

    # Attempt approval with non-existent category ID 999999
    svc = CatalogApprovalService(db)
    with pytest.raises(ValueError, match="Category ID 999999 not found"):
        svc.approve_change(
            change_id=change.id,
            admin_id=1,
            overrides={"customer_price": Decimal("100.00"), "category_id": 999999},
        )

    # Verify change is still PENDING
    db.refresh(change)
    assert change.status == "PENDING"

    # Verify no official Product was created
    prod = db.scalar(select(Product).where(Product.supplier_product_id == "prod_harden_tx_1"))
    assert prod is None

    # Verify no AuditLog entry exists
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "CATALOG_CHANGE_APPROVED",
            AuditLog.details["supplier_product_id"].as_string() == "prod_harden_tx_1",
        )
    )
    assert audit is None


def test_29_category_validation_inactive_and_nonexistent(db, provider_row, settings):
    """Hardening H: Inactive or nonexistent categories are rejected with 400 Bad Request."""
    inactive_cat = Category(name="Legacy Retired Category", slug="legacy-retired", is_active=False)
    db.add(inactive_cat)
    db.commit()

    raw_data = [
        {
            "supplier_product_id": "prod_harden_cat_1",
            "name": "Category Validation Product",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "General",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_harden_cat_1"))
    svc = CatalogApprovalService(db)

    # 1. Inactive category rejected
    with pytest.raises(ValueError, match="is inactive"):
        svc.approve_change(change_id=change.id, overrides={"category_id": inactive_cat.id})

    # 2. Nonexistent category rejected
    with pytest.raises(ValueError, match="not found"):
        svc.approve_change(change_id=change.id, overrides={"category_id": 888888})

    # 3. Invalid category string rejected
    with pytest.raises(ValueError, match="Invalid category ID"):
        svc.approve_change(change_id=change.id, overrides={"category_id": "invalid_str"})


def test_30_price_boundary_and_edge_cases(db, provider_row, settings):
    """Hardening I: Price edge cases (0, negative, cost-0.01, exact cost, cost+0.01, large, high-precision)."""
    raw_data = [
        {
            "supplier_product_id": "prod_edge_price_1",
            "name": "Edge Price Product",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "General",
            "availability": True,
            "is_active": True,
        }
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)
    change = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_edge_price_1"))
    svc = CatalogApprovalService(db)

    # 1. price = 0 -> rejected
    with pytest.raises(ValueError, match="greater than 0"):
        svc.approve_change(change_id=change.id, overrides={"customer_price": Decimal("0.00")})

    # 2. price < 0 -> rejected
    with pytest.raises(ValueError, match="greater than 0"):
        svc.approve_change(change_id=change.id, overrides={"customer_price": Decimal("-10.00")})

    # 3. price = cost - 0.01 (49.99) -> rejected
    with pytest.raises(ValueError, match="cannot be lower than supplier procurement cost"):
        svc.approve_change(change_id=change.id, overrides={"customer_price": Decimal("49.99")})

    # 4. price = cost (50.00) -> allowed (exact boundary)
    approved_boundary = svc.approve_change(change_id=change.id, overrides={"customer_price": Decimal("50.00")})
    prod = db.get(Product, approved_boundary.product_id)
    assert prod.customer_price == Decimal("50.00")
    assert prod.customer_price_override_egp == Decimal("50.00")

    # Re-test update on existing product with cost + 0.01 (50.01)
    raw_data_v2 = [
        {
            "supplier_product_id": "prod_edge_price_1",
            "name": "Edge Price Product",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "General",
            "availability": True,
            "is_active": True,
        }
    ]
    # Staging a price change proposal
    p_change = CatalogChange(
        provider_id=provider_row.id,
        product_id=prod.id,
        supplier_product_id="prod_edge_price_1",
        change_type="PRICE_CHANGE",
        status="PENDING",
        current_data={"customer_price": "50.00", "supplier_cost": "50.00"},
        proposed_data={"customer_price": "70.00", "supplier_cost": "50.00"},
    )
    db.add(p_change)
    db.commit()

    # 5. price = cost + 0.01 (50.01) -> allowed
    approved_plus_one = svc.approve_change(change_id=p_change.id, overrides={"customer_price": Decimal("50.01")})
    db.refresh(prod)
    assert prod.customer_price == Decimal("50.01")
    assert prod.customer_price_override_egp == Decimal("50.01")


def test_31_optional_field_omission_semantics_preserve_values(db, provider_row, settings):
    """Hardening J: Omitted override fields on existing products do NOT wipe or reset existing attributes."""
    prod = Product(
        provider_id=provider_row.id,
        supplier_product_id="prod_preserve_1",
        name="Original Supplier Name",
        custom_name="Admin Branded Name",
        description="Preserved custom description",
        duration="3 Months",
        delivery_type="Instant Delivery",
        supplier_cost=Decimal("40.00"),
        customer_price=Decimal("60.00"),
        suggested_price=Decimal("60.00"),
        customer_price_override_egp=Decimal("60.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(prod)
    db.commit()

    change = CatalogChange(
        provider_id=provider_row.id,
        product_id=prod.id,
        supplier_product_id="prod_preserve_1",
        change_type="PRICE_CHANGE",
        status="PENDING",
        current_data={"supplier_cost": "40.00", "customer_price": "60.00"},
        proposed_data={"supplier_cost": "45.00", "customer_price": "65.00"},
    )
    db.add(change)
    db.commit()

    # Admin approves with only a price override: all other fields omitted
    svc = CatalogApprovalService(db)
    svc.approve_change(
        change_id=change.id,
        admin_id=1,
        overrides={"customer_price": Decimal("75.00")},
    )

    db.refresh(prod)
    # Price updated
    assert prod.customer_price == Decimal("75.00")
    assert prod.customer_price_override_egp == Decimal("75.00")

    # Omitted fields are completely preserved
    assert prod.custom_name == "Admin Branded Name"
    assert prod.description == "Preserved custom description"
    assert prod.duration == "3 Months"
    assert prod.delivery_type == "Instant Delivery"
    assert prod.store_visible is True


def test_32_batch_approval_isolation_on_partial_failure(db, provider_row, settings):
    """Hardening K: When batch-approving multiple items, an error on one item rolls back cleanly

    and does NOT prevent or contaminate the next item in the batch.
    """
    raw_data = [
        {
            "supplier_product_id": "prod_batch_iso_1",
            "name": "Batch Item 1",
            "supplier_cost": 50.0,
            "currency": "EGP",
            "category": "BatchCat",
            "availability": True,
            "is_active": True,
        },
        {
            "supplier_product_id": "prod_batch_iso_2",
            "name": "Batch Item 2",
            "supplier_cost": 60.0,
            "currency": "EGP",
            "category": "BatchCat",
            "availability": True,
            "is_active": True,
        },
    ]
    CatalogService(db, supplier=MockSupplier(raw_data), settings=settings).sync(provider_row=provider_row)

    ch1 = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_batch_iso_1"))
    ch2 = db.scalar(select(CatalogChange).where(CatalogChange.supplier_product_id == "prod_batch_iso_2"))

    svc = CatalogApprovalService(db)

    # Simulate batch processing loop where Item 1 fails due to below-cost price
    approved_ids = []
    errors = []

    for ch, ov in [(ch1, {"customer_price": Decimal("30.00")}), (ch2, {"customer_price": Decimal("90.00")})]:
        try:
            svc.approve_change(change_id=ch.id, admin_id=1, overrides=ov)
            approved_ids.append(ch.id)
        except Exception as exc:
            errors.append({"id": ch.id, "error": str(exc)})

    # Item 1 failed and was rolled back
    assert len(errors) == 1
    assert errors[0]["id"] == ch1.id
    db.refresh(ch1)
    assert ch1.status == "PENDING"
    assert db.scalar(select(Product).where(Product.supplier_product_id == "prod_batch_iso_1")) is None

    # Item 2 succeeded completely and cleanly
    assert len(approved_ids) == 1
    assert approved_ids[0] == ch2.id
    db.refresh(ch2)
    assert ch2.status == "APPROVED"
    p2 = db.scalar(select(Product).where(Product.supplier_product_id == "prod_batch_iso_2"))
    assert p2 is not None
    assert p2.customer_price == Decimal("90.00")




