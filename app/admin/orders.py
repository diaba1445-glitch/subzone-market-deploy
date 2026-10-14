from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, AuditLog, Order, User
from ..services.admin_audit import log_admin_audit
from ..state_machine import ALLOWED_TRANSITIONS, InvalidTransition, OrderStatus, validate_transition

router = APIRouter(prefix="/api/v1/admin/orders", tags=["Admin Orders"])

# Safe sort allowlist — prevents SQL injection via arbitrary column names
_ORDER_SORT_FIELDS: dict[str, object] = {
    "id": Order.id,
    "created_at": Order.created_at,
    "updated_at": Order.updated_at,
    "status": Order.status,
    "customer_amount": Order.customer_amount,
}


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------------------------

class AdminOrderPaymentSummary(BaseModel):
    id: int
    status: str
    amount: Decimal
    currency: str
    wallet_method: str
    wallet_number_last4: str | None = None
    crypto_amount: Decimal | None = None
    crypto_currency: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    rate_source: str | None = None
    gateway_transaction_id: str | None
    gateway_reference: str | None
    provider_status: str | None
    created_at: datetime
    updated_at: datetime
    model_config = {"from_attributes": True}


class AdminOrderSupplierSummary(BaseModel):
    id: int
    status: str
    supplier_order_id: str | None
    has_delivery_result: bool  # boolean only — raw data never exposed
    created_at: datetime
    updated_at: datetime
    fulfilled_at: datetime | None
    model_config = {"from_attributes": True}


class AdminOrderCustomerSummary(BaseModel):
    id: int
    telegram_user_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    model_config = {"from_attributes": True}


class AdminOrderProductSummary(BaseModel):
    id: int
    name: str
    supplier_product_id: str
    model_config = {"from_attributes": True}


class AdminOrderListItem(BaseModel):
    id: int
    internal_order_id: str
    status: str
    quantity: int
    customer_amount: Decimal
    currency: str
    customer_id: int
    telegram_user_id: int
    username: str | None
    product_id: int
    product_name: str
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    payment_status: str | None
    supplier_status: str | None
    wallet_method: str | None = None
    crypto_amount: Decimal | None = None
    crypto_currency: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    gateway_transaction_id: str | None = None


