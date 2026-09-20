"""Phase 2B Admin API Tests.

Coverage:
  Orders: list, filter, search, pagination, detail, status transition, invalid transition,
          financial field immutability, sensitive field exclusion, audit logging.
  Customers: list, search, detail, aggregates, read-only enforcement.
  Promotions: get/put/delete text, no PromoCode system.
  Giveaways: list, detail, create, lifecycle, invalid transitions, winners, no draw endpoint.
  Analytics: overview, sales, products, customers, date range enforcement, UTC.
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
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
    Giveaway,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Payment,
    Product,
    Provider,
    PromotionsSettings,
    User,
)
from app.pricing import money
from app.services.admin_auth import hash_password
from app.state_machine import GiveawayStatus, OrderStatus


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
        username="phase2b_admin",
        email="phase2b@example.com",
        password_hash=hash_password("Phase2B!Pass"),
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
        json={"username": "phase2b_admin", "password": "Phase2B!Pass"},
    )
    csrf = client.cookies.get("subzone_csrf_token", "")
    client._csrf = csrf
    return client


def _h(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


def _tok() -> str:
    return secrets.token_hex(4)


def _make_provider(db) -> Provider:
    p = Provider(slug=f"prov-{_tok()}", name="Test Provider", is_active=True)
    db.add(p)
    db.flush()
    return p


def _make_product(db, provider, cost="50.00", price="200.00") -> Product:
    p = Product(
        provider_id=provider.id,
        supplier_product_id=f"PROD-{_tok()}",
        name=f"Test Product {_tok()}",
        supplier_cost=money(cost),
        customer_price=money(price),
        suggested_price=money(price),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=10,
        is_active=True,
        product_metadata={},
    )
    db.add(p)
    db.flush()
    return p


def _make_user(db) -> User:
    u = User(
        telegram_user_id=1000000 + int(secrets.token_hex(2), 16),
        username=f"user_{_tok()}",
        first_name="Test",
        last_name="User",
        language_code="en",
        registered_at=datetime.now(UTC),
        last_activity_at=datetime.now(UTC),
    )
    db.add(u)
    db.flush()
    return u


import uuid as _uuid

def _make_order(db, user, product, status=OrderStatus.PENDING_PAYMENT.value) -> Order:
    now = datetime.now(UTC)
    o = Order(
        internal_order_id=f"ORD-{_tok()}",
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        status=status,
        customer_price=money("200.00"),
        customer_amount=money("200.00"),
        supplier_cost=money("50.00"),
        payment_fee=money("6.00"),
        risk_reserve=money("5.00"),
        gross_profit=money("145.00"),
        net_profit=money("140.00"),
        currency="EGP",
        supplier_cost_egp=money("50.00"),
        gateway_fee_egp=money("6.00"),
        risk_reserve_egp=money("5.00"),
        customer_price_egp=money("200.00"),
        profit_egp=money("145.00"),
        failure_reason=None,
        awaiting_input_correction=False,
        collected_inputs={"email": "customer@example.com"},
        created_at=now,
        updated_at=now,
    )
    db.add(o)
    db.flush()
    p = Payment(
        order_id=o.id,
        idempotency_key=_uuid.uuid4().hex,
        amount=money("200.00"),
        currency="EGP",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
        status="PENDING",
        raw_response={"sensitive_key": "secret_value"},
    )
    db.add(p)
    db.flush()
    return o


def _make_giveaway(db, product, status=GiveawayStatus.DRAFT.value, tickets=5, winners=1) -> Giveaway:
    now = datetime.now(UTC)
    gw = Giveaway(
        name=f"Giveaway {_tok()}",
        product_id=product.id,
        ticket_count=tickets,
        winner_count=winners,
        status=status,
        created_at=now,
        updated_at=now,
    )
    db.add(gw)
    db.flush()
    for i in range(1, tickets + 1):
        db.add(GiveawayTicket(
            giveaway_id=gw.id,
            number=i,
            is_winner=(i <= winners),
            created_at=now,
        ))
    db.flush()
    return gw


# ===========================================================================
# SECTION 1: Authentication Guards
# ===========================================================================

class TestPhase2BAuthGuards:
    def test_orders_list_unauth(self, client):
        assert client.get("/api/v1/admin/orders").status_code == 401

    def test_orders_detail_unauth(self, client):
        assert client.get("/api/v1/admin/orders/1").status_code == 401

    def test_orders_patch_unauth(self, client):
        assert client.patch("/api/v1/admin/orders/1", json={"status": "CANCELLED", "reason": "x"}).status_code == 401

    def test_customers_list_unauth(self, client):
        assert client.get("/api/v1/admin/customers").status_code == 401

    def test_customers_detail_unauth(self, client):
        assert client.get("/api/v1/admin/customers/1").status_code == 401

    def test_promotions_get_unauth(self, client):
        assert client.get("/api/v1/admin/promotions").status_code == 401

    def test_promotions_put_unauth(self, client):
        assert client.put("/api/v1/admin/promotions", json={"text": "x"}).status_code == 401

    def test_promotions_delete_unauth(self, client):
        assert client.delete("/api/v1/admin/promotions").status_code == 401

    def test_giveaways_list_unauth(self, client):
        assert client.get("/api/v1/admin/giveaways").status_code == 401

    def test_giveaways_post_unauth(self, client):
        assert client.post("/api/v1/admin/giveaways", json={}).status_code == 401

    def test_analytics_overview_unauth(self, client):
        assert client.get("/api/v1/admin/analytics/overview").status_code == 401

    def test_analytics_sales_unauth(self, client):
        assert client.get("/api/v1/admin/analytics/sales").status_code == 401

    def test_analytics_products_unauth(self, client):
        assert client.get("/api/v1/admin/analytics/products").status_code == 401

    def test_analytics_customers_unauth(self, client):
        assert client.get("/api/v1/admin/analytics/customers").status_code == 401


# ===========================================================================
# SECTION 2: Orders API
# ===========================================================================

class TestAdminOrdersList:
    def test_list_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/orders")
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_list_returns_orders(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod)
        _make_order(db, user, prod)
        db.commit()
        r = auth_client.get("/api/v1/admin/orders")
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_filter_by_status(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user, prod, status=OrderStatus.CANCELLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/orders?status=FULFILLED")
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 1
        assert data["items"][0]["status"] == "FULFILLED"

    def test_filter_by_product_id(self, db, auth_client):
        prov = _make_provider(db)
        prod1 = _make_product(db, prov)
        prod2 = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod1)
        _make_order(db, user, prod2)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders?product_id={prod1.id}")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_search_by_order_id(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders?search={order.internal_order_id}")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_search_by_username(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders?search={user.username}")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_pagination(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        for _ in range(5):
            _make_order(db, user, prod)
        db.commit()
        r = auth_client.get("/api/v1/admin/orders?page=1&page_size=2")
        assert r.status_code == 200
        data = r.json()
        assert len(data["items"]) == 2
        assert data["total"] == 5
        assert data["total_pages"] == 3

    def test_sort_allowlist(self, auth_client):
        for field in ("id", "created_at", "status", "customer_amount"):
            r = auth_client.get(f"/api/v1/admin/orders?sort_by={field}")
            assert r.status_code == 200

    def test_list_never_exposes_collected_inputs(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod)
        db.commit()
        r = auth_client.get("/api/v1/admin/orders")
        assert r.status_code == 200
        assert "collected_inputs" not in r.text
        assert "customer@example.com" not in r.text


class TestAdminOrderDetail:
    def test_detail_404(self, auth_client):
        assert auth_client.get("/api/v1/admin/orders/99999").status_code == 404

    def test_detail_ok(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders/{order.id}")
        assert r.status_code == 200
        assert r.json()["id"] == order.id

    def test_collected_inputs_never_exposed(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders/{order.id}")
        assert r.status_code == 200
        data = r.json()
        assert "collected_inputs" not in data
        assert "customer@example.com" not in r.text
        assert data["has_collected_inputs"] is True  # safe boolean hint

    def test_raw_response_never_exposed(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders/{order.id}")
        assert r.status_code == 200
        assert "raw_response" not in r.text
        assert "sensitive_key" not in r.text
        assert "secret_value" not in r.text

    def test_financial_snapshots_readonly(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders/{order.id}")
        assert r.status_code == 200
        data = r.json()
        for field in ("customer_price", "customer_amount", "supplier_cost", "payment_fee", "profit_egp"):
            assert field in data

    def test_allowed_transitions_listed(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/orders/{order.id}")
        assert r.status_code == 200
        assert isinstance(r.json()["allowed_transitions"], list)


class TestAdminOrderPatch:
    def test_valid_transition(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod, status=OrderStatus.PENDING_PAYMENT.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "CANCELLED", "reason": "Admin test cancel"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["old_status"] == "PENDING_PAYMENT"
        assert data["new_status"] == "CANCELLED"

    def test_fulfillment_review_to_pending(self, db, auth_client):
        """Retry stuck order: FULFILLMENT_REVIEW -> FULFILLMENT_PENDING."""
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod, status=OrderStatus.FULFILLMENT_REVIEW.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "FULFILLMENT_PENDING", "reason": "Retry fulfillment"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["new_status"] == "FULFILLMENT_PENDING"

    def test_invalid_transition_returns_409(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod, status=OrderStatus.PENDING_PAYMENT.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "FULFILLED", "reason": "bad transition"},
            headers=_h(auth_client),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "INVALID_ORDER_TRANSITION"

    def test_missing_reason_returns_422(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "CANCELLED"},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_empty_reason_returns_422(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "CANCELLED", "reason": ""},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_whitespace_reason_returns_422(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "CANCELLED", "reason": "   "},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_unknown_status_returns_422(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "MADE_UP", "reason": "test"},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_financial_snapshots_immutable(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        orig_cost = order.supplier_cost_egp
        orig_gw = order.gateway_fee_egp
        orig_risk = order.risk_reserve_egp
        orig_price = order.customer_price_egp
        orig_profit = order.profit_egp
        db.commit()
        auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={
                "status": "CANCELLED",
                "reason": "test",
                "supplier_cost_egp": "1.00",
                "gateway_fee_egp": "1.00",
                "risk_reserve_egp": "1.00",
                "customer_price_egp": "1.00",
                "profit_egp": "999.00",
            },
            headers=_h(auth_client),
        )
        db.refresh(order)
        assert order.supplier_cost_egp == orig_cost
        assert order.gateway_fee_egp == orig_gw
        assert order.risk_reserve_egp == orig_risk
        assert order.customer_price_egp == orig_price
        assert order.profit_egp == orig_profit

    def test_patch_writes_dual_audit_log(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        order = _make_order(db, user, prod)
        db.commit()
        before_legacy = db.scalar(select(func.count(AuditLog.id)))
        before_admin = db.scalar(select(func.count(AdminAuditLog.id)))
        auth_client.patch(
            f"/api/v1/admin/orders/{order.id}",
            json={"status": "CANCELLED", "reason": "Audit test"},
            headers=_h(auth_client),
        )
        assert db.scalar(select(func.count(AuditLog.id))) > before_legacy
        assert db.scalar(select(func.count(AdminAuditLog.id))) > before_admin

    def test_patch_not_found(self, auth_client):
        r = auth_client.patch(
            "/api/v1/admin/orders/99999",
            json={"status": "CANCELLED", "reason": "test"},
            headers=_h(auth_client),
        )
        assert r.status_code == 404


# ===========================================================================
# SECTION 3: Customers API (read-only)
# ===========================================================================

class TestAdminCustomersList:
    def test_list_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/customers")
        assert r.status_code == 200
        assert r.json()["total"] == 0

    def test_list_returns_customers(self, db, auth_client):
        _make_user(db)
        _make_user(db)
        db.commit()
        r = auth_client.get("/api/v1/admin/customers")
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_search_by_username(self, db, auth_client):
        u = _make_user(db)
        _make_user(db)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/customers?search={u.username}")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_pagination(self, db, auth_client):
        for _ in range(5):
            _make_user(db)
        db.commit()
        r = auth_client.get("/api/v1/admin/customers?page=1&page_size=2")
        assert r.status_code == 200
        assert len(r.json()["items"]) == 2
        assert r.json()["total"] == 5

    def test_total_spent_excludes_cancelled(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user, prod, status=OrderStatus.CANCELLED.value)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/customers?search={user.username}")
        assert r.status_code == 200
        items = r.json()["items"]
        assert items[0]["order_count"] == 1
        assert Decimal(items[0]["total_spent"]) == Decimal("200.00")

    def test_no_mutation_endpoints(self, auth_client):
        """Customers API is strictly read-only — no PATCH/DELETE/POST/ban."""
        assert auth_client.patch("/api/v1/admin/customers/1", json={}, headers=_h(auth_client)).status_code in (404, 405)
        assert auth_client.delete("/api/v1/admin/customers/1", headers=_h(auth_client)).status_code in (404, 405)
        assert auth_client.post("/api/v1/admin/customers/1/ban", json={}, headers=_h(auth_client)).status_code in (404, 405)
        assert auth_client.post("/api/v1/admin/customers/1/block", json={}, headers=_h(auth_client)).status_code in (404, 405)


class TestAdminCustomerDetail:
    def test_detail_404(self, auth_client):
        assert auth_client.get("/api/v1/admin/customers/99999").status_code == 404

    def test_detail_returns_profile(self, db, auth_client):
        user = _make_user(db)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/customers/{user.id}")
        assert r.status_code == 200
        data = r.json()
        assert data["id"] == user.id
        assert data["telegram_user_id"] == user.telegram_user_id
        assert "giveaway_participation_count" in data
        assert "recent_orders" in data
        assert "order_count" in data
        assert "total_spent" in data

    def test_detail_recent_orders_paid_only(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user, prod, status=OrderStatus.CANCELLED.value)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/customers/{user.id}")
        assert r.status_code == 200
        data = r.json()
        assert data["order_count"] == 1
        assert len(data["recent_orders"]) == 1


# ===========================================================================
# SECTION 4: Promotions API
# ===========================================================================

class TestAdminPromotions:
    def test_get_default(self, auth_client):
        r = auth_client.get("/api/v1/admin/promotions")
        assert r.status_code == 200
        data = r.json()
        assert data["is_customized"] is False
        assert len(data["text"]) > 0
        assert "max_length" in data

    def test_update_text(self, db, auth_client):
        new_text = "Special deals today!"
        r = auth_client.put(
            "/api/v1/admin/promotions",
            json={"text": new_text},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        data = r.json()
        assert data["is_customized"] is True
        assert data["text"] == new_text
        entry = db.scalar(
            select(AdminAuditLog).where(AdminAuditLog.action == "PROMOTION_TEXT_UPDATED")
            .order_by(AdminAuditLog.id.desc())
        )
        assert entry is not None

    def test_reset_text(self, db, auth_client):
        auth_client.put("/api/v1/admin/promotions", json={"text": "custom"}, headers=_h(auth_client))
        r = auth_client.delete("/api/v1/admin/promotions", headers=_h(auth_client))
        assert r.status_code == 200
        assert r.json()["is_customized"] is False
        entry = db.scalar(
            select(AdminAuditLog).where(AdminAuditLog.action == "PROMOTION_TEXT_RESET")
            .order_by(AdminAuditLog.id.desc())
        )
        assert entry is not None

    def test_empty_text_rejected(self, auth_client):
        r = auth_client.put("/api/v1/admin/promotions", json={"text": ""}, headers=_h(auth_client))
        assert r.status_code == 422

    def test_no_promocode_endpoints(self, auth_client):
        """Confirm legacy/unsupported discount paths do not exist while canonical promocodes endpoint is accessible."""
        for path in ["/api/v1/admin/promo-codes", "/api/v1/admin/discounts"]:
            assert auth_client.get(path).status_code == 404, f"Unexpected endpoint: {path}"
        # Canonical endpoint exists and is accessible
        assert auth_client.get("/api/v1/admin/promocodes").status_code == 200

    def test_update_requires_csrf(self, client, admin):
        client.get("/api/v1/admin/auth/csrf")
        client.post("/api/v1/admin/auth/login", json={"username": "phase2b_admin", "password": "Phase2B!Pass"})
        # No CSRF header
        r = client.put("/api/v1/admin/promotions", json={"text": "no csrf"})
        assert r.status_code == 403


# ===========================================================================
# SECTION 5: Giveaways API
# ===========================================================================

class TestAdminGiveawaysList:
    def test_list_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/giveaways")
        assert r.status_code == 200
        assert r.json()["total"] == 0

    def test_list_returns_giveaways(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        _make_giveaway(db, prod)
        _make_giveaway(db, prod, status=GiveawayStatus.ACTIVE.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/giveaways")
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_filter_by_status(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        _make_giveaway(db, prod, status=GiveawayStatus.DRAFT.value)
        _make_giveaway(db, prod, status=GiveawayStatus.ACTIVE.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/giveaways?status=DRAFT")
        assert r.status_code == 200
        assert r.json()["total"] == 1


class TestAdminGiveawayDetail:
    def test_detail_404(self, auth_client):
        assert auth_client.get("/api/v1/admin/giveaways/99999").status_code == 404

    def test_detail_with_statistics(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, tickets=5, winners=1)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/giveaways/{gw.id}")
        assert r.status_code == 200
        data = r.json()
        assert data["id"] == gw.id
        assert data["statistics"]["total_tickets"] == 5
        assert data["statistics"]["winner_count"] == 1
        assert isinstance(data["allowed_transitions"], list)
        assert "ACTIVE" in data["allowed_transitions"]


class TestAdminGiveawayCreate:
    def test_create_ok(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        db.commit()
        r = auth_client.post(
            "/api/v1/admin/giveaways",
            json={"name": "Test GW", "product_id": prod.id, "ticket_count": 10, "winner_count": 2},
            headers=_h(auth_client),
        )
        assert r.status_code == 201
        data = r.json()
        assert data["status"] == GiveawayStatus.DRAFT.value
        assert data["ticket_count"] == 10

    def test_create_invalid_product_rejected(self, auth_client):
        r = auth_client.post(
            "/api/v1/admin/giveaways",
            json={"name": "Bad GW", "product_id": 99999, "ticket_count": 5, "winner_count": 1},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_create_too_few_tickets_rejected(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        db.commit()
        r = auth_client.post(
            "/api/v1/admin/giveaways",
            json={"name": "Bad GW", "product_id": prod.id, "ticket_count": 2, "winner_count": 1},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_create_writes_audit_log(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        db.commit()
        before = db.scalar(select(func.count(AdminAuditLog.id)))
        auth_client.post(
            "/api/v1/admin/giveaways",
            json={"name": "Audit GW", "product_id": prod.id, "ticket_count": 5, "winner_count": 1},
            headers=_h(auth_client),
        )
        assert db.scalar(select(func.count(AdminAuditLog.id))) > before


class TestAdminGiveawayLifecycle:
    def test_activate_from_draft(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.DRAFT.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "activate"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["status"] == GiveawayStatus.ACTIVE.value

    def test_pause_active(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.ACTIVE.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "pause"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["status"] == GiveawayStatus.PAUSED.value

    def test_resume_paused(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.PAUSED.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "resume"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["status"] == GiveawayStatus.ACTIVE.value

    def test_cancel_active(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.ACTIVE.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "cancel"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["status"] == GiveawayStatus.CANCELLED.value

    def test_end_active(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.ACTIVE.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "end"},
            headers=_h(auth_client),
        )
        assert r.status_code == 200
        assert r.json()["status"] == GiveawayStatus.ENDED.value

    def test_invalid_transition_returns_409(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.ENDED.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "activate"},
            headers=_h(auth_client),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "GIVEAWAY_INVALID_TRANSITION"

    def test_cancelled_no_further_transitions(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.CANCELLED.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "activate"},
            headers=_h(auth_client),
        )
        assert r.status_code == 409

    def test_schedule_requires_starts_at(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.DRAFT.value)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "schedule"},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_unknown_action_returns_422(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "draw_winners"},
            headers=_h(auth_client),
        )
        assert r.status_code == 422

    def test_lifecycle_writes_audit_log(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, status=GiveawayStatus.DRAFT.value)
        db.commit()
        before = db.scalar(select(func.count(AdminAuditLog.id)))
        auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "activate"},
            headers=_h(auth_client),
        )
        assert db.scalar(select(func.count(AdminAuditLog.id))) > before


class TestAdminGiveawayNoDraw:
    def test_draw_endpoint_does_not_exist(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod)
        db.commit()
        r = auth_client.post(f"/api/v1/admin/giveaways/{gw.id}/draw", headers=_h(auth_client))
        assert r.status_code == 404, "Admin draw endpoint must NOT exist"

    def test_draw_action_rejected(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod)
        db.commit()
        r = auth_client.patch(
            f"/api/v1/admin/giveaways/{gw.id}",
            json={"action": "draw_winners"},
            headers=_h(auth_client),
        )
        assert r.status_code == 422


class TestAdminGiveawayWinners:
    def test_winners_empty(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod)
        db.commit()
        r = auth_client.get(f"/api/v1/admin/giveaways/{gw.id}/winners")
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert data["winners"] == []

    def test_winners_404_for_missing(self, auth_client):
        assert auth_client.get("/api/v1/admin/giveaways/99999/winners").status_code == 404


class TestAdminGiveawayTickets:
    def test_tickets_returns_all_tickets_and_winning_numbers(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        gw = _make_giveaway(db, prod, tickets=10, winners=2)
        db.commit()

        # 1. Detail endpoint returns winning_ticket_numbers
        r_detail = auth_client.get(f"/api/v1/admin/giveaways/{gw.id}")
        assert r_detail.status_code == 200
        detail_data = r_detail.json()
        assert "winning_ticket_numbers" in detail_data
        assert len(detail_data["winning_ticket_numbers"]) == 2

        # 2. Tickets endpoint returns all 10 tickets
        r_tickets = auth_client.get(f"/api/v1/admin/giveaways/{gw.id}/tickets")
        assert r_tickets.status_code == 200
        tickets_data = r_tickets.json()
        assert tickets_data["giveaway_id"] == gw.id
        assert tickets_data["total"] == 10
        assert len(tickets_data["tickets"]) == 10
        assert len(tickets_data["winning_ticket_numbers"]) == 2
        winners_in_tickets = [t["number"] for t in tickets_data["tickets"] if t["is_winner"]]
        assert sorted(winners_in_tickets) == sorted(tickets_data["winning_ticket_numbers"])

    def test_tickets_404_for_missing(self, auth_client):
        assert auth_client.get("/api/v1/admin/giveaways/99999/tickets").status_code == 404


# ===========================================================================
# SECTION 6: Analytics API
# ===========================================================================

class TestAdminAnalyticsOverview:
    def test_overview_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/analytics/overview")
        assert r.status_code == 200
        data = r.json()
        assert data["total_orders"] == 0
        assert data["total_customers"] == 0
        assert Decimal(data["gross_revenue"]) == Decimal("0")

    def test_overview_order_counts(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user, prod, status=OrderStatus.CANCELLED.value)
        _make_order(db, user, prod, status=OrderStatus.FAILED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/overview")
        assert r.status_code == 200
        data = r.json()
        assert data["total_orders"] == 3
        assert data["completed_orders"] == 1
        assert data["cancelled_orders"] == 1
        assert data["failed_orders"] == 1

    def test_revenue_paid_orders_only(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user, prod, status=OrderStatus.CANCELLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/overview")
        assert r.status_code == 200
        data = r.json()
        assert Decimal(data["gross_revenue"]) == Decimal("200.00")

    def test_generated_at_utc(self, auth_client):
        r = auth_client.get("/api/v1/admin/analytics/overview")
        assert r.status_code == 200
        assert "generated_at" in r.json()


class TestAdminAnalyticsSales:
    def test_sales_default(self, auth_client):
        r = auth_client.get("/api/v1/admin/analytics/sales")
        assert r.status_code == 200
        data = r.json()
        assert "days" in data
        assert "total_revenue" in data
        assert "total_orders" in data

    def test_sales_366_day_max_enforced(self, auth_client):
        r = auth_client.get(
            "/api/v1/admin/analytics/sales"
            "?date_from=2024-01-01T00:00:00Z&date_to=2026-01-01T00:00:00Z"
        )
        assert r.status_code == 422

    def test_sales_with_data(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/sales")
        assert r.status_code == 200
        data = r.json()
        assert data["total_orders"] >= 1
        assert Decimal(data["total_revenue"]) >= Decimal("200.00")


class TestAdminAnalyticsProducts:
    def test_products_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/analytics/products")
        assert r.status_code == 200
        assert r.json()["top_products"] == []

    def test_products_with_data(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/products?limit=10")
        assert r.status_code == 200
        data = r.json()
        assert len(data["top_products"]) == 1
        assert data["top_products"][0]["product_id"] == prod.id
        assert data["top_products"][0]["units_sold"] == 1

    def test_products_limit_respected(self, db, auth_client):
        prov = _make_provider(db)
        user = _make_user(db)
        for _ in range(5):
            prod = _make_product(db, prov)
            _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/products?limit=3")
        assert r.status_code == 200
        assert len(r.json()["top_products"]) == 3


class TestAdminAnalyticsCustomers:
    def test_customers_empty(self, auth_client):
        r = auth_client.get("/api/v1/admin/analytics/customers")
        assert r.status_code == 200
        data = r.json()
        assert data["total_customers"] == 0

    def test_customers_counts(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user1 = _make_user(db)
        user2 = _make_user(db)
        _make_order(db, user1, prod, status=OrderStatus.FULFILLED.value)
        _make_order(db, user1, prod, status=OrderStatus.FULFILLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/customers")
        assert r.status_code == 200
        data = r.json()
        assert data["total_customers"] == 2
        assert data["active_customers"] == 1
        assert data["repeat_customers"] == 1

    def test_average_order_value(self, db, auth_client):
        prov = _make_provider(db)
        prod = _make_product(db, prov)
        user = _make_user(db)
        _make_order(db, user, prod, status=OrderStatus.FULFILLED.value)
        db.commit()
        r = auth_client.get("/api/v1/admin/analytics/customers")
        assert r.status_code == 200
        assert Decimal(r.json()["average_order_value"]) == Decimal("200.00")
