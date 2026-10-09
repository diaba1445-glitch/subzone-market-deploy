"""Phase 3 Test Suite: Admin Routing & Product Grouping APIs.

Covers all 33 required scenarios:
  1-5:   Create Merge (Two-child, Three-child, Child visibility False, Master attributes, Priorities)
  6-15:  Validation (Missing, Duplicate, Already assigned, Self-reference, Nested master,
                     Delivery mismatch, Duration mismatch, Region mismatch, Unprofitable, Invalid price)
  16-21: Routing Update (Reorder, Enable, Disable, Add compatible, Reject incompatible, Remove child)
  22-27: Unmerge (Successful unmerge, Children preserved, Historical allocations preserved,
                  Historical orders preserved, Child visibility restored, Master archived safely)
  28-29: Transactionality & Rollback (Validation failure zero writes, Update failure rolls back)
  30-31: Integrity & Concurrency (Single master invariant, Contiguous 1..N priorities)
  32-33: Authorization (Unauthorized 401, Authorized succeeds)
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    Category,
    Order,
    OrderFulfillmentAllocation,
    Payment,
    PricingSettings,
    Product,
    ProductRoutingRule,
    Provider,
)
from app.services.admin_auth import hash_password
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Fixtures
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
def test_admin(db: Session) -> AdminUser:
    admin = AdminUser(
        username="testadmin_p3",
        email="admin_p3@example.com",
        password_hash=hash_password("SecretAdminP3!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db: Session) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def auth_client(client: TestClient, test_admin: AdminUser) -> TestClient:
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testadmin_p3", "password": "SecretAdminP3!"},
    )
    assert resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


@pytest.fixture()
def catalog_setup(db: Session):
    """Seed providers, category, and standard standalone products."""
    p1 = Provider(id=1, slug="insightx", name="InsightX", is_active=True)
    p2 = Provider(id=2, slug="prodseller", name="ProdSeller", is_active=True)
    p3 = Provider(id=3, slug="reseller", name="Reseller API", is_active=True)
    db.add_all([p1, p2, p3])

    cat = Category(id=10, slug="ai-tools", name="AI Tools", is_active=True)
    db.add(cat)
    db.flush()

    # Ensure deterministic pricing settings for tests (min_profit = 10.00, fee = 3%)
    ps = db.get(PricingSettings, 1)
    if ps:
        ps.min_profit_egp = Decimal("10.00")
        ps.estimated_gateway_fee_percent = Decimal("3.0")
        ps.risk_reserve_egp = Decimal("0.00")
    else:
        ps = PricingSettings(
            id=1,
            default_markup_percent=Decimal("20.0"),
            min_profit_egp=Decimal("10.00"),
            estimated_gateway_fee_percent=Decimal("3.0"),
            risk_reserve_egp=Decimal("0.00"),
            updated_by="system",
        )
        db.add(ps)
    db.flush()

    c1 = Product(
        id=101,
        provider_id=1,
        supplier_product_id="gemini_p1",
        name="Gemini Pro 18 Months (Provider A)",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 10}},
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        category_id=10,
    )
    c2 = Product(
        id=102,
        provider_id=2,
        supplier_product_id="gemini_p2",
        name="Gemini Pro 18 Months (Provider B)",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("75.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 5}},
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        category_id=10,
    )
    c3 = Product(
        id=103,
        provider_id=3,
        supplier_product_id="gemini_p3",
        name="Gemini Pro 18 Months (Provider C)",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("80.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 8}},
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        category_id=10,
    )
    db.add_all([c1, c2, c3])
    db.commit()

    return {"p1": p1, "p2": p2, "p3": p3, "cat": cat, "c1": c1, "c2": c2, "c3": c3}


# ===========================================================================
# 1-5: Create Merge Tests
# ===========================================================================


def test_01_successful_two_child_merge(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 1: Admin successfully merges two child products into a Master Product."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Gemini Pro 18 Months",
            "customer_price": "120.00",
            "description": "Unified 18M subscription",
            "category_id": 10,
            "child_product_ids": [101, 102],
        },
    )
    assert resp.status_code == 201, resp.json()
    data = resp.json()
    assert data["name"] == "Gemini Pro 18 Months"
    assert data["is_master"] is True
    assert len(data["children"]) == 2
    assert data["children"][0]["child_product_id"] == 101
    assert data["children"][0]["priority"] == 1
    assert data["children"][1]["child_product_id"] == 102
    assert data["children"][1]["priority"] == 2


def test_02_successful_three_child_merge(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 2: Admin successfully merges three child products with explicit priority."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Gemini Pro 18 Months (3 Providers)",
            "customer_price": "120.00",
            "children": [
                {"child_product_id": 103, "priority": 1, "is_enabled": True},
                {"child_product_id": 101, "priority": 2, "is_enabled": True},
                {"child_product_id": 102, "priority": 3, "is_enabled": False},
            ],
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert len(data["children"]) == 3
    # 103 must be P1, 101 P2, 102 P3
    assert data["children"][0]["child_product_id"] == 103
    assert data["children"][0]["priority"] == 1
    assert data["children"][1]["child_product_id"] == 101
    assert data["children"][1]["priority"] == 2
    assert data["children"][2]["child_product_id"] == 102
    assert data["children"][2]["priority"] == 3
    assert data["children"][2]["is_enabled"] is False


def test_03_child_visibility_becomes_false_after_merge(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 3: Merged child products receive store_visible=False (hidden from store catalog)."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Gemini Pro Unified",
            "customer_price": "120.00",
            "child_product_ids": [101, 102],
        },
    )
    assert resp.status_code == 201

    db.expire_all()
    c1 = db.get(Product, 101)
    c2 = db.get(Product, 102)
    assert c1.store_visible is False
    assert c2.store_visible is False
    # But internal operational state must remain active
    assert c1.is_active is True
    assert c2.is_active is True
    assert c1.availability is True
    assert c2.availability is True


def test_04_master_product_created_with_correct_attributes(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 4: Master product created with is_master=True, visible, correct price and category."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Gemini Pro Master Official",
            "customer_price": "130.00",
            "description": "Premium Gemini access",
            "category_id": 10,
            "broadcast_image_url": "https://example.com/cover.png",
            "child_product_ids": [101],
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    master_id = data["master_product_id"]

    master = db.get(Product, master_id)
    assert master is not None
    assert master.is_master is True
    assert master.store_visible is True
    assert master.is_active is True
    assert master.availability is True
    assert master.customer_price == Decimal("130.00")
    assert master.description == "Premium Gemini access"
    assert master.category_id == 10
    assert master.product_metadata.get("broadcast_image_url") == "https://example.com/cover.png"
    assert master.product_metadata.get("is_master_group") is True
    # Real provider FK preserved, no synthetic slug
    assert master.provider_id == 1


def test_05_correct_priorities_assigned(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 5: Submitted child IDs receive deterministic contiguous 1..N priorities."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Gemini Ordered",
            "customer_price": "120.00",
            "child_product_ids": [102, 103, 101],
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    priorities = [(c["child_product_id"], c["priority"]) for c in data["children"]]
    assert priorities == [(102, 1), (103, 2), (101, 3)]


# ===========================================================================
# 6-15: Validation Tests
# ===========================================================================


def test_06_missing_child_rejected_404(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 6: Unknown child product ID returns 404."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Invalid Group",
            "customer_price": "120.00",
            "child_product_ids": [101, 99999],
        },
    )
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_07_duplicate_child_in_request_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 7: Duplicate child ID in same request returns 400."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Dup Group",
            "customer_price": "120.00",
            "child_product_ids": [101, 101],
        },
    )
    assert resp.status_code == 400
    assert "duplicate" in resp.json()["detail"].lower()


def test_08_child_already_assigned_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 8: Child already assigned to Master A cannot be assigned to Master B."""
    # Merge 101 into Master A
    auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master A", "customer_price": "120.00", "child_product_ids": [101]},
    )

    # Attempt to merge 101 into Master B
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master B", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    assert resp.status_code == 400
    assert "already assigned" in str(resp.json()["detail"]).lower()


