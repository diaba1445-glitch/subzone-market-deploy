"""Phase 2: Comprehensive Test Suite for Capacity Aggregation & Waterfall Routing Engine.

Covers all 32 required scenarios:
  1-6:   Capacity Aggregation (Single, Multiple, Sum, Disabled, Zero-stock, Exhausted)
  7-10:  Routing Selection (Priority 1, Priority 2, Priority 3, Disabled Provider)
  11-13: Profitability (Profitable selected, Unprofitable skipped, All unprofitable fails safe)
  14-17: CDK Split Fulfillment (Full P1, 2-way split, 3-way split, Quantity exact sum)
  18-19: Team Invite Strategy (Partial capacity does not split, Whole batch threshold routed)
  20-23: Supplier Failure (Insufficient balance failover, Out-of-stock failover, Rejection, All fail review)
  24-25: Timeout Safety (Ambiguous timeout blocks failover, Safe failure permits failover)
  26-29: Audit Trail (Successful record, Failed record, Split records, Supplier order IDs preserved)
  30:    Backward Compatibility (Standalone is_master=False follows old path)
  31-32: Concurrency & Idempotency (Capacity bounds, Retry does not re-purchase)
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
    Category,
    CheckoutSession,
    Order,
    OrderFulfillmentAllocation,
    Payment,
    Product,
    ProductRoutingRule,
    Provider,
    User,
)
from app.providers.base import (
    InsufficientBalanceError,
    InvalidProductError,
    SupplierOrderResult,
    SupplierProvider,
)
from app.services.effective_capacity import EffectiveCapacityService
from app.services.fulfillment import FulfillmentService
from app.services.orders import CheckoutError, OrderService
from app.services.product_routing import ProductRoutingService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Test Fixtures & Fakes
# ---------------------------------------------------------------------------

class FakeMultiSupplier(SupplierProvider):
    """Mock supplier provider capable of simulating multi-provider behaviors."""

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

        # Generate fake keys
        keys = [f"KEY-{supplier_product_id}-{i+1}" for i in range(quantity)]
        return SupplierOrderResult(
            supplier_order_id=f"SUPP-{supplier_product_id}-{idempotency_key[:8]}",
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


@pytest.fixture()
def test_settings() -> Settings:
    return Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type="percentage",
        default_markup_value=Decimal("20.0"),
        payment_gateway_fee_percent=3.0,
        default_payment_fee_percent=3.0,
        gateway_fee_fail_closed=True,
        gateway_minimum_price_egp=5.0,
        min_profit=10.0,
        max_product_quantity=10,
    )


@pytest.fixture()
def routing_setup(db: Session, test_settings: Settings):
    """Seed providers, master product, and 3 child products."""
    p1 = Provider(id=1, slug="insightx", name="InsightX", is_active=True)
    p2 = Provider(id=2, slug="prodseller", name="ProdSeller", is_active=True)
    p3 = Provider(id=3, slug="reseller", name="Reseller", is_active=True)
    db.add_all([p1, p2, p3])
    db.flush()

    master = Product(
        id=500,
        provider_id=1,
        supplier_product_id="master_gemini_18m",
        name="Gemini Pro 18 Months",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        is_master=True,
        store_visible=True,
        is_active=True,
        availability=True,
    )

    child1 = Product(
        id=501,
        provider_id=1,
        supplier_product_id="gemini_v1",
        name="Gemini Pro 18 Months (V1)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        product_metadata={"supplier_raw": {"stock": 12}},
        is_master=False,
        store_visible=False,
        is_active=True,
        availability=True,
    )

    child2 = Product(
        id=502,
        provider_id=2,
        supplier_product_id="gemini_v2",
        name="Gemini Pro 18 Months (V2)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("75.00"),
        product_metadata={"supplier_raw": {"stock": 3}},
        is_master=False,
        store_visible=False,
        is_active=True,
        availability=True,
    )

    child3 = Product(
        id=503,
        provider_id=3,
        supplier_product_id="gemini_v3",
        name="Gemini Pro 18 Months (V3)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("80.00"),
        product_metadata={"supplier_raw": {"stock": 5}},
        is_master=False,
        store_visible=False,
        is_active=True,
        availability=True,
    )

    db.add_all([master, child1, child2, child3])
    db.commit()

    # Routing rules: Priority 1 = child1, Priority 2 = child2, Priority 3 = child3
    r1 = ProductRoutingRule(master_product_id=500, child_product_id=501, priority=1, is_enabled=True)
    r2 = ProductRoutingRule(master_product_id=500, child_product_id=502, priority=2, is_enabled=True)
    r3 = ProductRoutingRule(master_product_id=500, child_product_id=503, priority=3, is_enabled=True)
    db.add_all([r1, r2, r3])
    db.commit()

    user = User(id=99, telegram_user_id=999888)
    db.add(user)
    db.commit()

    return {
        "master": master,
        "child1": child1,
        "child2": child2,
        "child3": child3,
        "rule1": r1,
        "rule2": r2,
        "rule3": r3,
        "user": user,
    }


def _create_paid_order(db: Session, product: Product, quantity: int = 1, user_id: int = 99) -> Order:
    total_amount = Decimal("100.00") * quantity
    order = Order(
        internal_order_id=f"TEST-ROUTING-{datetime.now(UTC).timestamp()}",
        user_id=user_id,
        product_id=product.id,
        quantity=quantity,
        status=OrderStatus.FULFILLMENT_PENDING.value,
        customer_price=Decimal("100.00"),
        customer_amount=total_amount,
        supplier_cost=product.supplier_cost * quantity,
        payment_fee=Decimal("3.00") * quantity,
        risk_reserve=Decimal("2.00") * quantity,
        gross_profit=Decimal("25.00") * quantity,
        net_profit=Decimal("20.00") * quantity,
        currency="EGP",
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=order.internal_order_id,
        status="COMPLETED",
        amount=total_amount,
        currency="EGP",
        wallet_method="subzone_wallet",
        wallet_number_last4="1234",
    )
    db.add(payment)
    db.commit()
    return order


# ===========================================================================
# 1-6: Capacity Aggregation Tests
# ===========================================================================

def test_1_master_with_one_child_capacity(db: Session, test_settings: Settings, routing_setup):
    """Scenario 1: Master with one child reflects that child's capacity."""
    # Disable rules 2 and 3
    routing_setup["rule2"].is_enabled = False
    routing_setup["rule3"].is_enabled = False
    db.commit()

    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"], quantity=1)

    assert cap.effective_quantity == 12
    assert cap.is_purchasable is True


