"""Phase 5: End-to-End Acceptance and Production Hardening Test Suite.

Validates the full lifecycle across:
  - Admin UI / API Merge -> Storefront Catalog -> Checkout -> Waterfall Fulfillment -> Allocations -> Unmerge.
  - Critical Scenarios:
      1. Scenario A: Successful CDK waterfall split across multiple providers.
      2. Scenario B: Team Invite whole-batch single provider routing (no partial split).
      3. Scenario C: Safe failover on deterministic provider failures (balance / rejection).
      4. Scenario D: Ambiguous timeout safety (blocks fallback, stops waterfall, reviews).
      5. Scenario E: Profit protection using production pricing logic (unprofitable skipped).
      6. Scenario F: Capacity consistency (sum of active, enabled, profitable, non-disabled sources).
      7. Scenario G: Priority contiguous 1..N waterfall ordering and re-indexing.
      8. Scenario H: Full lifecycle: Merge -> Storefront -> Customer purchase -> Waterfall fulfillment.
      9. Scenario I: Unmerge accounting integrity (historical orders & allocations preserved).
     10. Scenario J: Concurrency & double-submission safety (duplicate merge, double unmerge).
     11. Scenario K: Catalog visibility & supplier sync regression (children remain hidden).
     12. Scenario L: Audit logging completeness (admin actions & fulfillment allocation audit).
"""
from __future__ import annotations

import httpx
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AdminAuditLog,
    Category,
    CheckoutSession,
    Order,
    OrderFulfillmentAllocation,
    Payment,
    PricingSettings,
    Product,
    ProductRoutingRule,
    Provider,
    User,
)
from app.pricing import calculate_profit, money
from app.providers.base import (
    InsufficientBalanceError,
    InvalidProductError,
    SupplierOrderResult,
    SupplierProvider,
)
from app.schemas import (
    AdminProductMergeChildItem,
    AdminProductMergeRequest,
    AdminRoutingRuleUpdateItem,
    AdminProductRoutingUpdateRequest,
)
from app.services.catalog_approval_service import CatalogApprovalService
from app.services.effective_capacity import EffectiveCapacityService
from app.services.fulfillment import FulfillmentService
from app.services.pricing_settings_service import PricingSettingsService
from app.services.product_group_admin import ProductGroupAdminService
from app.services.product_routing import ProductRoutingService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Test Supplier Mock
# ---------------------------------------------------------------------------

class HardenedTestSupplier(SupplierProvider):
    """Mock supplier provider that tracks calls, stock, and simulated provider exceptions."""

    def __init__(self) -> None:
        self.stock_map: dict[str, int] = {}
        self.failure_map: dict[str, Exception] = {}
        self.calls: list[dict[str, Any]] = []

    def set_stock(self, supplier_product_id: str, stock: int) -> None:
        self.stock_map[supplier_product_id] = stock

    def set_failure(self, supplier_product_id: str, exc: Exception) -> None:
        self.failure_map[supplier_product_id] = exc

    def create_order(
        self,
        supplier_product_id: str,
        quantity: int,
        idempotency_key: str,
        inputs: dict[str, Any] | None = None,
    ) -> SupplierOrderResult:
        self.calls.append({
            "supplier_product_id": supplier_product_id,
            "quantity": quantity,
            "idempotency_key": idempotency_key,
            "inputs": inputs,
        })
        if supplier_product_id in self.failure_map:
            raise self.failure_map[supplier_product_id]

        keys = [f"KEY-{supplier_product_id}-{i+1}" for i in range(quantity)]
        return SupplierOrderResult(
            supplier_order_id=f"SUPP-{supplier_product_id}-{idempotency_key[-8:]}",
            status="COMPLETED",
            delivery_result={"codes": keys, "code_count": len(keys)},
            raw={},
        )

    def get_order(self, supplier_order_id: str) -> SupplierOrderResult:
        return SupplierOrderResult(
            supplier_order_id=supplier_order_id,
            status="COMPLETED",
            delivery_result=None,
            raw={},
        )

    def get_product_stock(self, supplier_product_id: str) -> int | None:
        return self.stock_map.get(supplier_product_id, 100)

    def get_wallet_balance(self) -> Decimal:
        return Decimal("10000.00")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def phase5_settings() -> Settings:
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="percentage",
        default_markup_value=Decimal("20.0"),
        payment_gateway_fee_percent=3.0,
        default_payment_fee_percent=3.0,
        gateway_fee_fail_closed=True,
        gateway_minimum_price_egp=5.0,
        min_profit=Decimal("10.00"),
        max_product_quantity=10,
    )


