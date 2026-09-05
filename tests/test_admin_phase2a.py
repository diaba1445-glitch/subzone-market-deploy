"""Comprehensive test suite for Phase 2A: Admin Products, Categories, and Pricing API."""
from __future__ import annotations

import math
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    Category,
    CatalogChange,
    PricingSettings,
    Product,
    Provider,
    ResourceProduct,
)
from app.services.admin_auth import hash_password


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="testadmin2a",
        email="admin2a@example.com",
        password_hash=hash_password("Secret2A!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def auth_client(client, test_admin):
    """TestClient with valid admin session cookie and CSRF tokens injected."""
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin2a", "password": "Secret2A!"},
    )
    assert resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _mutation_headers(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "missing-csrf")}


@pytest.fixture()
def provider(db) -> Provider:
    prov = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
    db.add(prov)
    db.flush()
    return prov


@pytest.fixture()
def category(db) -> Category:
    cat = Category(slug="test-cat", name="Test Category", is_active=True)
    db.add(cat)
    db.flush()
    return cat


def _make_product(db, provider, category, name="Widget", price="100.00", cost="50.00", n=None) -> Product:
    suffix = f"-{n}" if n is not None else ""
    import secrets as _secrets
    p = Product(
        provider_id=provider.id,
        supplier_product_id=f"SUP-{_secrets.token_hex(4)}",
        name=f"{name}{suffix}",
        supplier_cost=Decimal(cost),
        customer_price=Decimal(price),
        suggested_price=Decimal(price),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=(n or 1) * 10,
        is_active=True,
        product_metadata={},
        category_id=category.id if category else None,
    )
    db.add(p)
    db.flush()
    return p


# ===========================================================================
# 1. Authentication enforcement
# ===========================================================================

class TestAuthentication:
    def test_products_list_requires_auth(self, client):
        assert client.get("/api/v1/admin/products").status_code == 401

    def test_products_detail_requires_auth(self, client):
        assert client.get("/api/v1/admin/products/999").status_code == 401

    def test_products_create_requires_auth(self, client):
        assert client.post("/api/v1/admin/products", json={}).status_code == 401

    def test_products_patch_requires_auth(self, client):
        assert client.patch("/api/v1/admin/products/999", json={}).status_code == 401

    def test_products_delete_requires_auth(self, client):
        assert client.delete("/api/v1/admin/products/999").status_code == 401

    def test_categories_list_requires_auth(self, client):
        assert client.get("/api/v1/admin/categories").status_code == 401

    def test_pricing_settings_requires_auth(self, client):
        assert client.get("/api/v1/admin/pricing/settings").status_code == 401


# ===========================================================================
# 2. CSRF protection
# ===========================================================================

class TestCSRFProtection:
    def test_product_patch_without_csrf_rejected(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"is_active": False}, headers={})
        assert resp.status_code == 403

    def test_pricing_patch_without_csrf_rejected(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "25.00"}, headers={})
        assert resp.status_code == 403


# ===========================================================================
# 3. Product Listing
# ===========================================================================

class TestProductListing:
    def test_list_products_empty(self, auth_client):
        resp = auth_client.get("/api/v1/admin/products")
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0
        assert data["page"] == 1

    def test_list_products_pagination(self, auth_client, provider, category, db):
        for i in range(10):
            _make_product(db, provider, category, n=i)
        db.commit()

        resp = auth_client.get("/api/v1/admin/products?page=1&page_size=3")
        data = resp.json()
        assert len(data["items"]) == 3
        assert data["total"] == 10
        assert data["pages"] == 4

        resp2 = auth_client.get("/api/v1/admin/products?page=2&page_size=3")
        data2 = resp2.json()
        assert len(data2["items"]) == 3
        ids_p1 = {item["id"] for item in data["items"]}
        ids_p2 = {item["id"] for item in data2["items"]}
        assert ids_p1.isdisjoint(ids_p2)

    def test_list_products_search_by_name(self, auth_client, provider, category, db):
        _make_product(db, provider, category, name="AlphaWidget")
        _make_product(db, provider, category, name="BetaGadget")
        db.commit()

        resp = auth_client.get("/api/v1/admin/products?search=alpha")
        items = resp.json()["items"]
        assert len(items) == 1
        assert "Alpha" in items[0]["name"]

    def test_list_products_filter_by_is_active(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category, name="Inactive")
        p.is_active = False
        db.commit()

        resp = auth_client.get("/api/v1/admin/products?is_active=false")
        items = resp.json()["items"]
        assert all(not item["is_active"] for item in items)

    def test_list_products_sorting_asc(self, auth_client, provider, category, db):
        for i in [3, 1, 2]:
            p = _make_product(db, provider, category, n=i)
            p.display_order = i * 10
        db.commit()
        resp = auth_client.get("/api/v1/admin/products?sort_by=display_order&sort_dir=asc")
        orders = [item["display_order"] for item in resp.json()["items"]]
        assert orders == sorted(orders)

    def test_list_products_returns_supplier_cost(self, auth_client, provider, category, db):
        _make_product(db, provider, category)
        db.commit()
        resp = auth_client.get("/api/v1/admin/products")
        item = resp.json()["items"][0]
        assert "supplier_cost" in item
        assert Decimal(item["supplier_cost"]) > 0