class AdminOrderListResponse(BaseModel):
    items: list[AdminOrderListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminOrderDetailResponse(BaseModel):
    id: int
    internal_order_id: str
    status: str
    quantity: int
    # Financial snapshots (read-only, immutable)
    customer_price: Decimal
    customer_amount: Decimal
    supplier_cost: Decimal
    payment_fee: Decimal
    risk_reserve: Decimal
    gross_profit: Decimal
    net_profit: Decimal
    currency: str
    supplier_cost_egp: Decimal | None
    gateway_fee_egp: Decimal | None
    risk_reserve_egp: Decimal | None
    customer_price_egp: Decimal | None
    profit_egp: Decimal | None
    supplier_cost_usdt: Decimal | None
    exchange_rate_snapshot: Decimal | None
    # Status
    failure_reason: str | None
    awaiting_input_correction: bool
    has_collected_inputs: bool  # boolean only — values never exposed
    # Related objects (sanitized)
    customer: AdminOrderCustomerSummary | None
    product: AdminOrderProductSummary | None
    payment: AdminOrderPaymentSummary | None
    supplier_order: AdminOrderSupplierSummary | None
    # Timestamps
    created_at: datetime
    updated_at: datetime
    payment_confirmed_at: datetime | None
    fulfilled_at: datetime | None
    # Convenience for dashboard
    allowed_transitions: list[str]


class AdminOrderPatchRequest(BaseModel):
    status: str = Field(..., description="Target order status (must be in ALLOWED_TRANSITIONS from current status)")
    reason: str = Field(..., min_length=1, description="Mandatory reason for the admin-initiated transition")
    failure_reason: str | None = Field(default=None, description="Optional failure note (used with FAILED target)")

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("reason cannot be empty or whitespace")
        return v.strip()


class AdminOrderPatchResponse(BaseModel):
    id: int
    internal_order_id: str
    old_status: str
    new_status: str
    reason: str
    updated_at: datetime


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_list_item(order: Order) -> AdminOrderListItem:
    p = order.payment
    payment_status = p.status if p else None
    supplier_status = order.supplier_order.status if order.supplier_order else None
    user = order.user
    product = order.product
    return AdminOrderListItem(
        id=order.id,
        internal_order_id=order.internal_order_id,
        status=order.status,
        quantity=order.quantity,
        customer_amount=order.customer_amount,
        currency=order.currency,
        customer_id=user.id if user else 0,
        telegram_user_id=user.telegram_user_id if user else 0,
        username=user.username if user else None,
        product_id=product.id if product else 0,
        product_name=product.display_name if product else "",
        failure_reason=order.failure_reason,
        created_at=order.created_at,
        updated_at=order.updated_at,
        payment_status=payment_status,
        supplier_status=supplier_status,
        wallet_method=p.wallet_method if p else None,
        crypto_amount=p.crypto_amount if p else None,
        crypto_currency=p.crypto_currency if p else None,
        exchange_rate_snapshot=p.exchange_rate_snapshot if p else None,
        gateway_transaction_id=p.gateway_transaction_id if p else None,
    )


def _build_detail(order: Order) -> AdminOrderDetailResponse:
    try:
        current_status = OrderStatus(order.status)
        allowed = [t.value for t in ALLOWED_TRANSITIONS.get(current_status, set())]
    except ValueError:
        allowed = []

    customer = None
    if order.user:
        customer = AdminOrderCustomerSummary(
            id=order.user.id,
            telegram_user_id=order.user.telegram_user_id,
            username=order.user.username,
            first_name=order.user.first_name,
            last_name=order.user.last_name,
        )

    product = None
    if order.product:
        product = AdminOrderProductSummary(
            id=order.product.id,
            name=order.product.display_name,
            supplier_product_id=order.product.supplier_product_id,
        )

    payment = None
    if order.payment:
        p = order.payment
        payment = AdminOrderPaymentSummary(
            id=p.id,
            status=p.status,
            amount=p.amount,
            currency=p.currency,
            wallet_method=p.wallet_method,
            wallet_number_last4=p.wallet_number_last4,
            crypto_amount=p.crypto_amount,
            crypto_currency=p.crypto_currency,
            exchange_rate_snapshot=p.exchange_rate_snapshot,
            rate_source=p.rate_source,
            gateway_transaction_id=p.gateway_transaction_id,
            gateway_reference=p.gateway_reference,
            provider_status=p.provider_status,
            created_at=p.created_at,
            updated_at=p.updated_at,
            # raw_response intentionally NOT included
        )

    supplier_order = None
    if order.supplier_order:
        so = order.supplier_order
        supplier_order = AdminOrderSupplierSummary(
            id=so.id,
            status=so.status,
            supplier_order_id=so.supplier_order_id,
            has_delivery_result=bool(so.delivery_result),
            # supplier_response / delivery_result raw data NOT included
            created_at=so.created_at,
            updated_at=so.updated_at,
            fulfilled_at=so.fulfilled_at,
        )

    return AdminOrderDetailResponse(
        id=order.id,
        internal_order_id=order.internal_order_id,
        status=order.status,
        quantity=order.quantity,
        customer_price=order.customer_price,
        customer_amount=order.customer_amount,
        supplier_cost=order.supplier_cost,
        payment_fee=order.payment_fee,
        risk_reserve=order.risk_reserve,
        gross_profit=order.gross_profit,
        net_profit=order.net_profit,
        currency=order.currency,
        supplier_cost_egp=order.supplier_cost_egp,
        gateway_fee_egp=order.gateway_fee_egp,
        risk_reserve_egp=order.risk_reserve_egp,
        customer_price_egp=order.customer_price_egp,
        profit_egp=order.profit_egp,
        supplier_cost_usdt=order.supplier_cost_usdt,
        exchange_rate_snapshot=order.exchange_rate_snapshot,
        failure_reason=order.failure_reason,
        awaiting_input_correction=order.awaiting_input_correction,
        has_collected_inputs=bool(order.collected_inputs),
        customer=customer,
        product=product,
        payment=payment,
        supplier_order=supplier_order,
        created_at=order.created_at,
        updated_at=order.updated_at,
        payment_confirmed_at=order.payment_confirmed_at,
        fulfilled_at=order.fulfilled_at,
        allowed_transitions=sorted(allowed),
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("", response_model=AdminOrderListResponse, summary="List orders (paginated, filtered, searchable)")
def list_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    status: str | None = Query(default=None, description="Order status"),
    product_id: int | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    search: str | None = Query(default=None, description="Search internal_order_id, telegram_user_id, or username"),
    sort_by: str = Query(default="created_at"),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminOrderListResponse:
    sort_col = _ORDER_SORT_FIELDS.get(sort_by, Order.created_at)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()

    q = select(Order).join(Order.user, isouter=True).join(Order.product, isouter=True)

    if status:
        q = q.where(Order.status == status)
    if product_id is not None:
        q = q.where(Order.product_id == product_id)
    if date_from:
        q = q.where(Order.created_at >= date_from)
    if date_to:
        q = q.where(Order.created_at <= date_to)
    if search:
        pattern = f"%{search}%"
        try:
            tg_id = int(search)
            q = q.where(or_(
                Order.internal_order_id.ilike(pattern),
                User.telegram_user_id == tg_id,
                User.username.ilike(pattern),
            ))
        except ValueError:
            q = q.where(or_(
                Order.internal_order_id.ilike(pattern),
                User.username.ilike(pattern),
            ))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size))
    offset = (page - 1) * page_size

    orders = list(db.scalars(q.order_by(order_expr).offset(offset).limit(page_size)))
    return AdminOrderListResponse(
        items=[_build_list_item(o) for o in orders],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{order_id}", response_model=AdminOrderDetailResponse, summary="Get order detail (sanitized)")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminOrderDetailResponse:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return _build_detail(order)


@router.patch("/{order_id}", response_model=AdminOrderPatchResponse, summary="Admin order status transition")
def patch_order(
    order_id: int,
    body: AdminOrderPatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminOrderPatchResponse:
    """Force an order into a target status. Transition must be valid per ALLOWED_TRANSITIONS.
    Historical financial fields are never modified."""
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    try:
        target = OrderStatus(body.status)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown order status: {body.status}",
        )

    old_status = order.status

    from ..config import get_settings
    from ..services.fulfillment import FulfillmentService

    fulfillment = FulfillmentService(db, settings=get_settings())
    try:
        order = fulfillment.admin_transition_order(
            order_id=order.id,
            target=target,
            actor_id=f"admin:{admin.id}",
            reason=body.reason,
            failure_reason=body.failure_reason,
        )
    except InvalidTransition:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_ORDER_TRANSITION",
                "message": f"Cannot transition order from {old_status} to {body.status}",
                "current_status": old_status,
                "requested_status": body.status,
            },
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Order transition failed: {exc}",
        )

    log_admin_audit(
        db,
        action="ORDER_STATUS_CHANGED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="order",
        resource_id=str(order_id),
        details={
            "order_id": order_id,
            "internal_order_id": order.internal_order_id,
            "old_status": old_status,
            "new_status": target.value,
            "reason": body.reason,
        },
        ip_address=_get_client_ip(request),
    )

    return AdminOrderPatchResponse(
        id=order.id,
        internal_order_id=order.internal_order_id,
        old_status=old_status,
        new_status=order.status,
        reason=body.reason,
        updated_at=order.updated_at,
    )
