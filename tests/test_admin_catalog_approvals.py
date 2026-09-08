from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import get_db
from app.main import app, public_rate_limiter, admin_api_rate_limiter, login_rate_limiter
from app.models import AdminUser, CatalogChange, Category, Product, Provider, ResourceProduct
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
        username="approvaladmin",
        email="approvals@example.com",
        password_hash=hash_password("SecretApprove123!"),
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
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "approvaladmin", "password": "SecretApprove123!"},
    )
    assert resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _h(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


@pytest.fixture()
def provider(db) -> Provider:
    prov = db.scalar(select(Provider).where(Provider.slug == "insightx"))
    if prov is None:
        prov = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
        db.add(prov)
        db.commit()
    return prov


class TestAdminCatalogApprovalsAPI:
    def test_unauthorized_access_rejected(self, client):
        assert client.get("/api/v1/admin/catalog/changes/count").status_code == 401
        assert client.get("/api/v1/admin/catalog/changes").status_code == 401
        assert client.post("/api/v1/admin/catalog/changes/1/approve").status_code == 401
        assert client.get("/api/v1/admin/providers").status_code == 401

    def test_pending_count_and_list(self, auth_client, db, provider):
        # Create a pending change
        ch = CatalogChange(
            provider_id=provider.id,
            supplier_product_id="supp_999",
            change_type="NEW_PRODUCT",
            status="PENDING",
            current_data={},
            proposed_data={
                "name": "Test New Offering",
                "supplier_cost": "100.00",
                "customer_price": "140.00",
                "currency": "EGP",
                "category_name": "Digital Products",
            },
        )
        db.add(ch)
        db.commit()

        # Count endpoint
        r_count = auth_client.get("/api/v1/admin/catalog/changes/count")
        assert r_count.status_code == 200
        assert r_count.json()["pending_count"] >= 1

        # List endpoint
        r_list = auth_client.get("/api/v1/admin/catalog/changes")
        assert r_list.status_code == 200
        items = r_list.json()
        assert any(item["supplier_product_id"] == "supp_999" for item in items)
        target_item = next(item for item in items if item["supplier_product_id"] == "supp_999")
        assert target_item["provider_name"] == "InsightX Store"
        assert target_item["product_name"] == "Test New Offering"

    def test_approve_catalog_change(self, auth_client, db, provider):
        # Seed resource product and pending change
        rp = ResourceProduct(
            provider_id=provider.id,
            supplier_product_id="supp_approve_1",
            name="Approve Test Product",
            supplier_cost=Decimal("120.00"),
            currency="EGP",
            raw_cost=Decimal("120.00"),
            availability=True,
            is_active=True,
        )
        db.add(rp)
        ch = CatalogChange(
            provider_id=provider.id,
            supplier_product_id="supp_approve_1",
            change_type="NEW_PRODUCT",
            status="PENDING",
            current_data={},
            proposed_data={
                "name": "Approve Test Product",
                "supplier_cost": "120.00",
                "customer_price": "160.00",
                "currency": "EGP",
                "category_name": "Digital Products",
            },
        )
        db.add(ch)
        db.commit()

        r = auth_client.post(
            f"/api/v1/admin/catalog/changes/{ch.id}/approve",
            json={"note": "Approved via Web Admin Dashboard"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "APPROVED"
        assert data["review_note"] == "Approved via Web Admin Dashboard"

        # Verify product created in official Product table
        prod = db.scalar(select(Product).where(Product.supplier_product_id == "supp_approve_1"))
        assert prod is not None
        assert prod.customer_price == Decimal("160.00")
        assert prod.store_visible is True

    def test_reject_catalog_change(self, auth_client, db, provider):
        ch = CatalogChange(
            provider_id=provider.id,
            supplier_product_id="supp_reject_1",
            change_type="NEW_PRODUCT",
            status="PENDING",
            current_data={},
            proposed_data={
                "name": "Reject Test Product",
                "supplier_cost": "50.00",
                "customer_price": "75.00",
            },
        )
        db.add(ch)
        db.commit()

        r = auth_client.post(
            f"/api/v1/admin/catalog/changes/{ch.id}/reject",
            json={"note": "Unprofitable or discontinued"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "REJECTED"

        # Verify NOT added to Product table
        prod = db.scalar(select(Product).where(Product.supplier_product_id == "supp_reject_1"))
        assert prod is None

    def test_providers_endpoint(self, auth_client, db, provider):
        r = auth_client.get("/api/v1/admin/providers")
        assert r.status_code == 200
        items = r.json()
        assert len(items) >= 1
        prov_item = next(p for p in items if p["slug"] == "insightx")
        assert prov_item["name"] == "InsightX Store"
        assert "product_count" in prov_item
        assert "pending_changes_count" in prov_item

    def test_single_product_reorder_endpoint(self, auth_client, db, provider):
        # Create 3 visible products
        p1 = Product(
            provider_id=provider.id,
            supplier_product_id="p1",
            name="Product 1",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("20.00"),
            display_order=10,
            is_active=True,
            store_visible=True,
        )
        p2 = Product(
            provider_id=provider.id,
            supplier_product_id="p2",
            name="Product 2",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("20.00"),
            display_order=20,
            is_active=True,
            store_visible=True,
        )
        p3 = Product(
            provider_id=provider.id,
            supplier_product_id="p3",
            name="Product 3",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("20.00"),
            display_order=30,
            is_active=True,
            store_visible=True,
        )
        db.add_all([p1, p2, p3])
        db.commit()

        # Move Product 3 to position 1
        r = auth_client.patch(
            f"/api/v1/admin/products/{p3.id}/reorder",
            json={"new_position": 1},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["new_position"] == 1
        db.refresh(p1)
        db.refresh(p2)
        db.refresh(p3)
        assert p3.display_order < p1.display_order < p2.display_order

    def test_hidden_products_placed_at_bottom_when_sorting_by_display_order(self, auth_client, db, provider):
        """Verify that hidden products appear at the bottom regardless of raw display_order."""
        # p_vis1: display_order 10, visible
        # p_hidden: display_order 20, hidden
        # p_vis2: display_order 30, visible
        p_vis1 = Product(
            provider_id=provider.id,
            supplier_product_id="vis-1",
            name="Visible 1",
            currency="EGP",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("15.00"),
            display_order=10,
            is_active=True,
            store_visible=True,
            availability=True,
        )
        p_hidden = Product(
            provider_id=provider.id,
            supplier_product_id="hid-1",
            name="Hidden Middle",
            currency="EGP",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("15.00"),
            display_order=20,
            is_active=True,
            store_visible=False,
            availability=True,
        )
        p_vis2 = Product(
            provider_id=provider.id,
            supplier_product_id="vis-2",
            name="Visible 2",
            currency="EGP",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("15.00"),
            display_order=30,
            is_active=True,
            store_visible=True,
            availability=True,
        )
        db.add_all([p_vis1, p_hidden, p_vis2])
        db.commit()

        r = auth_client.get("/api/v1/admin/products?sort_by=display_order&sort_dir=asc")
        assert r.status_code == 200
        items = r.json()["items"]
        ids = [it["id"] for it in items if it["id"] in {p_vis1.id, p_hidden.id, p_vis2.id}]
        # Visible products must come first, hidden product at bottom
        assert ids == [p_vis1.id, p_vis2.id, p_hidden.id]

    def test_products_balance_capacity_and_purchasable_fields(self, auth_client, db, provider):
        """Verify that balance capacity, purchasable counts, and provider balances are returned."""
        p = Product(
            provider_id=provider.id,
            supplier_product_id="cap-test-1",
            name="Cap Test",
            currency="EGP",
            supplier_cost=Decimal("5.00"),
            customer_price=Decimal("10.00"),
            display_order=100,
            is_active=True,
            store_visible=True,
            availability=True,
        )
        db.add(p)
        db.commit()

        r = auth_client.get("/api/v1/admin/products")
        assert r.status_code == 200
        data = r.json()
        assert "balance_purchasable_count" in data
        assert "provider_balances" in data
        item = next(it for it in data["items"] if it["id"] == p.id)
        assert "balance_capacity" in item
        assert "purchasable_quantity" in item
        assert "is_purchasable" in item
