from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import (
    AdminUser,
    CustomerTicket,
    CustomerTicketBalance,
    GiveawayParticipant,
    Order,
    OrderTicketRefundSettlement,
    User,
    UserWallet,
    WalletTransaction,
)
from ..services.admin_audit import log_admin_audit
from ..state_machine import OrderStatus
from ..telegram import TelegramApiError, TelegramClient

router = APIRouter(prefix="/api/v1/admin/customers", tags=["Admin Customers"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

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
    is_bot_blocked: bool = False
    blocked_at: datetime | None = None
    order_count: int
    total_spent: Decimal
    last_order_at: datetime | None


class AdminCustomerListResponse(BaseModel):
    items: list[AdminCustomerListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminCustomerTicketEconomySummary(BaseModel):
    available_tickets: int = 0
    total_earned_tickets: int = 0
    total_spent_tickets: int = 0
    gameplay_consumed: int = 0
    revoked_tickets: int = 0


class AdminCustomerWalletSummary(BaseModel):
    id: int
    currency: str = "EGP"
    balance: Decimal = Decimal("0.00")
    locked_balance: Decimal = Decimal("0.00")
    total_earned: Decimal = Decimal("0.00")
    total_spent: Decimal = Decimal("0.00")
    total_withdrawn: Decimal = Decimal("0.00")
    status: str = "ACTIVE"


class AdminCustomerWalletTransactionItem(BaseModel):
    id: int
    wallet_sequence: int
    available_delta: Decimal
    locked_delta: Decimal
    balance_after: Decimal
    locked_balance_after: Decimal
    type: str
    reference_type: str
    reference_id: str
    idempotency_key: str | None = None
    description: str | None = None
    created_at: datetime


class AdminCustomerWalletDetailResponse(BaseModel):
    wallet: AdminCustomerWalletSummary | None = None
    recent_transactions: list[AdminCustomerWalletTransactionItem] = []


class AdminCustomerDetailResponse(BaseModel):
    id: int
    telegram_user_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    language_code: str | None
    registered_at: datetime
    last_activity_at: datetime
    is_bot_blocked: bool = False
    blocked_at: datetime | None = None
    order_count: int
    total_spent: Decimal
    last_order_at: datetime | None
    recent_orders: list[AdminCustomerOrderSummary]
    giveaway_participation_count: int
    ticket_economy: AdminCustomerTicketEconomySummary | None = None
    wallet: AdminCustomerWalletSummary | None = None


class AdminCustomerTicketItemResponse(BaseModel):
    sequence: int
    delta: int
    balance_after: int
    source_type: str
    source_id: str
    description: str | None = None
    created_at: datetime


class AdminCustomerTicketsResponse(BaseModel):
    summary: AdminCustomerTicketEconomySummary
    recent_tickets: list[AdminCustomerTicketItemResponse]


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
    is_blocked: bool | None = Query(default=None, description="Filter by bot blocked status: true/false"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomerListResponse:
    sort_col = _CUSTOMER_SORT_FIELDS.get(sort_by, User.registered_at)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()

    q = select(User)
    if is_blocked is True:
        q = q.where(User.is_bot_blocked.is_(True))
    elif is_blocked is False:
        q = q.where(User.is_bot_blocked.is_(False))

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
            is_bot_blocked=u.is_bot_blocked,
            blocked_at=u.blocked_at,
            order_count=stats["order_count"],
            total_spent=stats["total_spent"],
            last_order_at=stats["last_order_at"],
        ))

    return AdminCustomerListResponse(items=items, total=total, page=page, page_size=page_size, total_pages=total_pages)


class CustomerNotificationSettingsResponse(BaseModel):
    new_customer_enabled: bool
    topic_thread_id: int | None
    topic_name: str
    updated_at: datetime
    updated_by: str


class CustomerNotificationSettingsUpdateRequest(BaseModel):
    new_customer_enabled: bool | None = None
    topic_thread_id: int | None = None
    topic_name: str | None = None


@router.get("/notifications/settings", response_model=CustomerNotificationSettingsResponse, summary="Get new customer notification settings")
def get_customer_notification_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> CustomerNotificationSettingsResponse:
    from ..services.customer_notifications import CustomerNotificationSettingsService
    svc = CustomerNotificationSettingsService(db)
    s = svc.get_settings()
    return CustomerNotificationSettingsResponse(
        new_customer_enabled=s.new_customer_enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.patch("/notifications/settings", response_model=CustomerNotificationSettingsResponse, summary="Update new customer notification settings")
def update_customer_notification_settings(
    body: CustomerNotificationSettingsUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> CustomerNotificationSettingsResponse:
    from ..services.customer_notifications import CustomerNotificationSettingsService
    svc = CustomerNotificationSettingsService(db)
    s = svc.update_settings(
        new_customer_enabled=body.new_customer_enabled,
        topic_thread_id=body.topic_thread_id,
        topic_name=body.topic_name,
        updated_by=admin.username or f"admin_{admin.id}",
    )
    return CustomerNotificationSettingsResponse(
        new_customer_enabled=s.new_customer_enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.post("/notifications/sync-topic", response_model=CustomerNotificationSettingsResponse, summary="Sync or create new customer forum topic in Telegram")
def sync_customer_notification_topic(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> CustomerNotificationSettingsResponse:
    from ..services.customer_notifications import CustomerNotificationSettingsService
    from ..support_bot import SupportTelegramClient

    chat_id = settings.effective_support_group_chat_id()
    if not chat_id:
        raise HTTPException(status_code=400, detail="No support group chat configured")

    token = settings.support_bot_token or settings.telegram_bot_token
    if not token:
        raise HTTPException(status_code=500, detail="Telegram bot token not configured")

    client = SupportTelegramClient(token)
    svc = CustomerNotificationSettingsService(db)
    svc.sync_or_create_topic(client, chat_id, updated_by=admin.username or f"admin_{admin.id}")
    s = svc.get_settings()
    return CustomerNotificationSettingsResponse(
        new_customer_enabled=s.new_customer_enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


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

    # Ticket economy summary
    balance = db.get(CustomerTicketBalance, user.id)
    avail = balance.available_tickets if balance else 0
    earned = balance.total_earned_tickets if balance else 0
    spent = balance.total_spent_tickets if balance else 0

    gameplay_consumed = db.scalar(
        select(func.coalesce(func.sum(func.abs(CustomerTicket.delta)), 0))
        .where(CustomerTicket.customer_id == user.id, CustomerTicket.source_type == "LUCK_EVENT_BURN")
    ) or 0

    revoked_tickets = db.scalar(
        select(func.coalesce(func.sum(OrderTicketRefundSettlement.clawback_tickets), 0))
        .where(OrderTicketRefundSettlement.customer_id == user.id)
    ) or 0

    ticket_econ = AdminCustomerTicketEconomySummary(
        available_tickets=avail,
        total_earned_tickets=earned,
        total_spent_tickets=spent,
        gameplay_consumed=int(gameplay_consumed),
        revoked_tickets=int(revoked_tickets),
    )

    # Wallet economy summary
    wallet = db.scalar(
        select(UserWallet).where(UserWallet.customer_id == user.id, UserWallet.currency == "EGP")
    )
    wallet_econ = None
    if wallet is not None:
        wallet_econ = AdminCustomerWalletSummary(
            id=wallet.id,
            currency=wallet.currency,
            balance=wallet.balance,
            locked_balance=wallet.locked_balance,
            total_earned=wallet.total_earned,
            total_spent=wallet.total_spent,
            total_withdrawn=wallet.total_withdrawn,
            status=wallet.status,
        )

    return AdminCustomerDetailResponse(
        id=user.id,
        telegram_user_id=user.telegram_user_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        language_code=user.language_code,
        registered_at=user.registered_at,
        last_activity_at=user.last_activity_at,
        is_bot_blocked=user.is_bot_blocked,
        blocked_at=user.blocked_at,
        order_count=stats["order_count"],
        total_spent=stats["total_spent"],
        last_order_at=stats["last_order_at"],
        recent_orders=recent_orders,
        giveaway_participation_count=giveaway_count,
        ticket_economy=ticket_econ,
        wallet=wallet_econ,
    )


@router.get("/{customer_id}/tickets", response_model=AdminCustomerTicketsResponse, summary="Get customer ticket economy details and recent ledger")
def get_customer_tickets(
    customer_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomerTicketsResponse:
    """Read-only ticket economy summary and recent ledger history for an individual customer."""
    user = db.get(User, customer_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    balance = db.get(CustomerTicketBalance, customer_id)
    avail = balance.available_tickets if balance else 0
    earned = balance.total_earned_tickets if balance else 0
    spent = balance.total_spent_tickets if balance else 0

    gameplay_consumed = db.scalar(
        select(func.coalesce(func.sum(func.abs(CustomerTicket.delta)), 0))
        .where(CustomerTicket.customer_id == customer_id, CustomerTicket.source_type == "LUCK_EVENT_BURN")
    ) or 0

    revoked_tickets = db.scalar(
        select(func.coalesce(func.sum(OrderTicketRefundSettlement.clawback_tickets), 0))
        .where(OrderTicketRefundSettlement.customer_id == customer_id)
    ) or 0

    summary = AdminCustomerTicketEconomySummary(
        available_tickets=avail,
        total_earned_tickets=earned,
        total_spent_tickets=spent,
        gameplay_consumed=int(gameplay_consumed),
        revoked_tickets=int(revoked_tickets),
    )

    recent_rows = list(
        db.scalars(
            select(CustomerTicket)
            .where(CustomerTicket.customer_id == customer_id)
            .order_by(CustomerTicket.ticket_sequence.desc())
            .limit(50)
        )
    )

    recent_tickets = [
        AdminCustomerTicketItemResponse(
            sequence=t.ticket_sequence,
            delta=t.delta,
            balance_after=t.balance_after,
            source_type=t.source_type,
            source_id=t.source_id,
            description=t.description,
            created_at=t.created_at,
        )
        for t in recent_rows
    ]

    return AdminCustomerTicketsResponse(
        summary=summary,
        recent_tickets=recent_tickets,
    )


@router.get("/{customer_id}/wallet", response_model=AdminCustomerWalletDetailResponse, summary="Get customer wallet summary and recent ledger")
def get_customer_wallet_admin(
    customer_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCustomerWalletDetailResponse:
    """Read-only wallet economy summary and recent ledger history for an individual customer."""
    user = db.get(User, customer_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    wallet = db.scalar(
        select(UserWallet).where(UserWallet.customer_id == customer_id, UserWallet.currency == "EGP")
    )

    wallet_summary = None
    recent_txs: list[AdminCustomerWalletTransactionItem] = []

    if wallet is not None:
        wallet_summary = AdminCustomerWalletSummary(
            id=wallet.id,
            currency=wallet.currency,
            balance=wallet.balance,
            locked_balance=wallet.locked_balance,
            total_earned=wallet.total_earned,
            total_spent=wallet.total_spent,
            total_withdrawn=wallet.total_withdrawn,
            status=wallet.status,
        )

        rows = list(
            db.scalars(
                select(WalletTransaction)
                .where(WalletTransaction.wallet_id == wallet.id)
                .order_by(WalletTransaction.wallet_sequence.desc())
                .limit(50)
            )
        )

        recent_txs = [
            AdminCustomerWalletTransactionItem(
                id=tx.id,
                wallet_sequence=tx.wallet_sequence,
                available_delta=tx.available_delta,
                locked_delta=tx.locked_delta,
                balance_after=tx.balance_after,
                locked_balance_after=tx.locked_balance_after,
                type=tx.type,
                reference_type=tx.reference_type,
                reference_id=tx.reference_id,
                idempotency_key=tx.idempotency_key,
                description=tx.description,
                created_at=tx.created_at,
            )
            for tx in rows
        ]

    return AdminCustomerWalletDetailResponse(
        wallet=wallet_summary,
        recent_transactions=recent_txs,
    )


# ---------------------------------------------------------------------------
# Direct Customer Messaging via Bot
# ---------------------------------------------------------------------------

class AdminSendCustomerMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000, description="Message text (supports HTML tags)")


class AdminSendCustomerMessageResponse(BaseModel):
    success: bool
    customer_id: int
    telegram_user_id: int
    sent_at: datetime


@router.post(
    "/{customer_id}/message",
    response_model=AdminSendCustomerMessageResponse,
    summary="Send direct message to a customer via the Telegram bot",
)
def send_customer_message(
    customer_id: int,
    body: AdminSendCustomerMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> AdminSendCustomerMessageResponse:
    user = db.get(User, customer_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    if user.is_bot_blocked:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot send message: Customer has blocked the bot or deleted the chat.",
        )

    client = TelegramClient(settings)
    now = datetime.now(UTC)
    try:
        client.send_message(user.telegram_user_id, body.message)
    except TelegramApiError as exc:
        err_str = str(exc).lower()
        if "blocked" in err_str or "deactivated" in err_str:
            user.is_bot_blocked = True
            user.blocked_at = now
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Delivery failed: Customer has blocked the bot or deactivated account. Status updated to Blocked.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Telegram delivery failed: {exc}",
        )

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="ADMIN_SEND_CUSTOMER_MESSAGE",
        resource_type="customer",
        resource_id=str(customer_id),
        details={
            "telegram_user_id": user.telegram_user_id,
            "message_preview": body.message[:200],
        },
        ip_address=_get_client_ip(request),
    )

    return AdminSendCustomerMessageResponse(
        success=True,
        customer_id=user.id,
        telegram_user_id=user.telegram_user_id,
        sent_at=now,
    )