def test_2_master_with_multiple_children_capacity(db: Session, test_settings: Settings, routing_setup):
    """Scenario 2: Master with multiple children reflects their aggregate capacity."""
    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"], quantity=1)

    # 12 + 3 + 5 = 20
    assert cap.effective_quantity == 20
    assert cap.is_purchasable is True


def test_3_aggregate_capacity_sum(db: Session, test_settings: Settings, routing_setup):
    """Scenario 3: Aggregate capacity matches exact sum of enabled child stock."""
    # Modify child stock in metadata
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 4}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 6}}
    routing_setup["child3"].product_metadata = {"supplier_raw": {"stock": 1}}
    db.commit()

    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"])
    assert cap.effective_quantity == 11


def test_4_disabled_child_ignored_in_capacity(db: Session, test_settings: Settings, routing_setup):
    """Scenario 4: Disabled child rule is excluded from aggregate capacity."""
    routing_setup["rule2"].is_enabled = False  # 3 units disabled
    db.commit()

    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"])
    # 12 + 5 = 17 (3 ignored)
    assert cap.effective_quantity == 17


def test_5_zero_stock_child_skipped_in_capacity(db: Session, test_settings: Settings, routing_setup):
    """Scenario 5: Zero-stock child contributes 0 to aggregate capacity without error."""
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 0}}
    db.commit()

    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"])
    assert cap.effective_quantity == 17  # 12 + 0 + 5


def test_6_all_children_exhausted_capacity(db: Session, test_settings: Settings, routing_setup):
    """Scenario 6: When all children have zero stock, master has 0 capacity and is_purchasable=False."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 0}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 0}}
    routing_setup["child3"].product_metadata = {"supplier_raw": {"stock": 0}}
    db.commit()

    routing_svc = ProductRoutingService(db, test_settings)
    cap = routing_svc.get_master_capacity(routing_setup["master"])
    assert cap.effective_quantity == 0
    assert cap.is_purchasable is False


# ===========================================================================
# 7-10: Routing Candidate Selection Tests
# ===========================================================================

def test_7_priority_1_selected_first(db: Session, test_settings: Settings, routing_setup):
    """Scenario 7: Priority 1 is selected first when available."""
    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].child_product_id == 501  # Priority 1
    assert supplier.calls[0]["supplier_product_id"] == "gemini_v1"


def test_8_priority_2_selected_after_priority_1_unavailable(db: Session, test_settings: Settings, routing_setup):
    """Scenario 8: Priority 2 is selected when Priority 1 has 0 stock."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 0}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert order.fulfillment_allocations[0].child_product_id == 502  # Priority 2
    assert supplier.calls[0]["supplier_product_id"] == "gemini_v2"


