from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, Order, Product, User
from ..state_machine import OrderStatus

router = APIRouter(prefix="/api/v1/admin/analytics", tags=["Admin Analytics"])

# ---------------------------------------------------------------------------
# Financial definitions (based on actual Order model)
# ---------------------------------------------------------------------------
# COMPLETED statuses: customer paid and received the product
_COMPLETED_STATUSES = (OrderStatus.FULFILLED.value,)
# PAID statuses: customer paid (includes post-fulfillment states)
_PAID_STATUSES = (
    OrderStatus.FULFILLED.value,
    OrderStatus.REFUND_PENDING.value,
    OrderStatus.REFUNDED.value,
)
# PENDING: awaiting fulfillment or payment confirmation
_PENDING_STATUSES = (
    OrderStatus.PENDING_PAYMENT.value,
    OrderStatus.PAYMENT_CREATED.value,
    OrderStatus.PAYMENT_PENDING.value,
    OrderStatus.PAYMENT_CONFIRMED.value,
    OrderStatus.FULFILLMENT_PENDING.value,
    OrderStatus.FULFILLMENT_PROCESSING.value,
    OrderStatus.FULFILLMENT_REVIEW.value,
)
_CANCELLED_STATUSES = (OrderStatus.CANCELLED.value,)
_FAILED_STATUSES = (OrderStatus.FAILED.value,)

MAX_ANALYTICS_DAYS = 366


def _utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class AdminAnalyticsOverview(BaseModel):
    total_orders: int
    completed_orders: int
    pending_orders: int
    cancelled_orders: int
    failed_orders: int
    refunded_orders: int
    # Revenue from all paid orders (customer_amount snapshot)
    gross_revenue: Decimal
    # Net revenue = gross_revenue minus gateway fees (gateway_fee_egp snapshot)
    net_revenue: Decimal
    # Estimated profit = profit_egp snapshot from fulfilled orders
    estimated_profit: Decimal
    # Total supplier cost from fulfilled orders
    total_supplier_cost: Decimal
    # Customers
    total_customers: int
    # Active: placed at least one order (any status) ever
    active_customers: int
    # New: registered in the last 30 days
    new_customers_last_30d: int
    generated_at: datetime


class AdminSalesDayItem(BaseModel):
    date: str  # YYYY-MM-DD UTC
    orders: int
    revenue: Decimal
    profit: Decimal


class AdminSalesResponse(BaseModel):
    date_from: str
    date_to: str
    days: list[AdminSalesDayItem]
    total_orders: int
    total_revenue: Decimal
    total_profit: Decimal


class AdminTopProductItem(BaseModel):
    product_id: int
    product_name: str
    units_sold: int
    revenue: Decimal
    profit: Decimal
    order_count: int


class AdminProductsAnalyticsResponse(BaseModel):
    top_products: list[AdminTopProductItem]
    limit: int
    status_filter: str


class AdminCustomersAnalyticsResponse(BaseModel):
    total_customers: int
    new_customers_last_30d: int
    new_customers_last_7d: int
    # Active = placed at least 1 completed order
    active_customers: int
    # Repeat = placed more than 1 completed order
    repeat_customers: int
    average_order_value: Decimal
    date_from: datetime | None
    date_to: datetime | None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/overview", response_model=AdminAnalyticsOverview, summary="Dashboard overview metrics")