# ===========================================================================
# 4. Product Detail
# ===========================================================================

class TestProductDetail:
    def test_get_product_detail_existing(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.get(f"/api/v1/admin/products/{p.id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == p.id

    def test_get_product_detail_not_found(self, auth_client):
        assert auth_client.get("/api/v1/admin/products/99999").status_code == 404


# ===========================================================================
# 5. Product Creation
# ===========================================================================

class TestProductCreate:
    def test_create_product_success(self, auth_client, provider, category, db):
        payload = {
            "name": "New Manual Product",
            "supplier_cost": "40.00",
            "customer_price": "100.00",
            "category_id": category.id,
            "provider_id": provider.id,
            "supplier_product_id": "MANUAL-001",
        }
        resp = auth_client.post("/api/v1/admin/products", json=payload, headers=_mutation_headers(auth_client))
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "New Manual Product"
        assert data["is_active"] is True

    def test_create_product_missing_required_field(self, auth_client):
        resp = auth_client.post("/api/v1/admin/products", json={"name": "Missing cost"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 422

    def test_create_product_invalid_category(self, auth_client, provider):
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Bad Category", "supplier_cost": "50.00", "customer_price": "100.00", "category_id": 99999},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 404

    def test_create_product_invalid_provider(self, auth_client):
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Bad Provider", "supplier_cost": "50.00", "customer_price": "100.00", "provider_id": 99999},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 404

    def test_create_product_duplicate_supplier_product_rejected(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Dup", "supplier_cost": "40.00", "customer_price": "100.00",
                  "provider_id": provider.id, "supplier_product_id": p.supplier_product_id},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "DUPLICATE_PRODUCT"

    def test_create_product_catalog_decoupling_guard_pending_change(self, auth_client, provider, category, db):
        change = CatalogChange(
            provider_id=provider.id,
            supplier_product_id="PENDING-SP-001",
            change_type="NEW_PRODUCT",
            status="PENDING",
            current_data={},
            proposed_data={"name": "Pending", "supplier_cost": "40.00"},
        )
        db.add(change)
        db.commit()
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Bypass", "supplier_cost": "40.00", "customer_price": "100.00",
                  "provider_id": provider.id, "supplier_product_id": "PENDING-SP-001"},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CATALOG_CHANGE_PENDING"

    def test_create_product_catalog_decoupling_guard_resource_product(self, auth_client, provider, category, db):
        rp = ResourceProduct(
            provider_id=provider.id,
            supplier_product_id="RESOURCE-SP-001",
            name="Unapproved",
            supplier_cost=Decimal("40.00"),
            raw_cost=Decimal("40.00"),
            availability=True,
            raw_metadata={},
        )
        db.add(rp)
        db.commit()
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Bypass Resource", "supplier_cost": "40.00", "customer_price": "100.00",
                  "provider_id": provider.id, "supplier_product_id": "RESOURCE-SP-001"},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "SUPPLIER_RESOURCE_EXISTS"

    def test_create_product_records_audit_log(self, auth_client, provider, category, db):
        auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Audited", "supplier_cost": "40.00", "customer_price": "100.00"},
            headers=_mutation_headers(auth_client),
        )
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRODUCT_CREATED"))
        assert audit is not None
        assert audit.resource_type == "product"


# ===========================================================================
# 6. Product Update
# ===========================================================================

class TestProductUpdate:
    def test_update_custom_name(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"custom_name": "Override"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["custom_name"] == "Override"

    def test_reset_custom_name(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        p.custom_name = "OldName"
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"reset_custom_name": True}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["custom_name"] is None

    def test_update_visibility(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"store_visible": False}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["store_visible"] is False

    def test_update_category(self, auth_client, provider, category, db):
        cat2 = Category(slug="new-cat-x", name="New Cat X", is_active=True)
        db.add(cat2)
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"category_id": cat2.id}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["category_id"] == cat2.id

    def test_update_invalid_category_rejected(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        assert auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"category_id": 99999}, headers=_mutation_headers(auth_client)).status_code == 404

    def test_update_not_found(self, auth_client):
        assert auth_client.patch("/api/v1/admin/products/99999", json={"is_active": False}, headers=_mutation_headers(auth_client)).status_code == 404

    def test_update_generates_audit_log(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"is_active": False}, headers=_mutation_headers(auth_client))
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRODUCT_UPDATED"))
        assert audit is not None

    def test_price_separation_schema_has_no_price_field(self):
        from app.schemas import AdminProductUpdateRequest
        fields = AdminProductUpdateRequest.model_fields
        assert "customer_price_override_egp" not in fields
        assert "customer_price" not in fields
        assert "override_price_egp" not in fields


