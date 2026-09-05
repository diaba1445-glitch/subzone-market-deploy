"""Phase 2A — Business Rule Verification Pass.

Tests every business invariant requested in the Phase 2A sign-off review:
  1. Product creation pricing flow (customer_price semantics)
  2. Profitability bypass risk (create with loss-making price)
  3. Catalog decoupling (ResourceProduct / CatalogChange guards)
  4. Category delete integrity (active products, archived products)
  5. Single authoritative price mutation path
  6. Audit event completeness — no missing, no duplicate events per table
"""
from __future__ import annotations

import secrets
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    AuditLog,
    Category,
    CatalogChange,
    Product,
    Provider,
    ResourceProduct,
)
from app.pricing import money
from app.services.admin_auth import hash_password
from app.services.catalog import resolve_final_price


# ---------------------------------------------------------------------------
# Helpers / Fixtures
# ---------------------------------------------------------------------------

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
def client(db) -> TestClient:
    def _override():
        yield db
    app.dependency_overrides[get_db] = _override
    c = TestClient(app, base_url="http://localhost:8000")
    yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def admin(db) -> AdminUser:
    u = AdminUser(
        username="biz_admin",
        email="biz@example.com",
        password_hash=hash_password("BizRule1!"),
        role="superadmin",
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture()
def auth_client(client, admin):
    client.get("/api/v1/admin/auth/csrf")
    client.post(
        "/api/v1/admin/auth/login",
        json={"username": "biz_admin", "password": "BizRule1!"},
    )
    csrf = client.cookies.get("subzone_csrf_token", "")
    client._csrf = csrf
    return client


def _h(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


@pytest.fixture()
def provider(db) -> Provider:
    p = Provider(id=10, slug="biz-prov", name="Biz Provider", is_active=True)
    db.add(p)
    db.flush()
    return p


@pytest.fixture()
def category(db) -> Category:
    c = Category(slug="biz-cat", name="Biz Cat", is_active=True)
    db.add(c)
    db.flush()
    return c


def _tok() -> str:
    return secrets.token_hex(6)


def _make_product(db, provider, category=None, cost="50.00", price="200.00") -> Product:
    p = Product(
        provider_id=provider.id,
        supplier_product_id=f"BIZ-{_tok()}",
        name=f"Biz Product {_tok()}",
        supplier_cost=money(cost),
        customer_price=money(price),
        suggested_price=money(price),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=10,
        is_active=True,
        product_metadata={},
        category_id=category.id if category else None,
    )
    db.add(p)
    db.flush()
    return p


def _reset_pricing(auth_client):
    auth_client.post("/api/v1/admin/pricing/settings/reset", headers=_h(auth_client))


def _count_admin_audit(db, action: str) -> int:
    return db.scalar(
        select(func.count(AdminAuditLog.id)).where(AdminAuditLog.action == action)
    ) or 0


# ===========================================================================
# 1. Product Creation Pricing Flow Semantics
# ===========================================================================

class TestProductCreationPricingFlow:
    """Verify exactly HOW customer_price is stored and resolved at creation."""

    def test_customer_price_stored_as_both_customer_price_and_suggested_price(
        self, auth_client, provider, category, db
    ):
        """Creating a product stores the supplied value in BOTH customer_price and suggested_price.
        No override is set (customer_price_override_egp is NULL).
        """
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Price Flow Test",
                "supplier_cost": "50.00",
                "customer_price": "200.00",
                "provider_id": provider.id,
                "supplier_product_id": f"PF-{_tok()}",
                "category_id": category.id,
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201
        product = db.get(Product, resp.json()["id"])
        assert product.customer_price == money("200.00")
        assert product.suggested_price == money("200.00")
        assert product.customer_price_override_egp is None

    def test_resolve_final_price_uses_suggested_price_after_creation(
        self, auth_client, provider, db
    ):
        """resolve_final_price() must return suggested_price
        (override → suggested → customer fallback chain).
        """
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Resolve Test",
                "supplier_cost": "50.00",
                "customer_price": "180.00",
                "provider_id": provider.id,
                "supplier_product_id": f"RT-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201
        product = db.get(Product, resp.json()["id"])
        assert resolve_final_price(product) == money("180.00")

    def test_pricing_breakdown_after_creation_shows_no_override(
        self, auth_client, provider, db
    ):
        """Pricing breakdown must show override_active=False immediately after creation."""
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Breakdown After Create",
                "supplier_cost": "50.00",
                "customer_price": "200.00",
                "provider_id": provider.id,
                "supplier_product_id": f"BAC-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201
        pid = resp.json()["id"]
        bd = auth_client.get(f"/api/v1/admin/pricing/products/{pid}").json()
        assert bd["override_active"] is False
        assert Decimal(bd["final_customer_price_egp"]) == money("200.00")


# ===========================================================================
# 2. Profitability Bypass Risk
# ===========================================================================

class TestProfitabilityBypassRisk:
    """Verify whether creating a product with an unprofitable price causes a business-rule bypass."""

    def test_create_with_unprofitable_price_is_permitted_by_design(
        self, auth_client, provider, db
    ):
        """DESIGN DECISION: Product creation does NOT enforce profitability.
        The intended flow is: CREATE (establish product) → PRICE (Pricing API validates & sets price).
        This test confirms creation succeeds and documents that the admin must use the Pricing API.
        """
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Loss Making Product",
                "supplier_cost": "100.00",
                "customer_price": "50.00",
                "provider_id": provider.id,
                "supplier_product_id": f"LOSS-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201
        product = db.get(Product, resp.json()["id"])
        assert product.customer_price == money("50.00")
        assert product.supplier_cost == money("100.00")

    def test_pricing_breakdown_correctly_flags_unprofitable_product(
        self, auth_client, provider, db
    ):
        """The pricing breakdown endpoint must flag is_profitable=False
        for a product where supplier_cost exceeds customer_price.
        This is the visibility mechanism the admin uses to detect the issue.
        """
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Unprofitable Check",
                "supplier_cost": "100.00",
                "customer_price": "50.00",
                "provider_id": provider.id,
                "supplier_product_id": f"UPC-{_tok()}",
            },
            headers=_h(auth_client),
        )
        pid = resp.json()["id"]
        bd = auth_client.get(f"/api/v1/admin/pricing/products/{pid}").json()
        assert bd["is_profitable"] is False
        assert Decimal(bd["expected_profit_egp"]) < 0

    def test_set_price_override_to_unprofitable_price_rejected(
        self, auth_client, provider, db
    ):
        """The Pricing API enforces profitability. Setting an override below
        the min_profit threshold must return 422 MINIMUM_PROFIT_VIOLATION.
        This is the canonical business-rule enforcement point.
        """
        _reset_pricing(auth_client)
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={
                "markup_percent": "0.00",
                "min_profit_egp": "20.00",
                "gateway_fee_percent": "2.00",
                "risk_reserve_egp": "0.00",
            },
            headers=_h(auth_client),
        )
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Override Base",
                "supplier_cost": "100.00",
                "customer_price": "200.00",
                "provider_id": provider.id,
                "supplier_product_id": f"OB-{_tok()}",
            },
            headers=_h(auth_client),
        )
        pid = resp.json()["id"]

        # With fee=2%, min_profit=20:
        # profit at 110 = 110 - 100 - (110*0.02) - 0 = 110 - 100 - 2.2 = 7.8 < 20 → must reject
        bad = auth_client.patch(
            f"/api/v1/admin/pricing/products/{pid}",
            json={"override_price_egp": "110.00"},
            headers=_h(auth_client),
        )
        assert bad.status_code == 422
        assert bad.json()["detail"]["error"] == "MINIMUM_PROFIT_VIOLATION"

    def test_set_price_override_above_floor_accepted(
        self, auth_client, provider, db
    ):
        """A profitable price override must succeed."""
        _reset_pricing(auth_client)
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={
                "markup_percent": "0.00",
                "min_profit_egp": "20.00",
                "gateway_fee_percent": "2.00",
                "risk_reserve_egp": "0.00",
            },
            headers=_h(auth_client),
        )
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Above Floor",
                "supplier_cost": "100.00",
                "customer_price": "200.00",
                "provider_id": provider.id,
                "supplier_product_id": f"AF-{_tok()}",
            },
            headers=_h(auth_client),
        )
        pid = resp.json()["id"]

        # With fee=2%, min_profit=20:
        # profit at 130 = 130 - 100 - (130*0.02) - 0 = 130 - 100 - 2.6 = 27.4 > 20 → must succeed
        good = auth_client.patch(
            f"/api/v1/admin/pricing/products/{pid}",
            json={"override_price_egp": "130.00"},
            headers=_h(auth_client),
        )
        assert good.status_code == 200
        assert good.json()["override_active"] is True

    def test_create_product_with_zero_price_rejected_by_schema(
        self, auth_client, provider, db
    ):
        """Schema: customer_price must be > 0 (Field(gt=0))."""
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Zero Price",
                "supplier_cost": "50.00",
                "customer_price": "0.00",
                "provider_id": provider.id,
                "supplier_product_id": f"ZP-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 422

    def test_create_product_with_negative_price_rejected_by_schema(
        self, auth_client, provider, db
    ):
        """Schema: negative customer_price is rejected (Field(gt=0))."""
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Negative Price",
                "supplier_cost": "50.00",
                "customer_price": "-10.00",
                "provider_id": provider.id,
                "supplier_product_id": f"NP-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 422


