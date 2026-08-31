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
from app.services.orders import OrderService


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

