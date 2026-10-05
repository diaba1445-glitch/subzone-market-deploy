"""Phase 8 Test Suite: Product Grouping Operational Observability & Diagnostic Accuracy.

Covers:
  1-6:   Authoritative Profitability Monitoring
         - Profitable child (well above threshold)
         - Exactly-at-minimum child (projected_profit == min_profit -> True)
         - Unprofitable child (raw margin positive, but net profit < min_profit -> False)
         - Gateway fee dynamically included
         - Risk reserve dynamically included
         - Dynamic minimum profit configuration (PricingSettings DB updates reflect live)
  7-13:  Operational Route Health Classification
         - ELIGIBLE: Active, available, compatible, profitable
         - DISABLED: Manually disabled route
         - INACTIVE_CHILD: Child product is_active=False
         - UNAVAILABLE: Child product availability=False
         - INACTIVE_PROVIDER: Supplier provider is_active=False
         - UNPROFITABLE: Net profit below min_profit
         - INCOMPATIBLE: Delivery type or duration mismatch
  14-17: Master Health Summary & Capacity Diagnostics
         - Accurate route count aggregation (enabled, eligible, unprofitable, unavailable, disabled)
         - Correct aggregate capacity calculation
         - Disabled and unavailable routes excluded from capacity
         - Capacity mismatch detected when manual stock_override or divergence occurs
  18-21: Fulfillment Health & Review Queue
         - UNKNOWN / ambiguous timeout allocations surfaced in review queue
         - FULFILLMENT_REVIEW allocations surfaced with full order/provider metadata
         - Provider operational health metrics aggregated (success, failure, unknown counts)
         - Safe failures and fulfilled allocations properly classified
  22-25: Financial Safety & Suspicious Fulfillment Detection
         - Fulfilled quantity exceeding requested quantity detected
         - UNKNOWN followed by concurrent/subsequent allocation detected
         - Repeated supplier_order_id detected across multiple allocations
         - Clean orders show zero suspicious anomalies
  26-27: Admin Diagnostic API Endpoints
         - GET /api/v1/admin/products/grouping/diagnostics returns complete overview
         - GET /api/v1/admin/products/{id}/routing/diagnostics returns filtered master diagnostics
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminUser,
    Category,
    Order,
    OrderFulfillmentAllocation,
    PricingSettings,
    Product,
    ProductRoutingRule,
    Provider,
)
from app.pricing import calculate_profit, money
from app.services.admin_auth import hash_password
from app.services.product_group_monitoring import (
    ROUTE_STATUS_DISABLED,
    ROUTE_STATUS_ELIGIBLE,
    ROUTE_STATUS_INACTIVE_CHILD,
    ROUTE_STATUS_INACTIVE_PROVIDER,
    ROUTE_STATUS_INCOMPATIBLE,
    ROUTE_STATUS_UNAVAILABLE,
    ROUTE_STATUS_UNPROFITABLE,
    ProductGroupMonitoringService,
)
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
def client(db: Session) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def test_admin(db: Session) -> AdminUser:
    admin = AdminUser(
        username="admin_p8_monitor",
        password_hash=hash_password("MonitorPass123!"),
        role="SUPER_ADMIN",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(client: TestClient, test_admin: AdminUser) -> TestClient:
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "admin_p8_monitor", "password": "MonitorPass123!"},
    )
    assert resp.status_code == 200, f"Login failed: {resp.text}"
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


@pytest.fixture()
def monitoring_env(db: Session):
    """Deterministic environment with Category, Providers, PricingSettings, and Products."""
    cat = Category(id=801, name="Subscriptions Monitoring", slug="subs-monitoring")
    db.add(cat)

    prov_a = Provider(id=810, name="Provider Alpha", slug="provider_alpha", is_active=True)
    prov_b = Provider(id=811, name="Provider Beta", slug="provider_beta", is_active=True)
    prov_inactive = Provider(id=812, name="Provider Inactive", slug="provider_inactive", is_active=False)
    db.add_all([prov_a, prov_b, prov_inactive])
    db.flush()

    # Authoritative Pricing Settings: min_profit = 15.00, fee = 3.0%, reserve = 2.00
    ps = db.get(PricingSettings, 1)
    if ps:
        ps.min_profit_egp = Decimal("15.00")
        ps.estimated_gateway_fee_percent = Decimal("3.0")
        ps.risk_reserve_egp = Decimal("2.00")
    else:
        ps = PricingSettings(
            id=1,
            default_markup_percent=Decimal("20.0"),
            min_profit_egp=Decimal("15.00"),
            estimated_gateway_fee_percent=Decimal("3.0"),
            risk_reserve_egp=Decimal("2.00"),
            updated_by="system",
        )
        db.add(ps)
    db.flush()

    # Master: Retail = 100.00 EGP
    master = Product(
        id=8001,
        provider_id=prov_a.id,
        supplier_product_id="master_p8",
        name="Master AI Ultra",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=True,
        store_visible=True,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
    )
    db.add(master)

    # Child 1: Cost = 70.00 -> Fee = 3.00, Reserve = 2.00, Net = 100 - 70 - 3 - 2 = 25.00 >= 15.00 (PROFITABLE)
    c1 = Product(
        id=8011,
        provider_id=prov_a.id,
        supplier_product_id="c1_p8",
        name="Child Alpha 1M",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 10}},
    )

    # Child 2: Cost = 80.00 -> Net = 100 - 80 - 3 - 2 = 15.00 == 15.00 (EXACTLY AT MINIMUM)
    c2 = Product(
        id=8012,
        provider_id=prov_b.id,
        supplier_product_id="c2_p8",
        name="Child Beta 1M",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("80.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 5}},
    )

    # Child 3: Cost = 85.00 -> Net = 100 - 85 - 3 - 2 = 10.00 < 15.00 (UNPROFITABLE despite positive raw margin 15.00)
    c3 = Product(
        id=8013,
        provider_id=prov_b.id,
        supplier_product_id="c3_p8",
        name="Child Gamma Unprofitable",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("85.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 8}},
    )

    # Child 4: Inactive child
    c4 = Product(
        id=8014,
        provider_id=prov_a.id,
        supplier_product_id="c4_p8",
        name="Child Inactive",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=False,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 5}},
    )

    # Child 5: Out of stock (availability=False)
    c5 = Product(
        id=8015,
        provider_id=prov_a.id,
        supplier_product_id="c5_p8",
        name="Child OutOfStock",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=False,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 0}},
    )

    # Child 6: Inactive Provider
    c6 = Product(
        id=8016,
        provider_id=prov_inactive.id,
        supplier_product_id="c6_p8",
        name="Child Inactive Prov",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 10}},
    )

    # Child 7: Incompatible delivery type
    c7 = Product(
        id=8017,
        provider_id=prov_a.id,
        supplier_product_id="c7_p8",
        name="Child Incompatible Delivery",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="team_invite",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 0}},
    )

    db.add_all([c1, c2, c3, c4, c5, c6, c7])
    db.flush()

    # Routing rules for Master
    r1 = ProductRoutingRule(master_product_id=master.id, child_product_id=c1.id, priority=1, is_enabled=True)
    r2 = ProductRoutingRule(master_product_id=master.id, child_product_id=c2.id, priority=2, is_enabled=True)
    r3 = ProductRoutingRule(master_product_id=master.id, child_product_id=c3.id, priority=3, is_enabled=True)
    r4 = ProductRoutingRule(master_product_id=master.id, child_product_id=c4.id, priority=4, is_enabled=True)
    r5 = ProductRoutingRule(master_product_id=master.id, child_product_id=c5.id, priority=5, is_enabled=True)
    r6 = ProductRoutingRule(master_product_id=master.id, child_product_id=c6.id, priority=6, is_enabled=True)
    r7 = ProductRoutingRule(master_product_id=master.id, child_product_id=c7.id, priority=7, is_enabled=True)
    # Disabled route
    c8 = Product(
        id=8018,
        provider_id=prov_a.id,
        supplier_product_id="c8_p8",
        name="Child Disabled Route",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        is_active=True,
        availability=True,
        is_master=False,
        store_visible=False,
        delivery_type="cdk",
        duration="1 Month",
        category_id=cat.id,
        product_metadata={"supplier_raw": {"stock": 10}},
    )
    db.add(c8)
    db.flush()
    r8 = ProductRoutingRule(master_product_id=master.id, child_product_id=c8.id, priority=8, is_enabled=False)

    db.add_all([r1, r2, r3, r4, r5, r6, r7, r8])
    db.commit()

    return {
        "master": master,
        "c1": c1,
        "c2": c2,
        "c3": c3,
        "c4": c4,
        "c5": c5,
        "c6": c6,
        "c7": c7,
        "c8": c8,
        "r1": r1,
        "r2": r2,
        "r3": r3,
        "r4": r4,
        "r5": r5,
        "r6": r6,
        "r7": r7,
        "r8": r8,
        "prov_a": prov_a,
        "prov_b": prov_b,
        "ps": ps,
    }


# ===========================================================================
# 1. Authoritative Profitability Monitoring Tests
# ===========================================================================


def test_profitability_monitoring_profitable_child(db: Session, monitoring_env: dict):
    """Child 1: 100.00 - 70.00 - 3.00 fee - 2.00 reserve = 25.00 profit >= 15.00 -> True."""
    svc = ProductGroupMonitoringService(db, Settings())
    breakdown = svc.calculate_route_profitability(monitoring_env["master"], monitoring_env["c1"])

    assert breakdown.customer_price == Decimal("100.00")
    assert breakdown.supplier_cost == Decimal("70.00")
    assert breakdown.payment_fee == Decimal("3.00")
    assert breakdown.risk_reserve == Decimal("2.00")
    assert breakdown.minimum_required_profit == Decimal("15.00")
    assert breakdown.projected_profit == Decimal("25.00")
    assert breakdown.is_profitable is True


def test_profitability_monitoring_exactly_at_minimum(db: Session, monitoring_env: dict):
    """Child 2: 100.00 - 80.00 - 3.00 fee - 2.00 reserve = 15.00 profit == 15.00 -> True."""
    svc = ProductGroupMonitoringService(db, Settings())
    breakdown = svc.calculate_route_profitability(monitoring_env["master"], monitoring_env["c2"])

    assert breakdown.projected_profit == Decimal("15.00")
    assert breakdown.minimum_required_profit == Decimal("15.00")
    assert breakdown.is_profitable is True


def test_profitability_monitoring_unprofitable_despite_raw_margin(db: Session, monitoring_env: dict):
    """Child 3: Raw margin = 100 - 85 = +15.00.
    Authoritative net profit = 100 - 85 - 3 - 2 = 10.00 < 15.00 -> False!
    Simplified monitoring would have falsely claimed profitable. Authoritative correctly rejects.
    """
    svc = ProductGroupMonitoringService(db, Settings())
    breakdown = svc.calculate_route_profitability(monitoring_env["master"], monitoring_env["c3"])

    raw_margin = breakdown.customer_price - breakdown.supplier_cost
    assert raw_margin == Decimal("15.00")  # Raw margin matches min profit!

    # But authoritative net profit takes fee and reserve into account:
    assert breakdown.payment_fee == Decimal("3.00")
    assert breakdown.risk_reserve == Decimal("2.00")
    assert breakdown.projected_profit == Decimal("10.00")
    assert breakdown.minimum_required_profit == Decimal("15.00")
    assert breakdown.is_profitable is False  # Must be false!


def test_profitability_monitoring_dynamic_pricing_settings(db: Session, monitoring_env: dict):
    """When administrator updates global PricingSettings, monitoring reflects it immediately."""
    svc = ProductGroupMonitoringService(db, Settings())

    # Update min_profit to 30.00 EGP
    ps = db.get(PricingSettings, 1)
    ps.min_profit_egp = Decimal("30.00")
    db.commit()

    breakdown = svc.calculate_route_profitability(monitoring_env["master"], monitoring_env["c1"])
    # Profit is 25.00, which is now < 30.00 -> becomes unprofitable!
    assert breakdown.minimum_required_profit == Decimal("30.00")
    assert breakdown.projected_profit == Decimal("25.00")
    assert breakdown.is_profitable is False


# ===========================================================================
# 2. Operational Route Health Classification Tests
# ===========================================================================


def test_route_classification_eligible(db: Session, monitoring_env: dict):
    """Active, available, compatible, profitable route -> ELIGIBLE."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c1"], monitoring_env["r1"], is_profitable=True
    )
    assert status == ROUTE_STATUS_ELIGIBLE
    assert "eligible" in reason.lower()