# ===========================================================================
# 3. Catalog Decoupling Verification
# ===========================================================================

class TestCatalogDecoupling:
    """Verify all catalog decoupling guards on POST /api/v1/admin/products."""

    def test_no_proposal_allows_creation(self, auth_client, provider, db):
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Clean Slate",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": f"CS-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201

    def test_pending_catalog_change_new_product_blocks_creation(
        self, auth_client, provider, db
    ):
        """Pending CatalogChange (NEW_PRODUCT) → 409 CATALOG_CHANGE_PENDING."""
        sid = f"BLOCKED-{_tok()}"
        db.add(CatalogChange(
            provider_id=provider.id,
            supplier_product_id=sid,
            change_type="NEW_PRODUCT",
            status="PENDING",
            current_data={},
            proposed_data={"name": "Pending"},
        ))
        db.commit()

        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Bypass Attempt",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": sid,
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CATALOG_CHANGE_PENDING"

    def test_approved_catalog_change_does_not_block_creation(
        self, auth_client, provider, db
    ):
        """APPROVED (non-pending) CatalogChange must NOT block — only PENDING blocks."""
        sid = f"APPROVED-{_tok()}"
        db.add(CatalogChange(
            provider_id=provider.id,
            supplier_product_id=sid,
            change_type="NEW_PRODUCT",
            status="APPROVED",
            current_data={},
            proposed_data={"name": "Approved"},
        ))
        db.commit()

        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Post Approval Manual",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": sid,
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 201

    def test_unlinked_resource_product_blocks_creation(
        self, auth_client, provider, db
    ):
        """ResourceProduct with product_id IS NULL → 409 SUPPLIER_RESOURCE_EXISTS."""
        sid = f"RP-{_tok()}"
        db.add(ResourceProduct(
            provider_id=provider.id,
            supplier_product_id=sid,
            name="Unapproved",
            supplier_cost=Decimal("50.00"),
            raw_cost=Decimal("50.00"),
            availability=True,
            raw_metadata={},
        ))
        db.commit()

        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "RP Bypass",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": sid,
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "SUPPLIER_RESOURCE_EXISTS"

    def test_duplicate_supplier_product_id_rejected(
        self, auth_client, provider, category, db
    ):
        """(provider_id, supplier_product_id) must be unique → 409 DUPLICATE_PRODUCT."""
        p = _make_product(db, provider, category)
        db.commit()

        resp = auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Dup",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": p.supplier_product_id,
            },
            headers=_h(auth_client),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "DUPLICATE_PRODUCT"

    def test_manual_product_without_supplier_id_bypasses_catalog_guards(
        self, auth_client, provider, db
    ):
        """Manual products (no provider/supplier_product_id) bypass catalog guards by design."""
        resp = auth_client.post(
            "/api/v1/admin/products",
            json={"name": "Pure Manual", "supplier_cost": "50.00", "customer_price": "150.00"},
            headers=_h(auth_client),
        )
        assert resp.status_code == 201