def test_09_self_reference_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 9: Master product cannot be its own child on routing update."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master Self", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Try updating routing with master_id as a child
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={"rules": [{"child_product_id": master_id, "priority": 1}]},
    )
    assert resp.status_code == 400
    assert "cannot be its own child" in resp.json()["detail"].lower()


def test_10_master_cannot_contain_another_master_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 10: Nested master groups are rejected."""
    # Create Master A
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master A", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_a_id = m_resp.json()["master_product_id"]

    # Try creating Master B with Master A as child
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master B", "customer_price": "120.00", "child_product_ids": [master_a_id, 102]},
    )
    assert resp.status_code == 400
    assert "nested master groups are not permitted" in resp.json()["detail"].lower()


def test_11_delivery_type_mismatch_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 11: Merging CDK and Team Invite products is rejected."""
    ti_product = Product(
        id=104,
        provider_id=1,
        supplier_product_id="gemini_ti",
        name="Gemini Team Invite",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="team_invite",
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add(ti_product)
    db.commit()

    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Incompatible Delivery", "customer_price": "120.00", "child_product_ids": [101, 104]},
    )
    assert resp.status_code == 400
    assert "delivery type mismatch" in resp.json()["detail"].lower()


def test_12_duration_mismatch_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 12: Merging 1 Month and 18 Months products is rejected."""
    short_prod = Product(
        id=105,
        provider_id=1,
        supplier_product_id="gemini_1m",
        name="Gemini 1 Month",
        customer_price=Decimal("50.00"),
        supplier_cost=Decimal("20.00"),
        currency="EGP",
        duration="1 Month",
        delivery_type="cdk",
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add(short_prod)
    db.commit()

    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Duration Mismatch", "customer_price": "120.00", "child_product_ids": [101, 105]},
    )
    assert resp.status_code == 400
    assert "duration mismatch" in resp.json()["detail"].lower()


def test_13_region_mismatch_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 13: Merging products locked to different regions is rejected."""
    us_prod = Product(
        id=106,
        provider_id=1,
        supplier_product_id="gemini_us",
        name="Gemini US Only",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="cdk",
        product_metadata={"region": "US"},
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    tr_prod = Product(
        id=107,
        provider_id=2,
        supplier_product_id="gemini_tr",
        name="Gemini Turkey Only",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="cdk",
        product_metadata={"region": "TR"},
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add_all([us_prod, tr_prod])
    db.commit()

    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Region Mismatch", "customer_price": "120.00", "child_product_ids": [106, 107]},
    )
    assert resp.status_code == 400
    assert "region mismatch" in resp.json()["detail"].lower()


def test_14_all_unprofitable_children_rejected_400(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 14: Setting a Master price that makes all children unprofitable is rejected."""
    # customer_price = 72, cost = 70.
    # After gateway fee (~2.16) and risk reserve, profit < min_profit (10 EGP)
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Unprofitable Master",
            "customer_price": "72.00",
            "child_product_ids": [101, 102],
        },
    )
    assert resp.status_code == 400
    data = resp.json()["detail"]
    assert data["error"] == "unprofitable_child"
    assert len(data["unprofitable_children"]) == 2


def test_15_invalid_price_rejected_422(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 15: Zero or negative customer price rejected with 422."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Invalid Price", "customer_price": "0.00", "child_product_ids": [101]},
    )
    assert resp.status_code == 422


# ===========================================================================
# 16-21: Routing Update Tests
# ===========================================================================


def test_16_reorder_priorities_atomically(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 16: Admin reorders routing priorities; rules rewrite to 1..N atomically."""
    # Create with P1=101, P2=102, P3=103
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Reorder Test", "customer_price": "120.00", "child_product_ids": [101, 102, 103]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Reorder to 103 -> 1, 101 -> 2, 102 -> 3
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={
            "rules": [
                {"child_product_id": 103, "priority": 1},
                {"child_product_id": 101, "priority": 2},
                {"child_product_id": 102, "priority": 3},
            ]
        },
    )
    assert resp.status_code == 200
    children = resp.json()["children"]
    assert children[0]["child_product_id"] == 103
    assert children[0]["priority"] == 1
    assert children[1]["child_product_id"] == 101
    assert children[1]["priority"] == 2
    assert children[2]["child_product_id"] == 102
    assert children[2]["priority"] == 3


def test_17_enable_child_route(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 17: Admin enables a previously disabled child route."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Enable Test",
            "customer_price": "120.00",
            "children": [
                {"child_product_id": 101, "priority": 1, "is_enabled": True},
                {"child_product_id": 102, "priority": 2, "is_enabled": False},
            ],
        },
    )
    master_id = m_resp.json()["master_product_id"]
    assert m_resp.json()["children"][1]["is_enabled"] is False

    # Enable child 102
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={
            "rules": [
                {"child_product_id": 101, "priority": 1, "is_enabled": True},
                {"child_product_id": 102, "priority": 2, "is_enabled": True},
            ]
        },
    )
    assert resp.status_code == 200
    assert resp.json()["children"][1]["is_enabled"] is True