def test_9_priority_3_selected_when_1_and_2_fail(db: Session, test_settings: Settings, routing_setup):
    """Scenario 9: Priority 3 selected after 1 and 2 fail or have 0 stock."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 0}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 0}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert order.fulfillment_allocations[0].child_product_id == 503  # Priority 3
    assert supplier.calls[0]["supplier_product_id"] == "gemini_v3"


def test_10_disabled_provider_skipped(db: Session, test_settings: Settings, routing_setup):
    """Scenario 10: Child whose provider is disabled is skipped in routing."""
    p1 = db.get(Provider, 1)
    p1.is_active = False
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    # Provider 1 was disabled, so routed to Provider 2 (Child 2)
    assert order.fulfillment_allocations[0].child_product_id == 502


# ===========================================================================
# 11-13: Profitability Protection Tests
# ===========================================================================

def test_11_profitable_child_selected(db: Session, test_settings: Settings, routing_setup):
    """Scenario 11: Child with valid profit margin is accepted."""
    routing_svc = ProductRoutingService(db, test_settings)
    assert routing_svc.is_candidate_profitable(routing_setup["master"], routing_setup["child1"], 1) is True


def test_12_unprofitable_child_skipped(db: Session, test_settings: Settings, routing_setup):
    """Scenario 12: High-cost child that violates min_profit is skipped during routing."""
    # Child 1 costs 95.00 EGP (Customer price 100.00, gateway fee 3.00, risk reserve 2.00 -> profit = 0 < min_profit 10.00)
    routing_setup["child1"].supplier_cost = Decimal("95.00")
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    # Child 1 skipped due to profit protection; Child 2 selected
    assert order.status == OrderStatus.FULFILLED.value
    assert order.fulfillment_allocations[0].child_product_id == 502


def test_13_all_children_unprofitable_fails_safe(db: Session, test_settings: Settings, routing_setup):
    """Scenario 13: When all candidates violate min_profit, order halts in FULFILLMENT_REVIEW."""
    routing_setup["child1"].supplier_cost = Decimal("95.00")
    routing_setup["child2"].supplier_cost = Decimal("95.00")
    routing_setup["child3"].supplier_cost = Decimal("95.00")
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value
    assert "No active supplier routing candidates found" in (order.failure_reason or "") or "exhausted" in (order.failure_reason or "")


# ===========================================================================
# 14-17: CDK Split Fulfillment Tests (Strategy A)
# ===========================================================================

def test_14_cdk_full_quantity_in_priority_1(db: Session, test_settings: Settings, routing_setup):
    """Scenario 14: Requested quantity fully available in Priority 1 allocates single slice."""
    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=5)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].quantity == 5
    assert order.fulfillment_allocations[0].child_product_id == 501


def test_15_cdk_two_way_split(db: Session, test_settings: Settings, routing_setup):
    """Scenario 15: Quantity split between Priority 1 (2 units) and Priority 2 (3 units)."""
    # Child 1 only has 2 units; Child 2 has 3 units
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 2}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=5)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 2
    assert order.fulfillment_allocations[0].quantity == 2
    assert order.fulfillment_allocations[0].child_product_id == 501
    assert order.fulfillment_allocations[1].quantity == 3
    assert order.fulfillment_allocations[1].child_product_id == 502

    # Combined codes delivered
    assert order.delivery_result["code_count"] == 5


def test_16_cdk_three_way_split(db: Session, test_settings: Settings, routing_setup):
    """Scenario 16: Three-provider split: 2 from P1, 2 from P2, 2 from P3."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 2}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 2}}
    routing_setup["child3"].product_metadata = {"supplier_raw": {"stock": 5}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=6)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 3
    assert order.fulfillment_allocations[0].quantity == 2
    assert order.fulfillment_allocations[1].quantity == 2
    assert order.fulfillment_allocations[2].quantity == 2
    assert order.delivery_result["code_count"] == 6