# ===========================================================================
# 4. Category Deletion Integrity
# ===========================================================================

class TestCategoryDeletionIntegrity:

    def test_category_with_active_product_blocked(
        self, auth_client, provider, category, db
    ):
        """409 CATEGORY_HAS_PRODUCTS when active product is assigned."""
        _make_product(db, provider, category)
        db.commit()
        resp = auth_client.delete(f"/api/v1/admin/categories/{category.id}", headers=_h(auth_client))
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CATEGORY_HAS_PRODUCTS"

    def test_category_with_archived_product_still_blocked(
        self, auth_client, provider, category, db
    ):
        """Soft-archived products still have category_id FK set → deletion still blocked.
        The admin API checks COUNT(products) regardless of is_active state.
        """
        p = _make_product(db, provider, category)
        p.is_active = False
        p.store_visible = False
        db.commit()

        resp = auth_client.delete(f"/api/v1/admin/categories/{category.id}", headers=_h(auth_client))
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CATEGORY_HAS_PRODUCTS"

    def test_category_schema_is_flat_no_parent_id(self, db):
        """Category model is flat — no parent_id / child-category hierarchy exists.
        Child-category protection is therefore not required.
        """
        col_names = {c.name for c in Category.__table__.columns}
        assert "parent_id" not in col_names

    def test_empty_category_deleted_successfully(self, auth_client, db):
        cat = Category(slug=f"empty-{_tok()}", name="Empty Cat", is_active=True)
        db.add(cat)
        db.commit()
        resp = auth_client.delete(f"/api/v1/admin/categories/{cat.id}", headers=_h(auth_client))
        assert resp.status_code == 204
        assert db.get(Category, cat.id) is None

    def test_delete_nonexistent_category_404(self, auth_client):
        resp = auth_client.delete("/api/v1/admin/categories/99999", headers=_h(auth_client))
        assert resp.status_code == 404


