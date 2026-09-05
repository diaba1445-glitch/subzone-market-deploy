from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, GiveawayParticipant, Order, User
from ..state_machine import OrderStatus

router = APIRouter(prefix="/api/v1/admin/customers", tags=["Admin Customers"])

# Safe sort allowlist
_CUSTOMER_SORT_FIELDS: dict[str, object] = {
    "id": User.id,
    "registered_at": User.registered_at,
    "last_activity_at": User.last_activity_at,
    "telegram_user_id": User.telegram_user_id,
    "username": User.username,
}

# Financial definition: total_spent counts only FULFILLED and REFUND_PENDING orders
# (i.e., the customer paid and received the product). Cancelled/failed orders excluded.
_PAID_STATUSES = (
    OrderStatus.FULFILLED.value,
    OrderStatus.REFUND_PENDING.value,
    OrderStatus.REFUNDED.value,
)


class AdminCustomerOrderSummary(BaseModel):
    id: int
    internal_order_id: str
    status: str
    customer_amount: Decimal
    currency: str
    product_name: str
    created_at: datetime


class AdminCustomerListItem(BaseModel):
    id: int
    telegram_user_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    language_code: str | None
    registered_at: datetime
    last_activity_at: datetime
    order_count: int
    total_spent: Decimal
    last_order_at: datetime | None


class AdminCustomerListResponse(BaseModel):
    items: list[AdminCustomerListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminCustomerDetailResponse(BaseModel):
    id: int
    telegram_user_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    language_code: str | None
    registered_at: datetime
    last_activity_at: datetime
    order_count: int
    total_spent: Decimal
    last_order_at: datetime | None
    recent_orders: list[AdminCustomerOrderSummary]
    giveaway_participation_count: int


# ---------------------------------------------------------------------------
# Helpers — Aggregation Subqueries (N+1 prevention)
# ---------------------------------------------------------------------------

def _customer_aggregates(db: Session, user_ids: list[int]) -> dict[int, dict]:
    """Compute order_count, total_spent, last_order_at per user in one query."""
    if not user_ids:
        return {}

    rows = db.execute(
        select(
            Order.user_id,
            func.count(Order.id).label("order_count"),
            func.coalesce(func.sum(Order.customer_amount), 0).label("total_spent"),
            func.max(Order.created_at).label("last_order_at"),
        )
        .where(
            Order.user_id.in_(user_ids),
            Order.status.in_(_PAID_STATUSES),
        )
        .group_by(Order.user_id)
    ).all()

    result: dict[int, dict] = {}
    for row in rows:
        result[row.user_id] = {
            "order_count": row.order_count,
            "total_spent": Decimal(str(row.total_spent)),
            "last_order_at": row.last_order_at,
        }
    return result


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("", response_model=AdminCustomerListResponse, summary="List customers (paginated, searchable, read-only)")
def list_customers(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    search: str | None = Query(default=None, description="Search telegram_user_id, username, first_name, or last_name"),
    date_from: datetime | None = Query(default=None, description="registered_at >= date_from"),
    date_to: datetime | None = Query(default=None, description="registered_at <= date_to"),
    sort_by: str = Query(default="registered_at"),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomerListResponse:
    sort_col = _CUSTOMER_SORT_FIELDS.get(sort_by, User.registered_at)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()

    q = select(User)
    if search:
        pattern = f"%{search}%"
        try:
            tg_id = int(search)
            q = q.where(or_(
                User.telegram_user_id == tg_id,
                User.username.ilike(pattern),
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
            ))
        except ValueError:
            q = q.where(or_(
                User.username.ilike(pattern),
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
            ))
    if date_from:
        q = q.where(User.registered_at >= date_from)
    if date_to:
        q = q.where(User.registered_at <= date_to)

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size))
    offset = (page - 1) * page_size

    users = list(db.scalars(q.order_by(order_expr).offset(offset).limit(page_size)))
    if not users:
        return AdminCustomerListResponse(items=[], total=total, page=page, page_size=page_size, total_pages=total_pages)

    user_ids = [u.id for u in users]
    agg = _customer_aggregates(db, user_ids)

    items = []
    for u in users:
        stats = agg.get(u.id, {"order_count": 0, "total_spent": Decimal("0"), "last_order_at": None})
        items.append(AdminCustomerListItem(
            id=u.id,
            telegram_user_id=u.telegram_user_id,
            username=u.username,
            first_name=u.first_name,
            last_name=u.last_name,
            language_code=u.language_code,
            registered_at=u.registered_at,
            last_activity_at=u.last_activity_at,
            order_count=stats["order_count"],
            total_spent=stats["total_spent"],
            last_order_at=stats["last_order_at"],
        ))

    return AdminCustomerListResponse(items=items, total=total, page=page, page_size=page_size, total_pages=total_pages)


@router.get("/{customer_id}", response_model=AdminCustomerDetailResponse, summary="Get customer profile (read-only)")
def get_customer(
    customer_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomerDetailResponse:
    """Read-only customer profile. No mutations available — domain has no ban/block system."""
    user = db.get(User, customer_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    agg = _customer_aggregates(db, [user.id])
    stats = agg.get(user.id, {"order_count": 0, "total_spent": Decimal("0"), "last_order_at": None})

    # Recent 10 fulfilled orders
    recent_order_rows = list(db.scalars(
        select(Order)
        .where(Order.user_id == user.id, Order.status.in_(_PAID_STATUSES))
        .order_by(Order.created_at.desc())
        .limit(10)
    ))
    recent_orders = [
        AdminCustomerOrderSummary(
            id=o.id,
            internal_order_id=o.internal_order_id,
            status=o.status,
            customer_amount=o.customer_amount,
            currency=o.currency,
            product_name=o.product.display_name if o.product else "",
            created_at=o.created_at,
        )
        for o in recent_order_rows
    ]

    # Giveaway participation count
    giveaway_count = db.scalar(
        select(func.count(GiveawayParticipant.id)).where(GiveawayParticipant.user_id == user.id)
    ) or 0

    return AdminCustomerDetailResponse(
        id=user.id,
        telegram_user_id=user.telegram_user_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        language_code=user.language_code,
        registered_at=user.registered_at,
        last_activity_at=user.last_activity_at,
        order_count=stats["order_count"],
        total_spent=stats["total_spent"],
        last_order_at=stats["last_order_at"],
        recent_orders=recent_orders,
        giveaway_participation_count=giveaway_count,
    )