def test_17_cdk_allocation_quantities_sum_exactly(db: Session, test_settings: Settings, routing_setup):
    """Scenario 17: Allocation quantities sum exactly to order quantity."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 1}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 2}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=4)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    total_allocated = sum(a.quantity for a in order.fulfillment_allocations)
    assert total_allocated == 4


# ===========================================================================
# 18-19: Team Invite Strategy Tests (Strategy B)
# ===========================================================================

def test_18_team_invite_partial_capacity_does_not_split(db: Session, test_settings: Settings, routing_setup):
    """Scenario 18: Team Invite does NOT partially consume child with insufficient batch capacity."""
    # Configure master as team_invite
    routing_setup["master"].delivery_type = "team_invite"
    # Child 1 has 2, Child 2 has 10
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 2}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 10}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=5)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    # MUST NOT split! All 5 routed in a single batch to Child 2
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].child_product_id == 502
    assert order.fulfillment_allocations[0].quantity == 5


def test_19_team_invite_first_capable_provider_selected(db: Session, test_settings: Settings, routing_setup):
    """Scenario 19: First provider capable of entire quantity is selected."""
    routing_setup["master"].delivery_type = "team_invite"
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 1}}
    routing_setup["child2"].product_metadata = {"supplier_raw": {"stock": 2}}
    routing_setup["child3"].product_metadata = {"supplier_raw": {"stock": 8}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=5)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].child_product_id == 503  # Child 3 has 8 >= 5


# ===========================================================================
# 20-23: Supplier Failure & Failover Tests
# ===========================================================================

def test_20_insufficient_balance_failover(db: Session, test_settings: Settings, routing_setup):
    """Scenario 20: InsufficientBalanceError on Priority 1 triggers automatic failover to Priority 2."""
    supplier = FakeMultiSupplier()
    supplier.set_failure("gemini_v1", InsufficientBalanceError("Reseller balance depleted"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    # Allocation 1 failed; Allocation 2 fulfilled
    allocs = order.fulfillment_allocations
    assert len(allocs) == 2
    assert allocs[0].status == "FAILED"
    assert allocs[0].child_product_id == 501
    assert "InsufficientBalanceError" in (allocs[0].failure_reason or "")
    assert allocs[1].status == "FULFILLED"
    assert allocs[1].child_product_id == 502


def test_21_explicit_out_of_stock_failover(db: Session, test_settings: Settings, routing_setup):
    """Scenario 21: Explicit supplier out-of-stock (InvalidProductError) triggers failover."""
    supplier = FakeMultiSupplier()
    supplier.set_failure("gemini_v1", InvalidProductError("Item exhausted on supplier"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert order.fulfillment_allocations[0].status == "FAILED"
    assert order.fulfillment_allocations[1].status == "FULFILLED"
    assert order.fulfillment_allocations[1].child_product_id == 502


def test_22_provider_rejection_behavior(db: Session, test_settings: Settings, routing_setup):
    """Scenario 22: Supplier reporting FAILED status triggers failover to next candidate."""
    supplier = FakeMultiSupplier()
    # Mock create_order returning FAILED status
    def fail_create(*args, **kwargs):
        return SupplierOrderResult(supplier_order_id="FAIL-1", status="FAILED")
    supplier.create_order = fail_create  # type: ignore

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    # All attempted and failed
    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value


def test_23_all_providers_fail_review_state(db: Session, test_settings: Settings, routing_setup):
    """Scenario 23: When all providers fail, order transitions to FULFILLMENT_REVIEW."""
    supplier = FakeMultiSupplier()
    supplier.set_failure("gemini_v1", InsufficientBalanceError("P1 empty"))
    supplier.set_failure("gemini_v2", InsufficientBalanceError("P2 empty"))
    supplier.set_failure("gemini_v3", InsufficientBalanceError("P3 empty"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value


# ===========================================================================
# 24-25: Timeout Safety Tests (Double-Fulfillment Protection)
# ===========================================================================

def test_24_ambiguous_timeout_blocks_failover(db: Session, test_settings: Settings, routing_setup):
    """Scenario 24: Ambiguous network timeout MUST NOT fail over to prevent double-fulfillment."""
    supplier = FakeMultiSupplier()
    # Simulate HTTP timeout on Priority 1
    supplier.set_failure("gemini_v1", httpx.ReadTimeout("Read timeout after 30s"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    # Invariant: order must NOT fail over to Child 2!
    assert order.status == OrderStatus.FULFILLMENT_REVIEW.value
    assert len(order.fulfillment_allocations) == 1
    assert order.fulfillment_allocations[0].status == "UNKNOWN"
    assert "AMBIGUOUS_TIMEOUT" in order.failure_reason
    # Priority 2 was NEVER called
    called_products = [c["supplier_product_id"] for c in supplier.calls]
    assert "gemini_v2" not in called_products


def test_25_known_safe_failure_triggers_failover(db: Session, test_settings: Settings, routing_setup):
    """Scenario 25: Known-safe failure (InsufficientBalanceError) safely cascades."""
    supplier = FakeMultiSupplier()
    supplier.set_failure("gemini_v1", InsufficientBalanceError("Definite pre-order balance rejection"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    assert order.status == OrderStatus.FULFILLED.value
    assert order.fulfillment_allocations[1].child_product_id == 502


# ===========================================================================
# 26-29: Audit Trail Tests
# ===========================================================================

def test_26_successful_allocation_recorded(db: Session, test_settings: Settings, routing_setup):
    """Scenario 26: Successful allocation records child_product_id, provider_id, unit_cost, total_cost."""
    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=2)

    fulfillment_svc.fulfill_order(order.id)

    alloc = order.fulfillment_allocations[0]
    assert alloc.status == "FULFILLED"
    assert alloc.order_id == order.id
    assert alloc.child_product_id == 501
    assert alloc.provider_id == 1
    assert alloc.quantity == 2
    assert alloc.unit_cost == Decimal("70.00")
    assert alloc.total_cost == Decimal("140.00")


def test_27_failed_attempt_recorded(db: Session, test_settings: Settings, routing_setup):
    """Scenario 27: Failed attempts preserve failure reason in DB."""
    supplier = FakeMultiSupplier()
    supplier.set_failure("gemini_v1", InsufficientBalanceError("Balance depleted"))

    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    fulfillment_svc.fulfill_order(order.id)

    failed_alloc = [a for a in order.fulfillment_allocations if a.status == "FAILED"][0]
    assert "Balance depleted" in failed_alloc.failure_reason


def test_28_split_allocations_recorded_separately(db: Session, test_settings: Settings, routing_setup):
    """Scenario 28: Split allocations recorded as separate distinct DB rows."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 1}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=3)

    fulfillment_svc.fulfill_order(order.id)

    assert len(order.fulfillment_allocations) == 2
    assert order.fulfillment_allocations[0].id != order.fulfillment_allocations[1].id