# ===========================================================================
# 5. Single Authoritative Price Mutation Path
# ===========================================================================

class TestSinglePriceMutationPath:

    def test_admin_product_update_request_has_no_price_fields(self):
        """Schema-level: AdminProductUpdateRequest must contain zero pricing fields."""
        from app.schemas import AdminProductUpdateRequest
        fields = set(AdminProductUpdateRequest.model_fields.keys())
        forbidden = {
            "customer_price", "supplier_cost", "suggested_price",
            "customer_price_override_egp", "override_price_egp",
            "markup_percent", "min_profit_egp", "gateway_fee_percent", "risk_reserve_egp",
        }
        assert not (fields & forbidden), f"Pricing fields must not exist on update schema: {fields & forbidden}"

    def test_patch_product_body_with_price_field_is_ignored_not_applied(
        self, auth_client, provider, category, db
    ):
        """Runtime: injecting customer_price in PATCH body must not change the stored price.
        Pydantic strips unknown fields → price must remain unchanged.
        """
        p = _make_product(db, provider, category, price="200.00")
        db.commit()

        resp = auth_client.patch(
            f"/api/v1/admin/products/{p.id}",
            json={"is_active": True, "customer_price": "1.00"},
            headers=_h(auth_client),
        )
        assert resp.status_code in (200, 422)
        db.refresh(p)
        assert p.customer_price == money("200.00"), "PATCH /admin/products must never mutate customer_price"

    def test_only_pricing_api_changes_stored_price(
        self, auth_client, provider, category, db
    ):
        """End-to-end: only PATCH /admin/pricing/products/{id} writes to customer_price."""
        _reset_pricing(auth_client)
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={
                "markup_percent": "0.00",
                "min_profit_egp": "0.00",
                "gateway_fee_percent": "2.00",
                "risk_reserve_egp": "0.00",
            },
            headers=_h(auth_client),
        )
        p = _make_product(db, provider, category, cost="10.00", price="100.00")
        db.commit()

        # Non-price PATCH
        auth_client.patch(f"/api/v1/admin/products/{p.id}", json={"is_active": True}, headers=_h(auth_client))
        db.refresh(p)
        assert p.customer_price == money("100.00")

        # Pricing API PATCH
        auth_client.patch(
            f"/api/v1/admin/pricing/products/{p.id}",
            json={"override_price_egp": "150.00"},
            headers=_h(auth_client),
        )
        db.refresh(p)
        assert p.customer_price == money("150.00")

    def test_no_other_admin_router_writes_pricing_fields(self):
        """Static source check: non-pricing admin routers must not assign pricing columns."""
        import pathlib
        admin_dir = pathlib.Path("d:/subzone_market/app/admin")
        price_field_assignments = [
            ".customer_price =",
            ".supplier_cost =",
            ".suggested_price =",
            ".customer_price_override_egp =",
        ]
        violations = []
        for py_file in admin_dir.glob("*.py"):
            if py_file.name == "pricing.py":
                continue
            src = py_file.read_text(encoding="utf-8")
            for pat in price_field_assignments:
                if pat in src:
                    violations.append(f"{py_file.name}: contains '{pat}'")
        assert not violations, "Non-pricing admin routers must not directly write pricing fields:\n" + "\n".join(violations)