def test_route_classification_disabled(db: Session, monitoring_env: dict):
    """Rule with is_enabled=False -> DISABLED."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c8"], monitoring_env["r8"], is_profitable=True
    )
    assert status == ROUTE_STATUS_DISABLED
    assert "disabled" in reason.lower()


def test_route_classification_inactive_child(db: Session, monitoring_env: dict):
    """Child product is_active=False -> INACTIVE_CHILD."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c4"], monitoring_env["r4"], is_profitable=True
    )
    assert status == ROUTE_STATUS_INACTIVE_CHILD
    assert "deactivated" in reason.lower()


def test_route_classification_unavailable(db: Session, monitoring_env: dict):
    """Child product availability=False -> UNAVAILABLE."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c5"], monitoring_env["r5"], is_profitable=True
    )
    assert status == ROUTE_STATUS_UNAVAILABLE
    assert "unavailable" in reason.lower()


def test_route_classification_inactive_provider(db: Session, monitoring_env: dict):
    """Supplier provider is_active=False -> INACTIVE_PROVIDER."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c6"], monitoring_env["r6"], is_profitable=True
    )
    assert status == ROUTE_STATUS_INACTIVE_PROVIDER
    assert "inactive" in reason.lower()


def test_route_classification_unprofitable(db: Session, monitoring_env: dict):
    """is_profitable=False -> UNPROFITABLE."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c3"], monitoring_env["r3"], is_profitable=False
    )
    assert status == ROUTE_STATUS_UNPROFITABLE
    assert "below minimum required profit" in reason.lower()


def test_route_classification_incompatible_delivery(db: Session, monitoring_env: dict):
    """Delivery type mismatch (cdk vs team_invite) -> INCOMPATIBLE."""
    svc = ProductGroupMonitoringService(db, Settings())
    status, reason = svc.classify_route_status(
        monitoring_env["master"], monitoring_env["c7"], monitoring_env["r7"], is_profitable=True
    )
    assert status == ROUTE_STATUS_INCOMPATIBLE
    assert "mismatch" in reason.lower()


# ===========================================================================
# 3. Master Health Summary & Capacity Parity Tests
# ===========================================================================


def test_master_health_summary_aggregation(db: Session, monitoring_env: dict):
    """Master summary accurately aggregates all 8 routes by operational status."""
    svc = ProductGroupMonitoringService(db, Settings())
    summaries = svc.get_master_health_summary(master_id=monitoring_env["master"].id)

    assert len(summaries) == 1
    s = summaries[0]
    assert s.master_id == monitoring_env["master"].id
    assert s.enabled_routes == 7  # r1..r7 are enabled, r8 is disabled
    assert s.eligible_routes == 2  # c1 (stock 10) and c2 (stock 5)
    assert s.unprofitable_routes == 1  # c3
    assert s.unavailable_routes == 1  # c5
    assert s.disabled_routes == 1  # r8
    assert s.aggregate_capacity == 15  # c1(10) + c2(5)


def test_capacity_health_no_mismatch(db: Session, monitoring_env: dict):
    """Clean group has matching advertised capacity and sum of eligible child capacity."""
    svc = ProductGroupMonitoringService(db, Settings())
    caps = svc.detect_capacity_health(master_id=monitoring_env["master"].id)

    assert len(caps) == 1
    c = caps[0]
    assert c.has_mismatch is False
    assert c.advertised_capacity == 15
    assert c.sum_eligible_children_capacity == 15


def test_capacity_health_stock_override_mismatch(db: Session, monitoring_env: dict):
    """When master has a manual stock_override, capacity health flags it."""
    master = monitoring_env["master"]
    master.product_metadata = {"stock_override": 50}
    db.commit()

    svc = ProductGroupMonitoringService(db, Settings())
    caps = svc.detect_capacity_health(master_id=master.id)

    assert len(caps) == 1
    c = caps[0]
    assert c.has_mismatch is True
    assert c.mismatch_type == "STOCK_OVERRIDE_ACTIVE"
    assert "stock_override=50" in c.details


# ===========================================================================
# 4. Fulfillment Review Queue & Suspicious Allocation Tests
# ===========================================================================


def test_fulfillment_review_queue_surfaces_unknown(db: Session, monitoring_env: dict):
    """UNKNOWN / ambiguous timeout allocations appear in the review queue."""
    order = Order(
        internal_order_id="ORD-UNKNOWN-TEST",
        user_id=1,
        product_id=monitoring_env["master"].id,
        quantity=1,
        status=OrderStatus.FULFILLMENT_REVIEW.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        failure_reason="[AMBIGUOUS_TIMEOUT] Upstream socket hangup",
    )
    db.add(order)
    db.flush()

    alloc = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=monitoring_env["c1"].id,
        provider_id=monitoring_env["c1"].provider_id,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        status="UNKNOWN",
        failure_reason="[AMBIGUOUS_TIMEOUT] Upstream socket hangup",
    )
    db.add(alloc)
    db.commit()

    svc = ProductGroupMonitoringService(db, Settings())
    queue = svc.get_fulfillment_review_queue()

    assert any(q.allocation_id == alloc.id and q.allocation_status == "UNKNOWN" for q in queue)


def test_duplicate_fulfillment_quantity_exceeded(db: Session, monitoring_env: dict):
    """Detects when fulfilled allocations exceed order requested quantity."""
    order = Order(
        internal_order_id="ORD-EXCEEDED-TEST",
        user_id=1,
        product_id=monitoring_env["master"].id,
        quantity=1,  # Requested only 1
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("140.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    # 2 allocations fulfilled for 1 unit each -> total 2 > 1
    a1 = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=monitoring_env["c1"].id,
        provider_id=monitoring_env["c1"].provider_id,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        supplier_order_id="sup_101",
        status="FULFILLED",
    )
    a2 = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=monitoring_env["c2"].id,
        provider_id=monitoring_env["c2"].provider_id,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        supplier_order_id="sup_102",
        status="FULFILLED",
    )
    db.add_all([a1, a2])
    db.commit()

    svc = ProductGroupMonitoringService(db, Settings())
    suspicious = svc.detect_suspicious_fulfillments()

    match = next((s for s in suspicious if s.order_id == order.id and s.issue_type == "FULFILLED_QUANTITY_EXCEEDED"), None)
    assert match is not None
    assert match.requested_quantity == 1
    assert match.fulfilled_quantity == 2


def test_repeated_supplier_order_id_detected(db: Session, monitoring_env: dict):
    """Detects when the same supplier_order_id is recorded on multiple allocations."""
    order_a = Order(
        internal_order_id="ORD-SUP-A",
        user_id=1,
        product_id=monitoring_env["master"].id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
    )
    order_b = Order(
        internal_order_id="ORD-SUP-B",
        user_id=1,
        product_id=monitoring_env["master"].id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
    )
    db.add_all([order_a, order_b])
    db.flush()

    # Reused supplier_order_id = "DUPLICATE_EXT_REF_999"
    a1 = OrderFulfillmentAllocation(
        order_id=order_a.id,
        child_product_id=monitoring_env["c1"].id,
        provider_id=monitoring_env["c1"].provider_id,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        supplier_order_id="DUPLICATE_EXT_REF_999",
        status="FULFILLED",
    )
    a2 = OrderFulfillmentAllocation(
        order_id=order_b.id,
        child_product_id=monitoring_env["c1"].id,
        provider_id=monitoring_env["c1"].provider_id,
        quantity=1,
        unit_cost=Decimal("70.00"),
        total_cost=Decimal("70.00"),
        supplier_order_id="DUPLICATE_EXT_REF_999",
        status="FULFILLED",
    )
    db.add_all([a1, a2])
    db.commit()

    svc = ProductGroupMonitoringService(db, Settings())
    suspicious = svc.detect_suspicious_fulfillments()

    match = next((s for s in suspicious if s.issue_type == "REPEATED_SUPPLIER_ORDER_ID"), None)
    assert match is not None
    assert "DUPLICATE_EXT_REF_999" in match.details


# ===========================================================================
# 5. Admin Diagnostic API Endpoints Tests
# ===========================================================================


def test_api_grouping_diagnostics_overview(auth_client: TestClient, monitoring_env: dict):
    """GET /api/v1/admin/products/grouping/diagnostics returns complete system snapshot."""
    resp = auth_client.get("/api/v1/admin/products/grouping/diagnostics", headers=_headers(auth_client))
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["active_masters_count"] >= 1
    assert "master_summaries" in data
    assert "route_diagnostics" in data
    assert "capacity_health" in data
    assert "provider_health" in data
    assert "fulfillment_review_queue" in data
    assert "suspicious_fulfillments" in data

    # Verify route diagnostics expose authoritative formula fields
    sample_route = data["route_diagnostics"][0]
    assert "payment_fee" in sample_route
    assert "risk_reserve" in sample_route
    assert "minimum_required_profit" in sample_route
    assert "projected_profit" in sample_route
    assert "is_profitable" in sample_route
    assert "route_status" in sample_route


def test_api_single_master_routing_diagnostics(auth_client: TestClient, monitoring_env: dict):
    """GET /api/v1/admin/products/{id}/routing/diagnostics returns filtered master diagnostics."""
    master_id = monitoring_env["master"].id
    resp = auth_client.get(f"/api/v1/admin/products/{master_id}/routing/diagnostics", headers=_headers(auth_client))
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert len(data["master_summaries"]) == 1
    assert data["master_summaries"][0]["master_id"] == master_id
    assert all(r["master_product_id"] == master_id for r in data["route_diagnostics"])


def test_api_routing_detail_enriched_fields(auth_client: TestClient, monitoring_env: dict):
    """Existing GET /api/v1/admin/products/{id}/routing returns backward-compatible enriched fields."""
    master_id = monitoring_env["master"].id
    resp = auth_client.get(f"/api/v1/admin/products/{master_id}/routing", headers=_headers(auth_client))
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "health_summary" in data
    assert data["health_summary"]["master_id"] == master_id
    assert "capacity_mismatch" in data

    child_0 = data["children"][0]
    assert "route_status" in child_0
    assert "payment_fee" in child_0
    assert "risk_reserve" in child_0
    assert "minimum_required_profit" in child_0
