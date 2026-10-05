"""Phase 1: Product Grouping and Waterfall Failover Engine Foundation Tests.

Tests:
    1. Routing Creation: Master + child relationship works both ways.
    2. Multiple Children & Priority: Multiple routing rules with deterministic priority ordering.
    3. Duplicate Rule Protection: Same master + same child cannot be inserted twice.
    4. Self-Reference Protection: Master cannot route to itself (master_id != child_id).
    5. Single Master per Child: Child cannot be assigned to multiple masters simultaneously.
    6. Cascade on Master Delete: Deleting master deletes routing rows, but children remain safe.
    7. Routing Rule Deletion: Deleting a routing rule does not delete either product.
    8. Existing Product Compatibility: Standalone products have is_master=False and empty routing.
    9. Order Fulfillment Allocation: Normalized allocation tracking supports single and split fulfillment.
    10. Alembic Migration Roundtrip: Upgrade -> Downgrade -> Upgrade roundtrip consistency.
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base
from app.models import (
    Order,
    OrderFulfillmentAllocation,
    Product,
    ProductRoutingRule,
    Provider,
    User,
)
from app.pricing import money


@pytest.fixture()
def seeded_db(db: Session):
    """Seed test database with providers and sample products."""
    p1 = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
    p2 = Provider(id=2, slug="prodseller", name="ProdSeller", is_active=True)
    db.add_all([p1, p2])
    db.flush()

    child1 = Product(
        id=101,
        provider_id=1,
        supplier_product_id="gemini_v1",
        name="Gemini Pro 18 Months (V1)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("75.00"),
        store_visible=False,
        is_active=True,
        availability=True,
    )
    child2 = Product(
        id=102,
        provider_id=2,
        supplier_product_id="gemini_v2",
        name="Gemini Pro 18 Months (V2)",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("80.00"),
        store_visible=False,
        is_active=True,
        availability=True,
    )
    master = Product(
        id=200,
        provider_id=1,
        supplier_product_id="master_gemini_18m",
        name="Gemini Pro 18 Months",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("75.00"),
        is_master=True,
        store_visible=True,
        is_active=True,
        availability=True,
    )
    db.add_all([child1, child2, master])
    db.commit()
    return db


def test_routing_creation(seeded_db: Session):
    """Verify master + child routing relationship works bi-directionally."""
    db = seeded_db
    rule = ProductRoutingRule(
        master_product_id=200,
        child_product_id=101,
        priority=1,
        is_enabled=True,
    )
    db.add(rule)
    db.commit()

    master = db.get(Product, 200)
    child = db.get(Product, 101)

    assert len(master.routing_rules) == 1
    assert master.routing_rules[0].child_product_id == 101
    assert master.routing_rules[0].priority == 1
    assert child.parent_routing_rule is not None
    assert child.parent_routing_rule.master_product_id == 200


def test_multiple_children_priority_ordering(seeded_db: Session):
    """Verify multiple children are sorted deterministically by priority ASC."""
    db = seeded_db
    rule2 = ProductRoutingRule(master_product_id=200, child_product_id=102, priority=2)
    rule1 = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=1)
    db.add_all([rule2, rule1])  # Insert out of order
    db.commit()

    master = db.get(Product, 200)
    assert len(master.routing_rules) == 2
    assert master.routing_rules[0].priority == 1
    assert master.routing_rules[0].child_product_id == 101
    assert master.routing_rules[1].priority == 2
    assert master.routing_rules[1].child_product_id == 102


def test_duplicate_master_child_prevented(seeded_db: Session):
    """Verify same master + child cannot be added more than once."""
    db = seeded_db
    rule1 = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=1)
    db.add(rule1)
    db.commit()

    rule_dup = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=2)
    db.add(rule_dup)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_self_reference_prevented(seeded_db: Session):
    """Verify a master product cannot route to itself."""
    db = seeded_db
    rule_self = ProductRoutingRule(master_product_id=200, child_product_id=200, priority=1)
    db.add(rule_self)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_single_master_per_child(seeded_db: Session):
    """Verify a child product cannot belong to multiple master products."""
    db = seeded_db
    master2 = Product(
        id=201,
        provider_id=1,
        supplier_product_id="master_gemini_alt",
        name="Gemini Pro Alternate",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("75.00"),
        is_master=True,
    )
    db.add(master2)
    db.commit()

    rule1 = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=1)
    db.add(rule1)
    db.commit()

    rule2 = ProductRoutingRule(master_product_id=201, child_product_id=101, priority=1)
    db.add(rule2)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_cascade_delete_master(seeded_db: Session):
    """Deleting master must delete routing rules, but child products MUST remain in products table."""
    db = seeded_db
    rule1 = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=1)
    rule2 = ProductRoutingRule(master_product_id=200, child_product_id=102, priority=2)
    db.add_all([rule1, rule2])
    db.commit()

    master = db.get(Product, 200)
    db.delete(master)
    db.commit()

    # Routing rules should be gone
    remaining_rules = list(db.scalars(select(ProductRoutingRule).where(ProductRoutingRule.master_product_id == 200)))
    assert len(remaining_rules) == 0

    # Children MUST still exist in products table
    child1 = db.get(Product, 101)
    child2 = db.get(Product, 102)
    assert child1 is not None
    assert child2 is not None
    assert child1.name == "Gemini Pro 18 Months (V1)"
    assert child2.name == "Gemini Pro 18 Months (V2)"


def test_delete_routing_rule_preserves_products(seeded_db: Session):
    """Deleting a routing rule does not delete master or child products."""
    db = seeded_db
    rule = ProductRoutingRule(master_product_id=200, child_product_id=101, priority=1)
    db.add(rule)
    db.commit()

    db.delete(rule)
    db.commit()

    assert db.get(Product, 200) is not None
    assert db.get(Product, 101) is not None


def test_existing_product_backward_compatibility(seeded_db: Session):
    """Existing standalone products default is_master=False and have empty routing relationships."""
    db = seeded_db
    standalone = Product(
        id=300,
        provider_id=1,
        supplier_product_id="chatgpt_plus",
        name="ChatGPT Plus 1 Month",
        customer_price=Decimal("500.00"),
        supplier_cost=Decimal("450.00"),
    )
    db.add(standalone)
    db.commit()

    prod = db.get(Product, 300)
    assert prod.is_master is False
    assert prod.routing_rules == []
    assert prod.parent_routing_rule is None


def test_order_fulfillment_allocation_single_and_split(seeded_db: Session):
    """Verify normalized fulfillment allocations record single and split batch fulfillment."""
    db = seeded_db
    user = User(id=1, telegram_user_id=123456789)
    db.add(user)
    db.flush()

    order = Order(
        id=1,
        internal_order_id="ORD-MULTI-TEST",
        user_id=user.id,
        product_id=200,  # Master product
        quantity=5,
        status="FULFILLED",
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("500.00"),
        supplier_cost=Decimal("390.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    # Split fulfillment: 2 from child 101 (InsightX), 3 from child 102 (ProdSeller)
    alloc1 = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=101,
        provider_id=1,
        quantity=2,
        unit_cost=Decimal("75.00"),
        total_cost=Decimal("150.00"),
        supplier_order_id="IX-ORDER-111",
        status="FULFILLED",
        delivery_result={"codes": ["KEY-1", "KEY-2"]},
    )
    alloc2 = OrderFulfillmentAllocation(
        order_id=order.id,
        child_product_id=102,
        provider_id=2,
        quantity=3,
        unit_cost=Decimal("80.00"),
        total_cost=Decimal("240.00"),
        supplier_order_id="PS-ORDER-222",
        status="FULFILLED",
        delivery_result={"codes": ["KEY-3", "KEY-4", "KEY-5"]},
    )
    db.add_all([alloc1, alloc2])
    db.commit()

    loaded_order = db.get(Order, 1)
    assert len(loaded_order.fulfillment_allocations) == 2
    total_qty = sum(a.quantity for a in loaded_order.fulfillment_allocations)
    total_cost = sum(a.total_cost for a in loaded_order.fulfillment_allocations)
    assert total_qty == 5
    assert total_cost == Decimal("390.00")
    assert loaded_order.fulfillment_allocations[0].child_product_id == 101
    assert loaded_order.fulfillment_allocations[1].child_product_id == 102


def test_alembic_migration_roundtrip():
    """Verify that Alembic migration 0058 applies cleanly, downgrades, and re-applies."""
    import alembic.config
    import alembic.command

    cfg = alembic.config.Config("alembic.ini")

    # Down to 0057
    alembic.command.downgrade(cfg, "0057_new_user_welcome_system")
    # Upgrade to 0058
    alembic.command.upgrade(cfg, "0058_product_group_routing")
    # Downgrade again
    alembic.command.downgrade(cfg, "0057_new_user_welcome_system")
    # Upgrade to head
    alembic.command.upgrade(cfg, "head")