# ===========================================================================
# 6. Audit Event Completeness (no missing, no duplicates per table)
# ===========================================================================

class TestAuditEventCompleteness:

    def test_product_created_emits_exactly_one_admin_audit(self, auth_client, provider, db):
        before = _count_admin_audit(db, "PRODUCT_CREATED")
        auth_client.post(
            "/api/v1/admin/products",
            json={
                "name": "Audit P",
                "supplier_cost": "50.00",
                "customer_price": "150.00",
                "provider_id": provider.id,
                "supplier_product_id": f"AP-{_tok()}",
            },
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "PRODUCT_CREATED") - before == 1

    def test_product_updated_emits_audit_only_when_changes_occur(
        self, auth_client, provider, category, db
    ):
        p = _make_product(db, provider, category)
        db.commit()
        before = _count_admin_audit(db, "PRODUCT_UPDATED")

        auth_client.patch(
            f"/api/v1/admin/products/{p.id}",
            json={"is_active": False},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "PRODUCT_UPDATED") - before == 1

    def test_product_updated_no_audit_when_nothing_changes(
        self, auth_client, provider, category, db
    ):
        p = _make_product(db, provider, category)
        db.commit()
        before = _count_admin_audit(db, "PRODUCT_UPDATED")

        # Empty PATCH body — no effective change
        auth_client.patch(f"/api/v1/admin/products/{p.id}", json={}, headers=_h(auth_client))
        assert _count_admin_audit(db, "PRODUCT_UPDATED") - before == 0

    def test_product_archived_emits_exactly_one_admin_audit(
        self, auth_client, provider, category, db
    ):
        p = _make_product(db, provider, category)
        db.commit()
        before = _count_admin_audit(db, "PRODUCT_ARCHIVED")

        auth_client.delete(f"/api/v1/admin/products/{p.id}", headers=_h(auth_client))
        assert _count_admin_audit(db, "PRODUCT_ARCHIVED") - before == 1

    def test_product_price_changed_emits_exactly_one_admin_audit(
        self, auth_client, provider, category, db
    ):
        _reset_pricing(auth_client)
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={
                "markup_percent": "0.00",
                "min_profit_egp": "0.00",
                "gateway_fee_percent": "2.00",
                "risk_reserve_egp": "0.00",
            },
            headers=_h(auth_client),
        )
        p = _make_product(db, provider, category, cost="10.00", price="100.00")
        db.commit()
        before = _count_admin_audit(db, "PRODUCT_PRICE_CHANGED")

        auth_client.patch(
            f"/api/v1/admin/pricing/products/{p.id}",
            json={"override_price_egp": "120.00"},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "PRODUCT_PRICE_CHANGED") - before == 1

    def test_product_reordered_batch_emits_exactly_one_admin_audit(
        self, auth_client, provider, category, db
    ):
        p1 = _make_product(db, provider, category)
        p2 = _make_product(db, provider, category)
        db.commit()
        before = _count_admin_audit(db, "PRODUCT_REORDERED")

        auth_client.patch(
            "/api/v1/admin/products/reorder",
            json={"items": [
                {"id": p1.id, "display_order": 20},
                {"id": p2.id, "display_order": 10},
            ]},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "PRODUCT_REORDERED") - before == 1

    def test_category_created_emits_exactly_one_admin_audit(self, auth_client, db):
        before = _count_admin_audit(db, "CATEGORY_CREATED")
        auth_client.post(
            "/api/v1/admin/categories",
            json={"name": f"Audit Cat {_tok()}"},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "CATEGORY_CREATED") - before == 1

    def test_category_updated_emits_exactly_one_admin_audit(
        self, auth_client, category, db
    ):
        before = _count_admin_audit(db, "CATEGORY_UPDATED")
        auth_client.patch(
            f"/api/v1/admin/categories/{category.id}",
            json={"name": f"Updated {_tok()}"},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "CATEGORY_UPDATED") - before == 1

    def test_category_deleted_emits_exactly_one_admin_audit(self, auth_client, db):
        cat = Category(slug=f"audit-del-{_tok()}", name="Audit Del", is_active=True)
        db.add(cat)
        db.commit()
        before = _count_admin_audit(db, "CATEGORY_DELETED")
        auth_client.delete(f"/api/v1/admin/categories/{cat.id}", headers=_h(auth_client))
        assert _count_admin_audit(db, "CATEGORY_DELETED") - before == 1

    def test_pricing_settings_updated_emits_exactly_one_admin_audit(
        self, auth_client, db
    ):
        _reset_pricing(auth_client)
        before = _count_admin_audit(db, "PRICING_SETTINGS_UPDATED")
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={"markup_percent": "18.00"},
            headers=_h(auth_client),
        )
        assert _count_admin_audit(db, "PRICING_SETTINGS_UPDATED") - before == 1

    def test_pricing_settings_reset_emits_exactly_one_admin_audit(
        self, auth_client, db
    ):
        auth_client.patch(
            "/api/v1/admin/pricing/settings",
            json={"markup_percent": "22.00"},
            headers=_h(auth_client),
        )
        before = _count_admin_audit(db, "PRICING_SETTINGS_RESET")
        auth_client.post("/api/v1/admin/pricing/settings/reset", headers=_h(auth_client))
        assert _count_admin_audit(db, "PRICING_SETTINGS_RESET") - before == 1

    def test_admin_audit_and_legacy_audit_are_distinct_tables_no_duplicate_within_same_table(
        self, auth_client, provider, category, db
    ):
        """rename_product → writes to legacy AuditLog (PRODUCT_NAME_UPDATED).
        Admin router → writes to AdminAuditLog (PRODUCT_UPDATED).
        Verify exactly one entry in each table for a single mutation.
        """
        p = _make_product(db, provider, category)
        db.commit()

        legacy_before = db.scalar(select(func.count(AuditLog.id))) or 0
        admin_before = db.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.action == "PRODUCT_UPDATED",
                AdminAuditLog.resource_id == str(p.id),
            )
        ) or 0

        auth_client.patch(
            f"/api/v1/admin/products/{p.id}",
            json={"custom_name": "Override Name"},
            headers=_h(auth_client),
        )

        admin_after = db.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.action == "PRODUCT_UPDATED",
                AdminAuditLog.resource_id == str(p.id),
            )
        ) or 0
        assert admin_after - admin_before == 1, "Exactly one AdminAuditLog entry per mutation"

        legacy_after = db.scalar(select(func.count(AuditLog.id))) or 0
        assert legacy_after > legacy_before, "Legacy AuditLog must also capture the rename"

