"""Atomic reservation and delivery helpers for staff-managed product stock."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..models import Order, OwnStockItem, Product


class OwnStockError(ValueError):
    pass


def available_stock_count(db: Session, product_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(OwnStockItem.id)).where(
                OwnStockItem.product_id == product_id,
                OwnStockItem.status == "AVAILABLE",
            )
        )
        or 0
    )


def available_stock_counts(db: Session, product_ids: list[int]) -> dict[int, int]:
    if not product_ids:
        return {}
    rows = db.execute(
        select(OwnStockItem.product_id, func.count(OwnStockItem.id))
        .where(
            OwnStockItem.product_id.in_(product_ids),
            OwnStockItem.status == "AVAILABLE",
        )
        .group_by(OwnStockItem.product_id)
    ).all()
    return {int(product_id): int(count) for product_id, count in rows}


def reserve_stock_for_checkout(
    db: Session,
    product_id: int,
    quantity: int,
    checkout_session_id: str,
    reserved_at: datetime | None = None,
) -> int:
    """Reserve exactly `quantity` rows, failing without a partial reservation."""
    rows = list(
        db.scalars(
            select(OwnStockItem)
            .where(
                OwnStockItem.product_id == product_id,
                OwnStockItem.status == "AVAILABLE",
            )
            .order_by(OwnStockItem.id.asc())
            .limit(quantity)
            .with_for_update(skip_locked=True)
        )
    )
    if len(rows) < quantity:
        raise OwnStockError("There is not enough stock to complete this quantity.")

    now = reserved_at or datetime.now(UTC)
    for item in rows:
        item.status = "RESERVED"
        item.reserved_checkout_session_id = checkout_session_id
        item.reserved_at = now
    return len(rows)


def release_checkout_reservations(db: Session, checkout_session_ids: list[str]) -> int:
    if not checkout_session_ids:
        return 0
    result = db.execute(
        update(OwnStockItem)
        .where(
            OwnStockItem.reserved_checkout_session_id.in_(checkout_session_ids),
            OwnStockItem.status == "RESERVED",
        )
        .values(
            status="AVAILABLE",
            reserved_checkout_session_id=None,
            reserved_order_id=None,
            reserved_at=None,
        )
    )
    return int(result.rowcount or 0)


def checkout_reservation_count(db: Session, checkout_session_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(OwnStockItem.id)).where(
                OwnStockItem.reserved_checkout_session_id == checkout_session_id,
                OwnStockItem.status == "RESERVED",
            )
        )
        or 0
    )


def transfer_checkout_reservations_to_order(
    db: Session,
    checkout_session_id: str,
    order_id: int,
    quantity: int,
) -> int:
    items = list(
        db.scalars(
            select(OwnStockItem)
            .where(
                OwnStockItem.reserved_checkout_session_id == checkout_session_id,
                OwnStockItem.status == "RESERVED",
            )
            .order_by(OwnStockItem.id.asc())
            .with_for_update()
        )
    )
    if len(items) < quantity:
        raise OwnStockError("Reserved stock expired. Please restart checkout.")
    for item in items[:quantity]:
        item.reserved_checkout_session_id = None
        item.reserved_order_id = order_id
        item.reserved_at = datetime.now(UTC)
    for item in items[quantity:]:
        item.status = "AVAILABLE"
        item.reserved_checkout_session_id = None
        item.reserved_at = None
    return quantity


def release_order_reservations(db: Session, order_id: int) -> int:
    result = db.execute(
        update(OwnStockItem)
        .where(
            OwnStockItem.reserved_order_id == order_id,
            OwnStockItem.status == "RESERVED",
        )
        .values(
            status="AVAILABLE",
            reserved_order_id=None,
            reserved_checkout_session_id=None,
            reserved_at=None,
        )
    )
    return int(result.rowcount or 0)


def reserve_available_items_for_order(db: Session, order: Order) -> list[OwnStockItem]:
    """Get this order's holds, filling missing holds atomically for legacy callers."""
    held = list(
        db.scalars(
            select(OwnStockItem)
            .where(
                OwnStockItem.reserved_order_id == order.id,
                OwnStockItem.status == "RESERVED",
            )
            .order_by(OwnStockItem.id.asc())
            .with_for_update()
        )
    )
    if len(held) >= order.quantity:
        return held[: order.quantity]

    missing = order.quantity - len(held)
    extra = list(
        db.scalars(
            select(OwnStockItem)
            .where(
                OwnStockItem.product_id == order.product_id,
                OwnStockItem.status == "AVAILABLE",
            )
            .order_by(OwnStockItem.id.asc())
            .limit(missing)
            .with_for_update(skip_locked=True)
        )
    )
    if len(extra) < missing:
        return []
    now = datetime.now(UTC)
    for item in extra:
        item.status = "RESERVED"
        item.reserved_order_id = order.id
        item.reserved_at = now
    return held + extra


def complete_own_stock_delivery(db: Session, order: Order, product: Product) -> dict | None:
    """Mark held rows delivered and return the normal customer delivery payload."""
    items = reserve_available_items_for_order(db, order)
    if len(items) != order.quantity:
        return None

    now = datetime.now(UTC)
    values: list[str] = []
    messages: list[str] = []
    default_message = (product.own_stock_delivery_template or "").strip()
    for index, item in enumerate(items, start=1):
        value = item.delivery_value.strip()
        values.append(value)
        message = (item.delivery_message or default_message).strip()
        if message:
            messages.append(f"Item {index}: {message}" if order.quantity > 1 else message)
        item.status = "DELIVERED"
        item.delivered_at = now
        item.reserved_at = None

    return {
        "codes": values,
        "delivery_instructions": "\n\n".join(messages) or None,
        "own_stock": True,
    }