def test_18_disable_child_route(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 18: Disabling a child route keeps product active but flags is_enabled=False."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Disable Test", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    master_id = m_resp.json()["master_product_id"]

    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={
            "rules": [
                {"child_product_id": 101, "priority": 1, "is_enabled": False},
                {"child_product_id": 102, "priority": 2, "is_enabled": True},
            ]
        },
    )
    assert resp.status_code == 200
    children = resp.json()["children"]
    assert children[0]["child_product_id"] == 101
    assert children[0]["is_enabled"] is False

    # Child product itself must not be altered
    c1 = db.get(Product, 101)
    assert c1.is_active is True
    assert c1.availability is True


def test_19_add_compatible_child_to_master(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 19: Adding a new compatible child product to existing Master."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Add Child Test", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]
    assert len(m_resp.json()["children"]) == 1

    # Add child 102
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={
            "rules": [
                {"child_product_id": 101, "priority": 1},
                {"child_product_id": 102, "priority": 2},
            ]
        },
    )
    assert resp.status_code == 200
    assert len(resp.json()["children"]) == 2
    # Child 102 must have store_visible set to False
    c2 = db.get(Product, 102)
    assert c2.store_visible is False


def test_20_reject_incompatible_child_on_update(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 20: Adding an incompatible child to existing Master is rejected."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Update Incompatible", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Seed incompatible Team Invite product
    ti = Product(
        id=108,
        provider_id=1,
        supplier_product_id="gemini_ti_2",
        name="Gemini TI",
        customer_price=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        duration="18 Months",
        delivery_type="team_invite",
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add(ti)
    db.commit()

    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={"rules": [{"child_product_id": 101, "priority": 1}, {"child_product_id": 108, "priority": 2}]},
    )
    assert resp.status_code == 400
    assert "delivery type mismatch" in resp.json()["detail"].lower()


def test_21_remove_child_from_master_restores_store_visible(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 21: Removing a child restores store_visible=True and removes routing rule."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Remove Test", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Remove 102 by submitting only 101
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={"rules": [{"child_product_id": 101, "priority": 1}]},
    )
    assert resp.status_code == 200
    assert len(resp.json()["children"]) == 1

    db.expire_all()
    c2 = db.get(Product, 102)
    assert c2.store_visible is True
    # Rule for 102 deleted
    r2 = db.scalar(select(ProductRoutingRule).where(ProductRoutingRule.child_product_id == 102))
    assert r2 is None


# ===========================================================================
# 22-27: Unmerge Tests
# ===========================================================================


def test_22_successful_unmerge(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 22: Unmerging dissolves the group, deletes rules, and restores children."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Unmerge Target", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    master_id = m_resp.json()["master_product_id"]

    resp = auth_client.post(
        f"/api/v1/admin/products/{master_id}/unmerge",
        headers=_headers(auth_client),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "UNMERGED"
    assert data["restored_children_count"] == 2
    assert set(data["restored_child_ids"]) == {101, 102}


def test_23_unmerge_preserves_child_products(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 23: Child Product rows remain fully intact in products table after unmerge."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Preserve Test", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    master_id = m_resp.json()["master_product_id"]

    auth_client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=_headers(auth_client))

    c1 = db.get(Product, 101)
    c2 = db.get(Product, 102)
    assert c1 is not None
    assert c2 is not None
    assert c1.name == "Gemini Pro 18 Months (Provider A)"
    assert c2.name == "Gemini Pro 18 Months (Provider B)"


def test_24_unmerge_preserves_historical_allocations(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 24: Past order_fulfillment_allocations rows are NOT deleted on unmerge."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Historical Allocation Test", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Create dummy order & allocation referencing master and child
    order = Order(
        internal_order_id="TEST-HIST-1",
        user_id=1,
        product_id=master_id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("120.00"),
        customer_amount=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    alloc = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=101,
        provider_id=1,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        supplier_order_id="SUPP-HIST-101",
        status="FULFILLED",
    )
    db.add(alloc)
    db.commit()

    # Unmerge master
    auth_client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=_headers(auth_client))

    # Allocation must still exist and be intact
    db.expire_all()
    preserved_alloc = db.get(OrderFulfillmentAllocation, alloc.id)
    assert preserved_alloc is not None
    assert preserved_alloc.supplier_order_id == "SUPP-HIST-101"
    assert preserved_alloc.child_product_id == 101


def test_25_unmerge_preserves_historical_orders(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 25: Past Order rows referencing master product_id remain valid."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Order History Test", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    order = Order(
        internal_order_id="TEST-HIST-ORDER",
        user_id=1,
        product_id=master_id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("120.00"),
        customer_amount=Decimal("120.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    auth_client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=_headers(auth_client))

    db.expire_all()
    preserved_order = db.get(Order, order.id)
    assert preserved_order is not None
    assert preserved_order.product_id == master_id


def test_26_unmerge_restores_child_store_visibility(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 26: Children have store_visible restored to True upon unmerge."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Visibility Restore Test", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    master_id = m_resp.json()["master_product_id"]

    auth_client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=_headers(auth_client))

    db.expire_all()
    assert db.get(Product, 101).store_visible is True
    assert db.get(Product, 102).store_visible is True


def test_27_unmerge_archives_master_safely(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 27: Master product is archived (inactive, hidden) and never hard deleted."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Archive Lifecycle Test", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    auth_client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=_headers(auth_client))

    db.expire_all()
    master = db.get(Product, master_id)
    assert master is not None  # Not deleted!
    assert master.is_active is False
    assert master.store_visible is False
    assert master.availability is False
    assert "unmerged_at" in (master.product_metadata or {})


# ===========================================================================
# 28-29: Transactionality Tests
# ===========================================================================


def test_28_validation_failure_rolls_back_completely(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 28: If one child validation fails, zero database changes are committed."""
    initial_rule_count = db.scalar(select(func.count(ProductRoutingRule.id))) or 0
    initial_product_count = db.scalar(select(func.count(Product.id))) or 0

    # Submit with one valid child (101) and one invalid child (99999)
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Rollback Test", "customer_price": "120.00", "child_product_ids": [101, 99999]},
    )
    assert resp.status_code == 404

    db.expire_all()
    # Child 101 must NOT have been set to store_visible=False
    assert db.get(Product, 101).store_visible is True
    # Zero new products or rules created
    assert db.scalar(select(func.count(Product.id))) == initial_product_count
    assert db.scalar(select(func.count(ProductRoutingRule.id))) == initial_rule_count


def test_29_failed_update_rolls_back_atomically(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 29: Failed update rolls back presentation and rule changes completely."""
    m_resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Original Name", "customer_price": "120.00", "child_product_ids": [101]},
    )
    master_id = m_resp.json()["master_product_id"]

    # Try updating with new name AND an invalid child ID (causes failure)
    resp = auth_client.put(
        f"/api/v1/admin/products/{master_id}/routing",
        headers=_headers(auth_client),
        json={
            "name": "Modified Name Should Not Persist",
            "rules": [{"child_product_id": 101, "priority": 1}, {"child_product_id": 88888, "priority": 2}],
        },
    )
    assert resp.status_code == 404

    db.expire_all()
    master = db.get(Product, master_id)
    assert master.name == "Original Name"


# ===========================================================================
# 30-31: Integrity Tests
# ===========================================================================


def test_30_child_cannot_belong_to_multiple_masters(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 30: System blocks assigning a child to two master products."""
    auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master 1", "customer_price": "120.00", "child_product_ids": [101]},
    )

    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Master 2", "customer_price": "120.00", "child_product_ids": [101]},
    )
    assert resp.status_code == 400
    assert "already assigned" in str(resp.json()["detail"]).lower()


def test_31_priorities_remain_contiguous_normalized(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 31: Submitting non-contiguous priorities (e.g. 10, 50, 100) normalizes to 1, 2, 3."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={
            "name": "Non-contiguous Priority Test",
            "customer_price": "120.00",
            "children": [
                {"child_product_id": 101, "priority": 100},
                {"child_product_id": 102, "priority": 10},
                {"child_product_id": 103, "priority": 50},
            ],
        },
    )
    assert resp.status_code == 201
    children = resp.json()["children"]
    # 102 (10) -> 1, 103 (50) -> 2, 101 (100) -> 3
    assert children[0]["child_product_id"] == 102
    assert children[0]["priority"] == 1
    assert children[1]["child_product_id"] == 103
    assert children[1]["priority"] == 2
    assert children[2]["child_product_id"] == 101
    assert children[2]["priority"] == 3


# ===========================================================================
# 32-33: Authorization Tests
# ===========================================================================


def test_32_unauthorized_request_rejected_401(client: TestClient, db: Session, catalog_setup):
    """Scenario 32: Unauthenticated request to /admin/products/merge returns 401."""
    resp = client.post(
        "/api/v1/admin/products/merge",
        json={"name": "Unauthorized Merge", "customer_price": "120.00", "child_product_ids": [101]},
    )
    assert resp.status_code == 401


def test_33_api_key_auth_request_succeeds(client: TestClient, db: Session, catalog_setup):
    """Scenario 33: Request using valid X-Admin-Key header succeeds without cookie."""
    from app.config import get_settings
    settings = get_settings()
    settings.admin_api_key = "test-secret-admin-key-12345"

    resp = client.post(
        "/api/v1/admin/products/merge",
        headers={"X-Admin-Key": "test-secret-admin-key-12345"},
        json={"name": "API Key Merge", "customer_price": "120.00", "child_product_ids": [101]},
    )
    assert resp.status_code == 201
    assert resp.json()["name"] == "API Key Merge"


def test_34_master_product_admin_stock_reflects_aggregated_child_capacity(auth_client: TestClient, db: Session, catalog_setup):
    """Scenario 34: Admin products list and detail reflect aggregated child capacity for master products."""
    resp = auth_client.post(
        "/api/v1/admin/products/merge",
        headers=_headers(auth_client),
        json={"name": "Stock Parity Master", "customer_price": "120.00", "child_product_ids": [101, 102]},
    )
    assert resp.status_code == 201
    master_id = resp.json()["master_product_id"]

    # 1. GET /api/v1/admin/products
    list_resp = auth_client.get("/api/v1/admin/products", headers=_headers(auth_client))
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    master_item = next(it for it in items if it["id"] == master_id)

    # Master product must NOT show out of stock when children have stock!
    assert master_item["availability"] is True
    assert master_item["is_purchasable"] is True
    assert (master_item["purchasable_quantity"] or 0) > 0
    assert (master_item["stock"] or 0) > 0

    # 2. GET /api/v1/admin/products/{master_id}
    detail_resp = auth_client.get(f"/api/v1/admin/products/{master_id}", headers=_headers(auth_client))
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["availability"] is True
    assert detail["is_purchasable"] is True
    assert (detail["purchasable_quantity"] or 0) > 0
    assert (detail["stock"] or 0) > 0
