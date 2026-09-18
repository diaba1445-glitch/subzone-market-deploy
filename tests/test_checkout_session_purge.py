from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import event, select

from app.jobs import purge_expired_checkout_sessions
from app.models import Category, CheckoutSession, Order, Product, Provider, User


def test_purge_removes_expired_unlinked_sessions(db):
    """Expired sessions that are not linked to any order should be deleted."""
    prov = Provider(id=1, slug="insightx", name="InsightX")
    u = User(id=1, telegram_user_id=123)
    c = Category(id=1, name="Test", slug="test")
    p = Product(
        id=1,
        provider_id=1,
        supplier_product_id="sp1",
        name="P1",
        supplier_cost=Decimal("5.0"),
        customer_price=Decimal("10.0"),
    )
    db.add_all([prov, u, c, p])
    db.commit()

    now = datetime.now(UTC)
    s_expired = CheckoutSession(
        id="cs_expired",
        telegram_user_id=123,
        product_id=1,
        quantity=1,
        state="ACTIVE",
        expires_at=now - timedelta(minutes=10),
    )
    s_active = CheckoutSession(
        id="cs_active",
        telegram_user_id=123,
        product_id=1,
        quantity=1,
        state="ACTIVE",
        expires_at=now + timedelta(minutes=15),
    )
    db.add_all([s_expired, s_active])
    db.commit()

    deleted = purge_expired_checkout_sessions(db, now=now)
    assert deleted == 1

    remaining_ids = set(db.scalars(select(CheckoutSession.id)))
    assert remaining_ids == {"cs_active"}


def test_purge_preserves_sessions_linked_to_orders(db):
    """Sessions referenced by an order must NEVER be deleted (GAP-12 / FK safety)."""
    # Enable SQLite foreign key constraint enforcement
    conn = db.connection()
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")

    prov = Provider(id=1, slug="insightx", name="InsightX")
    u = User(id=1, telegram_user_id=123)
    c = Category(id=1, name="Test", slug="test")
    p = Product(
        id=1,
        provider_id=1,
        supplier_product_id="sp1",
        name="P1",
        supplier_cost=Decimal("5.0"),
        customer_price=Decimal("10.0"),
    )
    db.add_all([prov, u, c, p])
    db.commit()

    now = datetime.now(UTC)
    s_ordered = CheckoutSession(
        id="cs_ordered",
        telegram_user_id=123,
        product_id=1,
        quantity=1,
        state="ORDER_COMPLETED",
        expires_at=now - timedelta(hours=1),
    )
    s_abandoned = CheckoutSession(
        id="cs_abandoned",
        telegram_user_id=123,
        product_id=1,
        quantity=1,
        state="ABANDONED",
        expires_at=now - timedelta(hours=1),
    )
    db.add_all([s_ordered, s_abandoned])
    db.commit()

    order = Order(
        id=1,
        internal_order_id="ORD-TEST-001",
        user_id=1,
        product_id=1,
        checkout_session_id="cs_ordered",
        quantity=1,
        status="COMPLETED",
        customer_price=Decimal("10.0"),
        customer_amount=Decimal("10.0"),
        supplier_cost=Decimal("5.0"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    # Purge should delete cs_abandoned but preserve cs_ordered without raising FK error
    deleted = purge_expired_checkout_sessions(db, now=now)
    assert deleted == 1

    remaining_ids = set(db.scalars(select(CheckoutSession.id)))
    assert remaining_ids == {"cs_ordered"}


def test_purge_respects_batch_limit(db):
    """Purge must respect the limit parameter to avoid long-running locks."""
    prov = Provider(id=1, slug="insightx", name="InsightX")
    u = User(id=1, telegram_user_id=123)
    c = Category(id=1, name="Test", slug="test")
    p = Product(
        id=1,
        provider_id=1,
        supplier_product_id="sp1",
        name="P1",
        supplier_cost=Decimal("5.0"),
        customer_price=Decimal("10.0"),
    )
    db.add_all([prov, u, c, p])
    db.commit()

    now = datetime.now(UTC)
    for i in range(5):
        db.add(
            CheckoutSession(
                id=f"cs_batch_{i}",
                telegram_user_id=123,
                product_id=1,
                quantity=1,
                state="ACTIVE",
                expires_at=now - timedelta(minutes=5),
            )
        )
    db.commit()

    # Only delete 2 in this batch
    deleted = purge_expired_checkout_sessions(db, now=now, limit=2)
    assert deleted == 2

    remaining_count = len(list(db.scalars(select(CheckoutSession.id))))
    assert remaining_count == 3