# ===========================================================================
# 7. Product Archival
# ===========================================================================

class TestProductArchival:
    def test_archive_product_soft_delete(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.delete(f"/api/v1/admin/products/{p.id}", headers=_mutation_headers(auth_client))
        assert resp.status_code == 204
        db.refresh(p)
        assert p.is_active is False
        assert p.store_visible is False

    def test_archive_preserves_db_record(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        pid = p.id
        auth_client.delete(f"/api/v1/admin/products/{p.id}", headers=_mutation_headers(auth_client))
        assert db.get(Product, pid) is not None

    def test_archive_generates_audit_log(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        auth_client.delete(f"/api/v1/admin/products/{p.id}", headers=_mutation_headers(auth_client))
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRODUCT_ARCHIVED"))
        assert audit is not None
        assert audit.resource_id == str(p.id)

    def test_archive_not_found(self, auth_client):
        assert auth_client.delete("/api/v1/admin/products/99999", headers=_mutation_headers(auth_client)).status_code == 404


# ===========================================================================
# 8. Product Reordering
# ===========================================================================

class TestProductReordering:
    def test_batch_reorder_products(self, auth_client, provider, category, db):
        prods = [_make_product(db, provider, category, n=i) for i in range(1, 4)]
        db.commit()
        ids = [p.id for p in prods]
        resp = auth_client.patch(
            "/api/v1/admin/products/reorder",
            json={"items": [{"id": ids[0], "display_order": 30}, {"id": ids[1], "display_order": 10}, {"id": ids[2], "display_order": 20}]},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 200
        assert resp.json()["reordered"] == 3

    def test_batch_reorder_with_invalid_id_rejected(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(
            "/api/v1/admin/products/reorder",
            json={"items": [{"id": p.id, "display_order": 10}, {"id": 99999, "display_order": 20}]},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 404

    def test_batch_reorder_duplicate_ids_rejected(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.patch(
            "/api/v1/admin/products/reorder",
            json={"items": [{"id": p.id, "display_order": 10}, {"id": p.id, "display_order": 20}]},
            headers=_mutation_headers(auth_client),
        )
        assert resp.status_code == 422

    def test_batch_reorder_generates_audit_log(self, auth_client, provider, category, db):
        prods = [_make_product(db, provider, category, n=i) for i in range(1, 3)]
        db.commit()
        auth_client.patch(
            "/api/v1/admin/products/reorder",
            json={"items": [{"id": prods[0].id, "display_order": 20}, {"id": prods[1].id, "display_order": 10}]},
            headers=_mutation_headers(auth_client),
        )
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRODUCT_REORDERED", AdminAuditLog.resource_id == "batch"))
        assert audit is not None


# ===========================================================================
# 9. Categories
# ===========================================================================

class TestCategories:
    def test_list_categories_empty(self, auth_client):
        assert auth_client.get("/api/v1/admin/categories").json() == []

    def test_list_categories_with_product_counts(self, auth_client, provider, db):
        cats = []
        for i in range(3):
            cat = Category(slug=f"cnt-cat-{i}", name=f"Count Cat {i}", is_active=True)
            db.add(cat)
            db.flush()
            cats.append(cat)
        for j in range(2):
            _make_product(db, provider, cats[2], name=f"PC{j}", n=j)
        db.commit()

        items = auth_client.get("/api/v1/admin/categories").json()
        counts = {item["slug"]: item["products_count"] for item in items}
        assert counts["cnt-cat-0"] == 0
        assert counts["cnt-cat-2"] == 2

    def test_get_category_detail(self, auth_client, category):
        resp = auth_client.get(f"/api/v1/admin/categories/{category.id}")
        assert resp.status_code == 200
        assert resp.json()["slug"] == "test-cat"

    def test_get_category_not_found(self, auth_client):
        assert auth_client.get("/api/v1/admin/categories/99999").status_code == 404

    def test_create_category_auto_slug(self, auth_client):
        resp = auth_client.post("/api/v1/admin/categories", json={"name": "Digital Tools"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 201
        assert resp.json()["slug"] == "digital-tools"

    def test_create_category_custom_slug(self, auth_client):
        resp = auth_client.post("/api/v1/admin/categories", json={"name": "AI Products", "slug": "ai-prods"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 201
        assert resp.json()["slug"] == "ai-prods"

    def test_create_category_duplicate_slug_rejected(self, auth_client, category):
        resp = auth_client.post("/api/v1/admin/categories", json={"name": "Dup", "slug": "test-cat"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "DUPLICATE_SLUG"

    def test_create_category_audit_log(self, auth_client, db):
        auth_client.post("/api/v1/admin/categories", json={"name": "AuditCat"}, headers=_mutation_headers(auth_client))
        assert db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "CATEGORY_CREATED")) is not None

    def test_update_category_name(self, auth_client, category):
        resp = auth_client.patch(f"/api/v1/admin/categories/{category.id}", json={"name": "Renamed"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["name"] == "Renamed"

    def test_update_category_deactivate(self, auth_client, category):
        resp = auth_client.patch(f"/api/v1/admin/categories/{category.id}", json={"is_active": False}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["is_active"] is False

    def test_update_category_audit_log(self, auth_client, category, db):
        auth_client.patch(f"/api/v1/admin/categories/{category.id}", json={"name": "Changed"}, headers=_mutation_headers(auth_client))
        assert db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "CATEGORY_UPDATED")) is not None

    def test_delete_category_with_products_rejected(self, auth_client, provider, category, db):
        _make_product(db, provider, category)
        db.commit()
        resp = auth_client.delete(f"/api/v1/admin/categories/{category.id}", headers=_mutation_headers(auth_client))
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CATEGORY_HAS_PRODUCTS"

    def test_delete_empty_category_success(self, auth_client, db):
        cat = Category(slug="empty-x", name="Empty X", is_active=True)
        db.add(cat)
        db.commit()
        assert auth_client.delete(f"/api/v1/admin/categories/{cat.id}", headers=_mutation_headers(auth_client)).status_code == 204
        assert db.get(Category, cat.id) is None

    def test_delete_category_audit_log(self, auth_client, db):
        cat = Category(slug="to-del", name="ToDel", is_active=True)
        db.add(cat)
        db.commit()
        auth_client.delete(f"/api/v1/admin/categories/{cat.id}", headers=_mutation_headers(auth_client))
        assert db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "CATEGORY_DELETED")) is not None

    def test_filter_categories_by_active(self, auth_client, db):
        db.add(Category(slug="act-a", name="Active A", is_active=True))
        db.add(Category(slug="inact-a", name="Inactive A", is_active=False))
        db.commit()
        items = auth_client.get("/api/v1/admin/categories?is_active=false").json()
        assert all(not item["is_active"] for item in items)


# ===========================================================================
# 10. Pricing Settings
# ===========================================================================

class TestPricingSettings:
    def test_get_pricing_settings(self, auth_client):
        resp = auth_client.get("/api/v1/admin/pricing/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert "default_markup_percent" in data
        assert data["source"] in ("database", "env_defaults")

    def test_update_pricing_settings(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "25.00", "min_profit_egp": "5.00"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        data = resp.json()
        assert Decimal(data["default_markup_percent"]) == Decimal("25.00")
        assert Decimal(data["min_profit_egp"]) == Decimal("5.00")
        assert data["source"] == "database"

    def test_update_pricing_invalid_bounds(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "-1.00"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 422

    def test_update_pricing_fee_above_max_rejected(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={"gateway_fee_percent": "150.00"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 422

    def test_update_pricing_no_fields_rejected(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 422

    def test_reset_pricing_settings(self, auth_client, db):
        auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "30.00"}, headers=_mutation_headers(auth_client))
        assert db.get(PricingSettings, 1) is not None
        resp = auth_client.post("/api/v1/admin/pricing/settings/reset", headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["source"] == "env_defaults"
        assert db.get(PricingSettings, 1) is None

    def test_update_pricing_audit_log(self, auth_client, db):
        auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "22.00"}, headers=_mutation_headers(auth_client))
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRICING_SETTINGS_UPDATED"))
        assert audit is not None
        assert audit.details["after"]["markup_percent"] is not None

    def test_reset_pricing_audit_log(self, auth_client, db):
        auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "20.00"}, headers=_mutation_headers(auth_client))
        auth_client.post("/api/v1/admin/pricing/settings/reset", headers=_mutation_headers(auth_client))
        assert db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRICING_SETTINGS_RESET")) is not None

    def test_decimal_precision_preserved(self, auth_client):
        resp = auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "19.99"}, headers=_mutation_headers(auth_client))
        assert Decimal(resp.json()["default_markup_percent"]) == Decimal("19.99")


# ===========================================================================
# 11. Product Price Override via Pricing API
# ===========================================================================

class TestProductPriceOverride:
    def test_get_product_pricing_breakdown(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category)
        db.commit()
        resp = auth_client.get(f"/api/v1/admin/pricing/products/{p.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert "supplier_cost_egp" in data
        assert "override_active" in data

    def test_get_product_pricing_not_found(self, auth_client):
        assert auth_client.get("/api/v1/admin/pricing/products/99999").status_code == 404

    def test_set_price_override_valid(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category, price="100.00", cost="50.00")
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/pricing/products/{p.id}", json={"override_price_egp": "120.00"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        data = resp.json()
        assert data["override_active"] is True
        assert Decimal(data["final_customer_price_egp"]) == Decimal("120.00")

    def test_clear_price_override(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category, price="100.00", cost="50.00")
        p.customer_price_override_egp = Decimal("120.00")
        p.customer_price = Decimal("120.00")
        p.suggested_price = Decimal("100.00")
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/pricing/products/{p.id}", json={"override_price_egp": None}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 200
        assert resp.json()["override_active"] is False

    def test_minimum_profit_violation_rejected(self, auth_client, provider, category, db):
        auth_client.patch("/api/v1/admin/pricing/settings", json={"markup_percent": "0.00", "min_profit_egp": "100.00", "gateway_fee_percent": "0.00", "risk_reserve_egp": "0.00"}, headers=_mutation_headers(auth_client))
        p = _make_product(db, provider, category, price="100.00", cost="90.00")
        db.commit()
        resp = auth_client.patch(f"/api/v1/admin/pricing/products/{p.id}", json={"override_price_egp": "95.00"}, headers=_mutation_headers(auth_client))
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "MINIMUM_PROFIT_VIOLATION"

    def test_price_change_audit_log(self, auth_client, provider, category, db):
        p = _make_product(db, provider, category, price="100.00", cost="50.00")
        db.commit()
        auth_client.patch(f"/api/v1/admin/pricing/products/{p.id}", json={"override_price_egp": "110.00"}, headers=_mutation_headers(auth_client))
        audit = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "PRODUCT_PRICE_CHANGED"))
        assert audit is not None
        assert audit.resource_id == str(p.id)
        assert "old_price" in audit.details
        assert "new_price" in audit.details