def get_overview(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminAnalyticsOverview:
    """Aggregate order and customer metrics from existing Order and User tables."""
    now = _utc_now()

    # Order counts by status group
    status_counts = dict(db.execute(
        select(Order.status, func.count(Order.id).label("cnt"))
        .group_by(Order.status)
    ).all())

    completed = status_counts.get(OrderStatus.FULFILLED.value, 0)
    pending = sum(status_counts.get(s, 0) for s in _PENDING_STATUSES)
    cancelled = status_counts.get(OrderStatus.CANCELLED.value, 0)
    failed = status_counts.get(OrderStatus.FAILED.value, 0)
    refunded = status_counts.get(OrderStatus.REFUNDED.value, 0) + status_counts.get(OrderStatus.REFUND_PENDING.value, 0)
    total = sum(status_counts.values())

    # Revenue from all paid orders (snapshot: customer_price_egp or customer_amount)
    rev_row = db.execute(
        select(
            func.coalesce(func.sum(Order.customer_amount), 0).label("gross"),
            func.coalesce(func.sum(Order.gateway_fee_egp), 0).label("gw_fees"),
        ).where(Order.status.in_(_PAID_STATUSES))
    ).one()
    gross_revenue = Decimal(str(rev_row.gross))
    gateway_fees = Decimal(str(rev_row.gw_fees))
    net_revenue = gross_revenue - gateway_fees

    # Profit and supplier cost from fulfilled orders only
    profit_row = db.execute(
        select(
            func.coalesce(func.sum(Order.profit_egp), 0).label("profit"),
            func.coalesce(func.sum(Order.supplier_cost_egp), 0).label("supplier_cost"),
        ).where(Order.status == OrderStatus.FULFILLED.value)
    ).one()
    est_profit = Decimal(str(profit_row.profit))
    supplier_cost = Decimal(str(profit_row.supplier_cost))

    # Customers
    total_customers = db.scalar(select(func.count(User.id))) or 0
    active_customers = db.scalar(
        select(func.count(func.distinct(Order.user_id)))
    ) or 0
    cutoff_30d = now - timedelta(days=30)
    new_customers_30d = db.scalar(
        select(func.count(User.id)).where(User.registered_at >= cutoff_30d)
    ) or 0

    return AdminAnalyticsOverview(
        total_orders=total,
        completed_orders=completed,
        pending_orders=pending,
        cancelled_orders=cancelled,
        failed_orders=failed,
        refunded_orders=refunded,
        gross_revenue=gross_revenue,
        net_revenue=net_revenue,
        estimated_profit=est_profit,
        total_supplier_cost=supplier_cost,
        total_customers=total_customers,
        active_customers=active_customers,
        new_customers_last_30d=new_customers_30d,
        generated_at=now,
    )


@router.get("/sales", response_model=AdminSalesResponse, summary="Daily sales time series")
def get_sales(
    date_from: datetime | None = Query(default=None, description="UTC start date (inclusive). Defaults to 30 days ago."),
    date_to: datetime | None = Query(default=None, description="UTC end date (inclusive). Defaults to now."),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminSalesResponse:
    now = _utc_now()
    if date_to is None:
        date_to = now
    if date_from is None:
        date_from = date_to - timedelta(days=30)

    if (date_to - date_from).days > MAX_ANALYTICS_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Date range cannot exceed {MAX_ANALYTICS_DAYS} days",
        )

    # SQL-level daily aggregation (UTC date from created_at)
    rows = db.execute(
        select(
            func.date(Order.created_at).label("day"),
            func.count(Order.id).label("orders"),
            func.coalesce(func.sum(Order.customer_amount), 0).label("revenue"),
            func.coalesce(func.sum(Order.profit_egp), 0).label("profit"),
        )
        .where(
            Order.created_at >= date_from,
            Order.created_at <= date_to,
            Order.status.in_(_PAID_STATUSES),
        )
        .group_by(func.date(Order.created_at))
        .order_by(func.date(Order.created_at).asc())
    ).all()

    days = [
        AdminSalesDayItem(
            date=str(r.day),
            orders=r.orders,
            revenue=Decimal(str(r.revenue)),
            profit=Decimal(str(r.profit)),
        )
        for r in rows
    ]

    total_orders = sum(d.orders for d in days)
    total_revenue = sum(d.revenue for d in days)
    total_profit = sum(d.profit for d in days)

    return AdminSalesResponse(
        date_from=date_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
        date_to=date_to.strftime("%Y-%m-%dT%H:%M:%SZ"),
        days=days,
        total_orders=total_orders,
        total_revenue=total_revenue,
        total_profit=total_profit,
    )


@router.get("/products", response_model=AdminProductsAnalyticsResponse, summary="Top products by revenue")
def get_products_analytics(
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminProductsAnalyticsResponse:
    """Top products by revenue from fulfilled orders. Single aggregation query — no N+1."""
    rows = db.execute(
        select(
            Order.product_id,
            func.count(Order.id).label("order_count"),
            func.coalesce(func.sum(Order.quantity), 0).label("units_sold"),
            func.coalesce(func.sum(Order.customer_amount), 0).label("revenue"),
            func.coalesce(func.sum(Order.profit_egp), 0).label("profit"),
        )
        .where(Order.status == OrderStatus.FULFILLED.value)
        .group_by(Order.product_id)
        .order_by(func.sum(Order.customer_amount).desc())
        .limit(limit)
    ).all()

    # Fetch product names in one query
    product_ids = [r.product_id for r in rows]
    products = {}
    if product_ids:
        for p in db.scalars(select(Product).where(Product.id.in_(product_ids))):
            products[p.id] = p.display_name

    items = [
        AdminTopProductItem(
            product_id=r.product_id,
            product_name=products.get(r.product_id, ""),
            units_sold=r.units_sold,
            revenue=Decimal(str(r.revenue)),
            profit=Decimal(str(r.profit)),
            order_count=r.order_count,
        )
        for r in rows
    ]
    return AdminProductsAnalyticsResponse(
        top_products=items,
        limit=limit,
        status_filter="FULFILLED",
    )


@router.get("/customers", response_model=AdminCustomersAnalyticsResponse, summary="Customer acquisition and activity metrics")
def get_customers_analytics(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomersAnalyticsResponse:
    now = _utc_now()
    cutoff_30d = now - timedelta(days=30)
    cutoff_7d = now - timedelta(days=7)

    total_customers = db.scalar(select(func.count(User.id))) or 0
    new_30d = db.scalar(select(func.count(User.id)).where(User.registered_at >= cutoff_30d)) or 0
    new_7d = db.scalar(select(func.count(User.id)).where(User.registered_at >= cutoff_7d)) or 0

    # Active: placed at least 1 completed (FULFILLED) order
    active_q = select(func.count(func.distinct(Order.user_id))).where(
        Order.status == OrderStatus.FULFILLED.value
    )

    # Repeat: placed >1 completed order (date filter applied before grouping, inside subquery)
    repeat_inner = (
        select(Order.user_id)
        .where(Order.status == OrderStatus.FULFILLED.value)
    )
    if date_from:
        active_q = active_q.where(Order.created_at >= date_from)
        repeat_inner = repeat_inner.where(Order.created_at >= date_from)
    if date_to:
        active_q = active_q.where(Order.created_at <= date_to)
        repeat_inner = repeat_inner.where(Order.created_at <= date_to)
    repeat_subq = (
        repeat_inner
        .group_by(Order.user_id)
        .having(func.count(Order.id) > 1)
        .subquery()
    )
    repeat_q = select(func.count()).select_from(repeat_subq)

    active = db.scalar(active_q) or 0
    repeat = db.scalar(repeat_q) or 0

    # Average order value from fulfilled orders
    avg_q = select(func.coalesce(func.avg(Order.customer_amount), 0)).where(
        Order.status == OrderStatus.FULFILLED.value
    )
    avg_val = Decimal(str(db.scalar(avg_q) or 0))

    return AdminCustomersAnalyticsResponse(
        total_customers=total_customers,
        new_customers_last_30d=new_30d,
        new_customers_last_7d=new_7d,
        active_customers=active,
        repeat_customers=repeat,
        average_order_value=avg_val,
        date_from=date_from,
        date_to=date_to,
    )