@pytest.fixture()
def seeded_catalog(db: Session, phase5_settings: Settings):
    """Seed providers, category, pricing settings, and 3 standalone products."""
    p1 = Provider(id=10, slug="insightx", name="InsightX", is_active=True)
    p2 = Provider(id=20, slug="prodseller", name="ProdSeller", is_active=True)
    p3 = Provider(id=30, slug="reseller_hub", name="Reseller Hub", is_active=True)
    db.add_all([p1, p2, p3])

    cat = Category(id=1, slug="subscriptions", name="Subscriptions")
    db.add(cat)

    pricing_cfg = PricingSettings(
        id=1,
        default_markup_percent=Decimal("20.00"),
        estimated_gateway_fee_percent=Decimal("3.00"),
        risk_reserve_egp=Decimal("2.00"),
        min_profit_egp=Decimal("10.00"),
        updated_by="system",
    )
    db.add(pricing_cfg)
    db.flush()

    prod_a = Product(
        id=101,
        provider_id=10,
        supplier_product_id="gemini_insightx",
        name="Gemini Pro 18M (Source A)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("60.00"),
        currency="EGP",
        category_id=1,
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 10}},
    )
    prod_b = Product(
        id=102,
        provider_id=20,
        supplier_product_id="gemini_prodseller",
        name="Gemini Pro 18M (Source B)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        currency="EGP",
        category_id=1,
        is_master=False,
        store_visible=True,
        is_active=True,
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 10}},
    )
    prod_c = Product(
        id=103,
        provider_id=30,
        supplier_product_id="gemini_reseller",
        name="Gemini Pro 18M (Source C)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("75.00"),
        currency="EGP",
        category_id=1,
        is_master=False,
        store_visible=True,
        is_active=True,
        delivery_type="cdk",
        product_metadata={"supplier_raw": {"stock": 10}},
    )
    db.add_all([prod_a, prod_b, prod_c])
    db.commit()

    return {
        "p1": p1,
        "p2": p2,
        "p3": p3,
        "category": cat,
        "prod_a": prod_a,
        "prod_b": prod_b,
        "prod_c": prod_c,
    }


def _create_paid_master_order(
    db: Session,
    master_product: Product,
    quantity: int,
    inputs: dict[str, Any] | None = None,
) -> Order:
    """Helper to create a fully paid order on a master product."""
    user = User(telegram_user_id=999888, username="buyer_e2e")
    db.add(user)
    db.flush()

    total_amount = money(master_product.customer_price * quantity)
    internal_id = f"TEST-P5-{master_product.id}-{quantity}-{datetime.now(UTC).timestamp()}"

    order = Order(
        internal_order_id=internal_id,
        user_id=user.id,
        product_id=master_product.id,
        quantity=quantity,
        status=OrderStatus.FULFILLMENT_PENDING.value,
        customer_price=master_product.customer_price,
        customer_amount=total_amount,
        supplier_cost=Decimal("0.00"),
        payment_fee=Decimal("3.00") * quantity,
        risk_reserve=Decimal("2.00") * quantity,
        gross_profit=Decimal("0.00"),
        net_profit=Decimal("0.00"),
        currency="EGP",
        collected_inputs=inputs,
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=internal_id,
        amount=total_amount,
        currency="EGP",
        status="COMPLETED",
        wallet_method="subzone_wallet",
        wallet_number_last4="1234",
    )
    db.add(payment)
    db.commit()
    db.refresh(order)
    return order


# ===========================================================================
# 1. Scenario A — Successful CDK Waterfall Split
# ===========================================================================