def test_29_supplier_order_ids_preserved(db: Session, test_settings: Settings, routing_setup):
    """Scenario 29: Each allocation preserves its supplier_order_id."""
    routing_setup["child1"].product_metadata = {"supplier_raw": {"stock": 1}}
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=2)

    fulfillment_svc.fulfill_order(order.id)

    assert "SUPP-gemini_v1" in order.fulfillment_allocations[0].supplier_order_id
    assert "SUPP-gemini_v2" in order.fulfillment_allocations[1].supplier_order_id


# ===========================================================================
# 30: Backward Compatibility Test
# ===========================================================================

def test_30_backward_compatibility_standalone_product(db: Session, test_settings: Settings):
    """Scenario 30: Standalone product (is_master=False) follows legacy path."""
    standalone = Product(
        id=777,
        provider_id=1,
        supplier_product_id="standalone_sku",
        name="Standalone Single Product",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("70.00"),
        is_master=False,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add(standalone)
    db.commit()

    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, standalone, quantity=1)

    fulfillment_svc.fulfill_order(order.id)
    db.refresh(order)
    assert order.status == OrderStatus.FULFILLED.value
    # Legacy path populates supplier_order
    assert order.supplier_order is not None
    assert order.supplier_order.status == "FULFILLED"
    # Routing allocations table remains empty for standalone legacy products
    assert len(order.fulfillment_allocations) == 0


# ===========================================================================
# 31-32: Concurrency & Idempotency Tests
# ===========================================================================

def test_31_capacity_preflight_blocks_overselling(db: Session, test_settings: Settings, routing_setup):
    """Scenario 31: Pre-flight capacity check blocks purchase exceeding aggregate capacity."""
    # Total capacity = 12 + 3 + 5 = 20
    order_svc = OrderService(db, test_settings)

    # Attempting to start checkout for 25 units must fail
    with pytest.raises(CheckoutError):
        order_svc.start_checkout(
            telegram_user_id=routing_setup["user"].telegram_user_id,
            product_id=routing_setup["master"].id,
            quantity=25,
        )


def test_32_retry_fulfillment_idempotent(db: Session, test_settings: Settings, routing_setup):
    """Scenario 32: Re-running fulfillment on an already fulfilled order does NOT re-purchase."""
    supplier = FakeMultiSupplier()
    fulfillment_svc = FulfillmentService(db, supplier=supplier, settings=test_settings)
    order = _create_paid_order(db, routing_setup["master"], quantity=1)

    # First run
    fulfillment_svc.fulfill_order(order.id)
    assert len(supplier.calls) == 1

    # Second run (retry)
    fulfillment_svc.fulfill_order(order.id)
    # Must NOT call supplier again
    assert len(supplier.calls) == 1