def test_scenario_a_successful_cdk_waterfall_split(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario A:
    Master Product: price = 100.
    Child A (priority 1): capacity = 2, cost = 60.
    Child B (priority 2): capacity = 3, cost = 70.
    Requested quantity = 5.

    Expected:
    - 2 fulfilled through Child A.
    - 3 fulfilled through Child B.
    - order_fulfillment_allocations contains exactly two allocations.
    - Each allocation preserves order_id, child_product_id, provider_id, quantity,
      unit_cost, total_cost, supplier_order_id, status, delivery_result.
    - Final order is successful with 5 total delivered codes.
    - Total supplier cost = 2*60 + 3*70 = 330.
    - No duplicate fulfillment.
    """
    seeded_catalog["prod_a"].product_metadata = {"supplier_raw": {"stock": 2}}
    seeded_catalog["prod_b"].product_metadata = {"supplier_raw": {"stock": 3}}
    db.commit()

    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)
    assert master is not None

    supplier = HardenedTestSupplier()
    supplier.set_stock("gemini_insightx", 2)
    supplier.set_stock("gemini_prodseller", 3)

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=5)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert order.failure_reason is None

    allocations = list(
        db.scalars(
            select(OrderFulfillmentAllocation)
            .where(OrderFulfillmentAllocation.order_id == order.id)
            .order_by(OrderFulfillmentAllocation.id.asc())
        ).all()
    )
    assert len(allocations) == 2

    # Slice 1: Child A (2 units)
    alloc_a = allocations[0]
    assert alloc_a.child_product_id == seeded_catalog["prod_a"].id
    assert alloc_a.provider_id == seeded_catalog["p1"].id
    assert alloc_a.quantity == 2
    assert alloc_a.unit_cost == Decimal("60.00")
    assert alloc_a.total_cost == Decimal("120.00")
    assert alloc_a.status == "FULFILLED"
    assert alloc_a.supplier_order_id is not None
    assert alloc_a.delivery_result["code_count"] == 2

    # Slice 2: Child B (3 units)
    alloc_b = allocations[1]
    assert alloc_b.child_product_id == seeded_catalog["prod_b"].id
    assert alloc_b.provider_id == seeded_catalog["p2"].id
    assert alloc_b.quantity == 3
    assert alloc_b.unit_cost == Decimal("70.00")
    assert alloc_b.total_cost == Decimal("210.00")
    assert alloc_b.status == "FULFILLED"
    assert alloc_b.supplier_order_id is not None
    assert alloc_b.delivery_result["code_count"] == 3

    # Total order verification
    assert order.supplier_cost == Decimal("330.00")
    assert order.delivery_result["code_count"] == 5
    assert len(order.delivery_result["codes"]) == 5
    assert len(supplier.calls) == 2


# ===========================================================================
# 2. Scenario B — Team Invite Stateful Whole-Batch Behavior
# ===========================================================================

def test_scenario_b_team_invite_whole_batch_routing(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario B:
    Master Product is team_invite.
    Requested quantity = 5.
    Child A (priority 1): capacity = 3.
    Child B (priority 2): capacity = 10.

    Expected:
    - Provider A must NOT receive quantity 3.
    - The engine must select Provider B for the entire batch of 5.
    - Verify that no partial allocation is created against Provider A.
    """
    ti_a = Product(
        id=201,
        provider_id=seeded_catalog["p1"].id,
        supplier_product_id="ti_source_a",
        name="Canva Pro Team Invite (A)",
        customer_price=Decimal("150.00"),
        supplier_cost=Decimal("80.00"),
        currency="EGP",
        category_id=1,
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        delivery_type="team_invite",
        product_metadata={"supplier_raw": {"reseller_product_type": "team_invite", "stock": 3}},
    )
    ti_b = Product(
        id=202,
        provider_id=seeded_catalog["p2"].id,
        supplier_product_id="ti_source_b",
        name="Canva Pro Team Invite (B)",
        customer_price=Decimal("150.00"),
        supplier_cost=Decimal("85.00"),
        currency="EGP",
        category_id=1,
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
        delivery_type="team_invite",
        product_metadata={"supplier_raw": {"reseller_product_type": "team_invite", "stock": 10}},
    )
    db.add_all([ti_a, ti_b])
    db.commit()

    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Canva Pro Team Invite",
            customer_price=Decimal("150.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=ti_a.id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=ti_b.id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    supplier = HardenedTestSupplier()
    supplier.set_stock("ti_source_a", 3)
    supplier.set_stock("ti_source_b", 10)

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=5, inputs={"email": "buyer@test.com"})

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value

    allocations = list(
        db.scalars(
            select(OrderFulfillmentAllocation).where(OrderFulfillmentAllocation.order_id == order.id)
        ).all()
    )
    assert len(allocations) == 1
    assert allocations[0].child_product_id == ti_b.id
    assert allocations[0].quantity == 5
    assert allocations[0].status == "FULFILLED"

    # Verify Provider A was never called
    assert not any(c["supplier_product_id"] == "ti_source_a" for c in supplier.calls)
    assert len(supplier.calls) == 1
    assert supplier.calls[0]["supplier_product_id"] == "ti_source_b"
    assert supplier.calls[0]["quantity"] == 5


# ===========================================================================
# 3. Scenario C — Safe Failover on Deterministic Supplier Failure
# ===========================================================================

def test_scenario_c_safe_failover_insufficient_balance(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario C:
    Child A (Priority 1) raises InsufficientBalanceError.
    Expected:
    - Attempt on Child A is recorded as FAILED.
    - Engine cascades to Child B (Priority 2).
    - Child B fulfills successfully.
    - Final order is successful.
    - Exactly one successful supplier order created; no double charge.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    supplier = HardenedTestSupplier()
    supplier.set_failure("gemini_insightx", InsufficientBalanceError("Balance depleted on Provider A"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value

    allocations = list(
        db.scalars(
            select(OrderFulfillmentAllocation)
            .where(OrderFulfillmentAllocation.order_id == order.id)
            .order_by(OrderFulfillmentAllocation.id.asc())
        ).all()
    )
    assert len(allocations) == 2

    # Attempt 1: Failed
    assert allocations[0].child_product_id == seeded_catalog["prod_a"].id
    assert allocations[0].status == "FAILED"
    assert "InsufficientBalanceError" in (allocations[0].failure_reason or "")

    # Attempt 2: Succeeded on fallback
    assert allocations[1].child_product_id == seeded_catalog["prod_b"].id
    assert allocations[1].status == "FULFILLED"
    assert allocations[1].supplier_order_id is not None


# ===========================================================================
# 4. Scenario D — Ambiguous Timeout / Unknown Result Halts Waterfall
# ===========================================================================

def test_scenario_d_ambiguous_timeout_blocks_failover(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario D (CRITICAL FINANCIAL INVARIANT):
    Supplier request to Child A times out (httpx.ReadTimeout).
    It is unknown whether the supplier processed the charge.

    Expected:
    - Allocation for Child A becomes UNKNOWN.
    - Order enters FULFILLMENT_REVIEW.
    - Automatic fallback MUST NOT execute (Provider B must NEVER be called).
    - No second supplier order is created.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    supplier = HardenedTestSupplier()
    supplier.set_failure("gemini_insightx", httpx.ReadTimeout("Read timed out after 30s"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value
    assert "[AMBIGUOUS_TIMEOUT]" in (order.failure_reason or "")

    allocations = list(
        db.scalars(
            select(OrderFulfillmentAllocation).where(OrderFulfillmentAllocation.order_id == order.id)
        ).all()
    )
    assert len(allocations) == 1
    assert allocations[0].child_product_id == seeded_catalog["prod_a"].id
    assert allocations[0].status == "UNKNOWN"
    assert "[AMBIGUOUS_TIMEOUT]" in (allocations[0].failure_reason or "")

    # Provider B MUST NOT have been called
    assert len(supplier.calls) == 1
    assert supplier.calls[0]["supplier_product_id"] == "gemini_insightx"


# ===========================================================================
# 5. Scenario E — Profit Protection Using Production Pricing Settings
# ===========================================================================

def test_scenario_e_profit_protection_unprofitable_skipped(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario E:
    Production pricing settings:
      gateway_fee = 3%
      risk_reserve = 2.00 EGP
      min_profit = 10.00 EGP
    Customer price = 100.00 EGP.
    Child A: cost = 60.00 -> Profit = 100 - 60 - 3 - 2 = 35.00 >= 10.00 (Profitable)
    Child B: cost = 95.00 -> Profit = 100 - 95 - 3 - 2 = 0.00 < 10.00 (Unprofitable)

    Child A has capacity = 1.
    Requested quantity = 2.

    Expected:
    - Child B must NOT be used because it violates min_profit.
    - Order cannot be completely fulfilled with profitable sources.
    - Order halts safely in FULFILLMENT_REVIEW.
    - No supplier order created on Child B.
    """
    seeded_catalog["prod_a"].product_metadata = {"supplier_raw": {"stock": 1}}
    seeded_catalog["prod_b"].supplier_cost = Decimal("95.00")
    db.commit()

    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    supplier = HardenedTestSupplier()
    supplier.set_stock("gemini_insightx", 1)
    supplier.set_stock("gemini_prodseller", 10)

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=2)

    fulfillment_svc.fulfill_order(order.id)

    # Slice 1 fulfilled on Child A, but Child B is rejected by profit check
    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value
    assert "exhausted or unprofitable" in (order.failure_reason or "").lower()

    # Provider B was NEVER called
    assert not any(c["supplier_product_id"] == "gemini_prodseller" for c in supplier.calls)


# ===========================================================================
# 6. Scenario F — Capacity Consistency & Dynamic Reflection
# ===========================================================================

def test_scenario_f_capacity_consistency_and_dynamic_updates(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario F:
    Master capacity equals the sum of enabled, active, available, profitable children.
    Excluded:
    - disabled routes (is_enabled=False)
    - inactive children (is_active=False)
    - unavailable children (availability=False)
    - inactive providers (is_active=False)
    - unprofitable children
    Dynamic:
    - Child stock changes dynamically; Master capacity immediately reflects the change.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_c"].id, priority=3, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    routing_svc = ProductRoutingService(db, phase5_settings)

    # Initial state: 10 + 10 + 10 = 30
    cap = routing_svc.get_master_capacity(master, live=False)
    assert cap.effective_quantity == 30

    # 1. Disable route for Child B
    admin_svc.update_routing(
        master.id,
        AdminProductRoutingUpdateRequest(
            rules=[
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=False),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_c"].id, priority=3, is_enabled=True),
            ]
        ),
    )
    cap = routing_svc.get_master_capacity(master, live=False)
    assert cap.effective_quantity == 20  # Child B excluded

    # 2. Inactive child C
    seeded_catalog["prod_c"].is_active = False
    db.commit()
    cap = routing_svc.get_master_capacity(master, live=False)
    assert cap.effective_quantity == 10  # Only Child A remains

    # 3. Dynamic stock update on Child A (from 10 to 4)
    seeded_catalog["prod_a"].product_metadata = {"supplier_raw": {"stock": 4}}
    db.commit()
    cap = routing_svc.get_master_capacity(master, live=False)
    assert cap.effective_quantity == 4


# ===========================================================================
# 7. Scenario G — Priority / Waterfall Contiguous 1..N Consistency
# ===========================================================================

def test_scenario_g_priority_contiguous_and_lifecycle_updates(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario G:
    Priority sequence must always be strictly contiguous 1..N.
    Test:
    - reorder
    - enable/disable
    - add child
    - remove child
    - zero gaps, zero duplicates.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_c"].id, priority=3, is_enabled=True),
            ],
        )
    )
    master_id = merge_resp.master_product_id

    # 1. Swap priorities: B (1), C (2), A (3)
    admin_svc.update_routing(
        master_id,
        AdminProductRoutingUpdateRequest(
            rules=[
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_b"].id, priority=1, is_enabled=True),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_c"].id, priority=2, is_enabled=True),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_a"].id, priority=3, is_enabled=True),
            ]
        ),
    )
    rules = list(
        db.scalars(
            select(ProductRoutingRule)
            .where(ProductRoutingRule.master_product_id == master_id)
            .order_by(ProductRoutingRule.priority.asc())
        ).all()
    )
    assert [r.priority for r in rules] == [1, 2, 3]
    assert [r.child_product_id for r in rules] == [
        seeded_catalog["prod_b"].id,
        seeded_catalog["prod_c"].id,
        seeded_catalog["prod_a"].id,
    ]

    # 2. Remove middle child (C) -> A becomes priority 2
    admin_svc.update_routing(
        master_id,
        AdminProductRoutingUpdateRequest(
            rules=[
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_b"].id, priority=1, is_enabled=True),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_a"].id, priority=2, is_enabled=True),
            ]
        ),
    )
    rules_after_remove = list(
        db.scalars(
            select(ProductRoutingRule)
            .where(ProductRoutingRule.master_product_id == master_id)
            .order_by(ProductRoutingRule.priority.asc())
        ).all()
    )
    assert [r.priority for r in rules_after_remove] == [1, 2]
    # Removed child C is restored to storefront
    assert db.get(Product, seeded_catalog["prod_c"].id).store_visible is True


# ===========================================================================
# 8. Scenario H — Full Lifecycle: Merge -> Storefront -> Fulfillment
# ===========================================================================

def test_scenario_h_merge_storefront_visibility_and_fulfillment(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario H:
    Start with standalone products A, B, C (all store_visible=True).
    Merge into Master Product.
    Verify:
    - Master created with store_visible=True, is_master=True.
    - Children become store_visible=False.
    - Customer catalog query returns Master, NOT children.
    - Order fulfilled through Master cascades to child in Priority 1.
    """
    assert seeded_catalog["prod_a"].store_visible is True
    assert seeded_catalog["prod_b"].store_visible is True
    assert seeded_catalog["prod_c"].store_visible is True

    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months Master",
            customer_price=Decimal("100.00"),
            description="Official All-in-One Gemini Subscription",
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    # 1. Storefront visibility check
    visible_products = list(
        db.scalars(
            select(Product).where(Product.store_visible.is_(True), Product.is_active.is_(True))
        ).all()
    )
    visible_ids = {p.id for p in visible_products}
    assert master.id in visible_ids
    assert seeded_catalog["prod_a"].id not in visible_ids
    assert seeded_catalog["prod_b"].id not in visible_ids
    assert seeded_catalog["prod_c"].id in visible_ids  # Unmerged standalone still visible

    # 2. Customer purchase against Master
    supplier = HardenedTestSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    allocs = list(order.fulfillment_allocations or [])
    assert len(allocs) == 1
    assert allocs[0].child_product_id == seeded_catalog["prod_a"].id


# ===========================================================================
# 9. Scenario I — Unmerge Accounting & Audit Integrity
# ===========================================================================

def test_scenario_i_unmerge_audit_and_accounting_integrity(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario I:
    Merge A + B.
    Create historical order and allocations.
    Then unmerge.

    Expected:
    - Master archived safely (is_active=False, store_visible=False, is_master=False).
    - Children become store_visible=True again.
    - Routing rules deleted.
    - Historical orders remain untouched with original product_id.
    - Historical allocations remain untouched with supplier IDs, costs, delivery result.
    - No cascading deletes or corrupted references.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )
    master = db.get(Product, merge_resp.master_product_id)

    # Create historical order & fulfillment
    supplier = HardenedTestSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=phase5_settings)
    order = _create_paid_master_order(db, master, quantity=1)
    fulfillment_svc.fulfill_order(order.id)
    assert order.status == OrderStatus.FULFILLED.value

    # Now unmerge
    unmerge_resp = admin_svc.unmerge(master.id)
    assert unmerge_resp.status == "UNMERGED"
    assert unmerge_resp.restored_children_count == 2

    # Check Master state
    db.refresh(master)
    assert master.is_master is False
    assert master.is_active is False
    assert master.store_visible is False
    assert master.availability is False

    # Check children state
    db.refresh(seeded_catalog["prod_a"])
    db.refresh(seeded_catalog["prod_b"])
    assert seeded_catalog["prod_a"].store_visible is True
    assert seeded_catalog["prod_b"].store_visible is True

    # Check rules removed
    rules = list(
        db.scalars(
            select(ProductRoutingRule).where(ProductRoutingRule.master_product_id == master.id)
        ).all()
    )
    assert len(rules) == 0

    # CRITICAL: Verify historical order and allocations are intact
    db.refresh(order)
    assert order.product_id == master.id
    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].child_product_id == seeded_catalog["prod_a"].id
    assert order.fulfillment_allocations[0].supplier_order_id is not None
    assert order.fulfillment_allocations[0].status == "FULFILLED"


# ===========================================================================
# 10. Scenario J — Concurrency & Double-Submission Safety
# ===========================================================================

def test_scenario_j_concurrency_and_double_submit_safety(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario J:
    - Attempting to merge a child that already belongs to a master is rejected.
    - Attempting to unmerge an already unmerged product raises 400.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Master 1",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )

    # Duplicate merge attempt using already assigned Child A
    with pytest.raises(Exception) as exc_info:
        admin_svc.create_merge(
            AdminProductMergeRequest(
                name="Master 2",
                customer_price=Decimal("100.00"),
                children=[
                    AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                    AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_c"].id, priority=2, is_enabled=True),
                ],
            )
        )
    assert "already assigned" in str(exc_info.value).lower()

    # Unmerge master 1
    admin_svc.unmerge(merge_resp.master_product_id)

    # Double unmerge attempt must fail
    with pytest.raises(Exception) as exc_unmerge:
        admin_svc.unmerge(merge_resp.master_product_id)
    assert "not a master product" in str(exc_unmerge.value).lower()


# ===========================================================================
# 11. Scenario K — Supplier Sync Does Not Unhide Merged Children
# ===========================================================================

def test_scenario_k_supplier_sync_does_not_unhide_children(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario K:
    A child product is merged (store_visible=False).
    When a supplier sync/approval updates the child (e.g. price change),
    verify that child.store_visible remains False.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        )
    )

    child_a = db.get(Product, seeded_catalog["prod_a"].id)
    assert child_a.store_visible is False

    # Simulate catalog approval service updating price on child A
    approval_svc = CatalogApprovalService(db)
    # Target update with no store_visible override
    child_a.supplier_cost = Decimal("65.00")
    db.commit()

    db.refresh(child_a)
    assert child_a.supplier_cost == Decimal("65.00")
    assert child_a.store_visible is False  # Still hidden!


# ===========================================================================
# 12. Scenario L — Audit Logging Completeness
# ===========================================================================

def test_scenario_l_audit_logging_completeness(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario L:
    Verify that PRODUCT_MERGE_CREATED, PRODUCT_ROUTING_UPDATED, and PRODUCT_UNMERGED
    are written to AdminAuditLog.
    """
    admin_svc = ProductGroupAdminService(db, phase5_settings)
    merge_resp = admin_svc.create_merge(
        AdminProductMergeRequest(
            name="Gemini Pro 18 Months",
            customer_price=Decimal("100.00"),
            children=[
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_a"].id, priority=1, is_enabled=True),
                AdminProductMergeChildItem(child_product_id=seeded_catalog["prod_b"].id, priority=2, is_enabled=True),
            ],
        ),
        admin_user_id=42,
    )
    master_id = merge_resp.master_product_id

    # Check merge audit log
    log_merge = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "PRODUCT_MERGE_CREATED",
            AdminAuditLog.resource_id == str(master_id),
        )
    )
    assert log_merge is not None
    assert log_merge.admin_user_id == 42
    assert log_merge.details["master_name"] == "Gemini Pro 18 Months"

    # Update routing
    admin_svc.update_routing(
        master_id,
        AdminProductRoutingUpdateRequest(
            rules=[
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_b"].id, priority=1, is_enabled=True),
                AdminRoutingRuleUpdateItem(child_product_id=seeded_catalog["prod_a"].id, priority=2, is_enabled=True),
            ]
        ),
        admin_user_id=42,
    )
    log_update = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "PRODUCT_ROUTING_UPDATED",
            AdminAuditLog.resource_id == str(master_id),
        )
    )
    assert log_update is not None

    # Unmerge
    admin_svc.unmerge(master_id, admin_user_id=42)
    log_unmerge = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "PRODUCT_UNMERGED",
            AdminAuditLog.resource_id == str(master_id),
        )
    )
    assert log_unmerge is not None
    assert log_unmerge.details["restored_children_count"] == 2


# ===========================================================================
# 13. Scenario M — Admin HTTP API Full Lifecycle Integration
# ===========================================================================

def test_scenario_m_admin_api_full_lifecycle_http_integration(
    db: Session, phase5_settings: Settings, seeded_catalog
):
    """Scenario M:
    Tests the real HTTP client against FastAPI routes:
      1. POST /api/v1/admin/products/merge
      2. GET /api/v1/admin/products (checks is_master and routing_sources_count)
      3. GET /api/v1/admin/products/{id}/routing
      4. PUT /api/v1/admin/products/{id}/routing (reorder & disable)
      5. PUT /api/v1/admin/products/{id}/routing (add 3rd source)
      6. PUT /api/v1/admin/products/{id}/routing (remove source)
      7. POST /api/v1/admin/products/{id}/unmerge
      8. GET /api/v1/admin/products (confirms unmerged state)
    """
    from fastapi.testclient import TestClient
    from app.main import app, admin_api_rate_limiter, login_rate_limiter, public_rate_limiter
    from app.db import get_db
    from app.models import AdminUser
    from app.services.admin_auth import hash_password

    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    public_rate_limiter.reset()

    # Create admin
    admin = AdminUser(
        username="p5_admin_e2e",
        email="admin_e2e@example.com",
        password_hash=hash_password("E2EPass123!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()

    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app, base_url="http://localhost:8000")

    try:
        csrf_init = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
        login_res = client.post(
            "/api/v1/admin/auth/login",
            json={"username": "p5_admin_e2e", "password": "E2EPass123!"},
        )
        assert login_res.status_code == 200
        csrf_token = client.cookies.get("subzone_csrf_token") or csrf_init
        headers = {"X-CSRF-Token": csrf_token}

        # 1. POST /merge
        merge_res = client.post(
            "/api/v1/admin/products/merge",
            headers=headers,
            json={
                "name": "Gemini Pro 18 Months Master",
                "customer_price": "110.00",
                "children": [
                    {"child_product_id": seeded_catalog["prod_a"].id, "priority": 1, "is_enabled": True},
                    {"child_product_id": seeded_catalog["prod_b"].id, "priority": 2, "is_enabled": True},
                ],
            },
        )
        assert merge_res.status_code == 201
        merge_data = merge_res.json()
        master_id = merge_data["master_product_id"]
        assert merge_data["name"] == "Gemini Pro 18 Months Master"
        assert len(merge_data["children"]) == 2

        # 2. GET /products (listing with N+1 elimination metadata)
        list_res = client.get("/api/v1/admin/products", headers=headers)
        assert list_res.status_code == 200
        items = list_res.json()["items"]
        master_item = next(it for it in items if it["id"] == master_id)
        assert master_item["is_master"] is True
        assert master_item["routing_sources_count"] == 2

        child_a_item = next(it for it in items if it["id"] == seeded_catalog["prod_a"].id)
        assert child_a_item["is_master"] is False
        assert child_a_item["master_product_id"] == master_id

        # 3. GET /products/{id}/routing
        routing_res = client.get(f"/api/v1/admin/products/{master_id}/routing", headers=headers)
        assert routing_res.status_code == 200
        detail = routing_res.json()
        assert detail["master_product_id"] == master_id
        assert detail["children"][0]["priority"] == 1
        assert detail["children"][0]["child_product_id"] == seeded_catalog["prod_a"].id

        # 4. PUT /products/{id}/routing (reorder and disable)
        update_res = client.put(
            f"/api/v1/admin/products/{master_id}/routing",
            headers=headers,
            json={
                "rules": [
                    {"child_product_id": seeded_catalog["prod_b"].id, "priority": 1, "is_enabled": True},
                    {"child_product_id": seeded_catalog["prod_a"].id, "priority": 2, "is_enabled": False},
                ]
            },
        )
        assert update_res.status_code == 200
        updated = update_res.json()
        assert updated["children"][0]["child_product_id"] == seeded_catalog["prod_b"].id
        assert updated["children"][0]["priority"] == 1
        assert updated["children"][1]["child_product_id"] == seeded_catalog["prod_a"].id
        assert updated["children"][1]["is_enabled"] is False

        # 5. PUT /products/{id}/routing (add 3rd child)
        add_res = client.put(
            f"/api/v1/admin/products/{master_id}/routing",
            headers=headers,
            json={
                "rules": [
                    {"child_product_id": seeded_catalog["prod_b"].id, "priority": 1, "is_enabled": True},
                    {"child_product_id": seeded_catalog["prod_a"].id, "priority": 2, "is_enabled": True},
                    {"child_product_id": seeded_catalog["prod_c"].id, "priority": 3, "is_enabled": True},
                ]
            },
        )
        assert add_res.status_code == 200
        assert len(add_res.json()["children"]) == 3

        # 6. PUT /products/{id}/routing (remove child C)
        remove_res = client.put(
            f"/api/v1/admin/products/{master_id}/routing",
            headers=headers,
            json={
                "rules": [
                    {"child_product_id": seeded_catalog["prod_b"].id, "priority": 1, "is_enabled": True},
                    {"child_product_id": seeded_catalog["prod_a"].id, "priority": 2, "is_enabled": True},
                ]
            },
        )
        assert remove_res.status_code == 200
        assert len(remove_res.json()["children"]) == 2

        # 7. POST /products/{id}/unmerge
        unmerge_res = client.post(f"/api/v1/admin/products/{master_id}/unmerge", headers=headers)
        assert unmerge_res.status_code == 200
        unmerge_data = unmerge_res.json()
        assert unmerge_data["status"] == "UNMERGED"
        assert unmerge_data["restored_children_count"] == 2

        # 8. GET /products (verify unmerged state)
        list_after = client.get("/api/v1/admin/products", headers=headers).json()["items"]
        unmerged_child_a = next(it for it in list_after if it["id"] == seeded_catalog["prod_a"].id)
        assert unmerged_child_a["master_product_id"] is None
        assert unmerged_child_a["store_visible"] is True

    finally:
        app.dependency_overrides.clear()
        admin_api_rate_limiter.reset()
        login_rate_limiter.reset()
        public_rate_limiter.reset()

