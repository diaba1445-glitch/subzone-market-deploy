from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, Giveaway, GiveawayAttemptNotificationSettings, GiveawayNotificationSettings, GiveawayTicket, GiveawayWinner, User
from ..services.admin_audit import log_admin_audit
from ..services.giveaway_service import GiveawayService, MIN_TICKETS, MAX_TICKETS, MIN_WINNERS, MAX_WINNERS
from ..state_machine import GiveawayStatus, InvalidTransition, validate_giveaway_transition

router = APIRouter(prefix="/api/v1/admin/giveaways", tags=["Admin Giveaways"])

# NOTE: There is NO admin draw/winner-selection endpoint.
# Winners are cryptographically pre-selected at giveaway creation time (tickets marked is_winner=True).
# Admin role is lifecycle management only.


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class AdminGiveawayListItem(BaseModel):
    id: int
    name: str
    status: str
    prize_type: str = "PRODUCT"
    product_id: int | None = None
    product_name: str | None = None
    winner_message: str | None = None
    auto_broadcast_winners: bool = True
    cooldown_seconds: int = 3600
    bonus_cooldown_seconds: int = 300
    ticket_count: int
    winner_count: int
    winners_claimed: int
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AdminGiveawayListResponse(BaseModel):
    items: list[AdminGiveawayListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminGiveawayStatisticsResponse(BaseModel):
    total_tickets: int
    winner_count: int
    claimed_winners: int
    remaining_prizes: int
    total_attempts: int
    unique_participants: int
    losses: int
    wins: int
    already_claimed: int
    win_probability_percent: float


class AdminGiveawayDetailResponse(BaseModel):
    id: int
    name: str
    description: str | None
    status: str
    prize_type: str = "PRODUCT"
    product_id: int | None = None
    product_name: str | None = None
    winner_message: str | None = None
    auto_broadcast_winners: bool = True
    cooldown_seconds: int = 3600
    bonus_cooldown_seconds: int = 300
    ticket_count: int
    winner_count: int
    winning_ticket_numbers: list[int] = Field(default_factory=list, description="Pre-selected winning ticket numbers")
    starts_at: datetime | None
    ends_at: datetime | None
    ended_at: datetime | None
    created_by: int | None
    created_at: datetime
    updated_at: datetime
    statistics: AdminGiveawayStatisticsResponse
    allowed_transitions: list[str]


class AdminGiveawayTicketItem(BaseModel):
    id: int
    number: int
    is_winner: bool
    is_claimed: bool
    claimed_by_user_id: int | None = None
    claimed_by_username: str | None = None
    claimed_by_telegram_id: int | None = None
    claimed_at: datetime | None = None


class AdminGiveawayTicketsResponse(BaseModel):
    giveaway_id: int
    tickets: list[AdminGiveawayTicketItem]
    winning_ticket_numbers: list[int]
    total: int


class AdminGiveawayCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    prize_type: str = Field(default="PRODUCT", description="PRODUCT or CUSTOM_MESSAGE")
    product_id: int | None = Field(default=None)
    winner_message: str | None = Field(default=None, max_length=2000)
    auto_broadcast_winners: bool = Field(default=True, description="Mass DM all bot users when a ticket wins")
    ticket_count: int = Field(..., ge=MIN_TICKETS, le=MAX_TICKETS)
    winner_count: int = Field(..., ge=MIN_WINNERS, le=MAX_WINNERS)
    cooldown_seconds: int = Field(default=3600, ge=60, le=86400, description="Free turn cooldown in seconds (60 to 86400)")
    bonus_cooldown_seconds: int = Field(default=300, ge=0, le=3600, description="Bonus ticket cooldown in seconds (0 to 3600)")
    description: str | None = Field(default=None, max_length=2000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class AdminGiveawayCooldownUpdateRequest(BaseModel):
    cooldown_seconds: int | None = Field(default=None, ge=60, le=86400, description="Free turn cooldown in seconds (60 to 86400)")
    bonus_cooldown_seconds: int | None = Field(default=None, ge=0, le=3600, description="Bonus ticket cooldown in seconds (0 to 3600)")


class AdminGiveawayPatchRequest(BaseModel):
    action: str = Field(
        ...,
        description="Lifecycle action: activate | schedule | pause | resume | cancel | end",
    )
    starts_at: datetime | None = Field(default=None, description="Required when action=schedule")


class AdminGiveawayWinnerItem(BaseModel):
    id: int
    user_id: int
    telegram_user_id: int | None
    username: str | None
    ticket_id: int
    fulfillment_status: str
    order_id: int | None
    won_at: datetime


class AdminGiveawayWinnersResponse(BaseModel):
    giveaway_id: int
    winners: list[AdminGiveawayWinnerItem]
    total: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _allowed_transitions(gw: Giveaway) -> list[str]:
    from ..state_machine import GIVEAWAY_ALLOWED_TRANSITIONS
    try:
        current = GiveawayStatus(gw.status)
        return sorted(t.value for t in GIVEAWAY_ALLOWED_TRANSITIONS.get(current, set()))
    except ValueError:
        return []


def _build_list_item(gw: Giveaway, winners_claimed: int) -> AdminGiveawayListItem:
    return AdminGiveawayListItem(
        id=gw.id,
        name=gw.name,
        status=gw.status,
        prize_type=gw.prize_type or "PRODUCT",
        product_id=gw.product_id,
        product_name=gw.product.display_name if gw.product else "",
        winner_message=gw.winner_message,
        auto_broadcast_winners=getattr(gw, "auto_broadcast_winners", True),
        cooldown_seconds=getattr(gw, "cooldown_seconds", 3600) or 3600,
        bonus_cooldown_seconds=getattr(gw, "bonus_cooldown_seconds", 300) if getattr(gw, "bonus_cooldown_seconds", None) is not None else 300,
        ticket_count=gw.ticket_count,
        winner_count=gw.winner_count,
        winners_claimed=winners_claimed,
        starts_at=gw.starts_at,
        ends_at=gw.ends_at,
        created_at=gw.created_at,
        updated_at=gw.updated_at,
    )


def _build_detail_response(gw: Giveaway, stats: Any, db: Session | None = None) -> AdminGiveawayDetailResponse:
    winning_numbers: list[int] = []
    if db is not None:
        winning_numbers = list(
            db.scalars(
                select(GiveawayTicket.number)
                .where(GiveawayTicket.giveaway_id == gw.id, GiveawayTicket.is_winner.is_(True))
                .order_by(GiveawayTicket.number.asc())
            )
        )
    elif hasattr(gw, "tickets") and gw.tickets:
        winning_numbers = sorted([t.number for t in gw.tickets if t.is_winner])

    return AdminGiveawayDetailResponse(
        id=gw.id,
        name=gw.name,
        description=gw.description,
        status=gw.status,
        prize_type=gw.prize_type or "PRODUCT",
        product_id=gw.product_id,
        product_name=gw.product.display_name if gw.product else "",
        winner_message=gw.winner_message,
        auto_broadcast_winners=getattr(gw, "auto_broadcast_winners", True),
        cooldown_seconds=getattr(gw, "cooldown_seconds", 3600) or 3600,
        bonus_cooldown_seconds=getattr(gw, "bonus_cooldown_seconds", 300) if getattr(gw, "bonus_cooldown_seconds", None) is not None else 300,
        ticket_count=gw.ticket_count,
        winner_count=gw.winner_count,
        winning_ticket_numbers=winning_numbers,
        starts_at=gw.starts_at,
        ends_at=gw.ends_at,
        ended_at=gw.ended_at,
        created_by=gw.created_by,
        created_at=gw.created_at,
        updated_at=gw.updated_at,
        statistics=AdminGiveawayStatisticsResponse(
            total_tickets=stats.total_tickets,
            winner_count=stats.winner_count,
            claimed_winners=stats.claimed_winners,
            remaining_prizes=stats.remaining_prizes,
            total_attempts=stats.total_attempts,
            unique_participants=stats.unique_participants,
            losses=stats.losses,
            wins=stats.wins,
            already_claimed=stats.already_claimed,
            win_probability_percent=stats.win_probability_percent,
        ),
        allowed_transitions=_allowed_transitions(gw),
    )


def _winners_claimed_map(db: Session, giveaway_ids: list[int]) -> dict[int, int]:
    if not giveaway_ids:
        return {}
    rows = db.execute(
        select(GiveawayWinner.giveaway_id, func.count(GiveawayWinner.id).label("cnt"))
        .where(GiveawayWinner.giveaway_id.in_(giveaway_ids))
        .group_by(GiveawayWinner.giveaway_id)
    ).all()
    return {r.giveaway_id: r.cnt for r in rows}


_ACTION_AUDIT_MAP = {
    "activate": "GIVEAWAY_ACTIVATED",
    "schedule": "GIVEAWAY_SCHEDULED",
    "pause": "GIVEAWAY_PAUSED",
    "resume": "GIVEAWAY_RESUMED",
    "cancel": "GIVEAWAY_CANCELLED",
    "end": "GIVEAWAY_ENDED",
}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("", response_model=AdminGiveawayListResponse, summary="List giveaways (paginated)")
def list_giveaways(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    status: str | None = Query(default=None, description="Filter by GiveawayStatus"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayListResponse:
    q = select(Giveaway)
    if status:
        q = q.where(Giveaway.status == status)
    q = q.order_by(Giveaway.created_at.desc())

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size))
    offset = (page - 1) * page_size

    gws = list(db.scalars(q.offset(offset).limit(page_size)))
    if not gws:
        return AdminGiveawayListResponse(items=[], total=total, page=page, page_size=page_size, total_pages=total_pages)

    claimed_map = _winners_claimed_map(db, [g.id for g in gws])
    items = [_build_list_item(g, claimed_map.get(g.id, 0)) for g in gws]
    return AdminGiveawayListResponse(items=items, total=total, page=page, page_size=page_size, total_pages=total_pages)


@router.get("/{giveaway_id}", response_model=AdminGiveawayDetailResponse, summary="Get giveaway detail with statistics")
def get_giveaway(
    giveaway_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayDetailResponse:
    svc = GiveawayService(db)
    gw = svc.get_giveaway(giveaway_id)
    if gw is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Giveaway not found")

    stats = svc.get_giveaway_statistics(giveaway_id)
    return _build_detail_response(gw, stats, db)


@router.post("", response_model=AdminGiveawayDetailResponse, status_code=status.HTTP_201_CREATED,
             summary="Create giveaway campaign")
def create_giveaway(
    body: AdminGiveawayCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayDetailResponse:
    """Create a new Giveaway. Tickets are cryptographically pre-generated. No admin draw exists."""
    svc = GiveawayService(db)
    try:
        gw = svc.create_giveaway(
            name=body.name,
            product_id=body.product_id,
            ticket_count=body.ticket_count,
            winner_count=body.winner_count,
            description=body.description,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            created_by=admin.id,
            prize_type=body.prize_type,
            winner_message=body.winner_message,
            auto_broadcast_winners=body.auto_broadcast_winners,
            cooldown_seconds=body.cooldown_seconds,
            bonus_cooldown_seconds=body.bonus_cooldown_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    log_admin_audit(
        db,
        action="GIVEAWAY_CREATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway",
        resource_id=str(gw.id),
        details={"name": gw.name, "prize_type": gw.prize_type, "product_id": gw.product_id, "ticket_count": gw.ticket_count, "winner_count": gw.winner_count, "auto_broadcast_winners": gw.auto_broadcast_winners, "cooldown_seconds": gw.cooldown_seconds, "bonus_cooldown_seconds": gw.bonus_cooldown_seconds},
        ip_address=_get_client_ip(request),
    )

    stats = svc.get_giveaway_statistics(gw.id)
    return _build_detail_response(gw, stats, db)


@router.patch("/{giveaway_id}", response_model=AdminGiveawayDetailResponse, summary="Giveaway lifecycle transition")
def patch_giveaway(
    giveaway_id: int,
    body: AdminGiveawayPatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayDetailResponse:
    """Execute a lifecycle transition. Uses existing GiveawayService methods. No direct status mutation."""
    svc = GiveawayService(db)
    gw = svc.get_giveaway(giveaway_id)
    if gw is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Giveaway not found")

    action = body.action.lower()
    audit_action = _ACTION_AUDIT_MAP.get(action)
    if audit_action is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown action: {action}. Valid actions: {list(_ACTION_AUDIT_MAP.keys())}",
        )

    old_status = gw.status
    try:
        if action == "activate":
            gw = svc.activate_giveaway(giveaway_id, admin_user_id=admin.id)
        elif action == "schedule":
            if body.starts_at is None:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="starts_at is required for schedule action")
            gw = svc.schedule_giveaway(giveaway_id, starts_at=body.starts_at, admin_user_id=admin.id)
        elif action == "pause":
            gw = svc.pause_giveaway(giveaway_id, admin_user_id=admin.id)
        elif action == "resume":
            gw = svc.resume_giveaway(giveaway_id, admin_user_id=admin.id)
        elif action == "cancel":
            gw = svc.cancel_giveaway(giveaway_id, admin_user_id=admin.id)
        elif action == "end":
            gw = svc.end_giveaway(giveaway_id, admin_user_id=admin.id)
    except InvalidTransition as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "GIVEAWAY_INVALID_TRANSITION",
                "message": str(exc),
                "current_status": old_status,
                "requested_action": action,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    log_admin_audit(
        db,
        action=audit_action,
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway",
        resource_id=str(giveaway_id),
        details={"old_status": old_status, "new_status": gw.status, "action": action},
        ip_address=_get_client_ip(request),
    )

    stats = svc.get_giveaway_statistics(gw.id)
    return _build_detail_response(gw, stats, db)


@router.patch("/{giveaway_id}/cooldowns", response_model=AdminGiveawayDetailResponse, summary="Update giveaway cooldown configuration")
def update_giveaway_cooldowns_endpoint(
    giveaway_id: int,
    body: AdminGiveawayCooldownUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayDetailResponse:
    """Atomically update free turn and/or bonus ticket cooldown amounts for a giveaway campaign."""
    svc = GiveawayService(db)
    try:
        gw = svc.update_giveaway_cooldowns(
            giveaway_id=giveaway_id,
            cooldown_seconds=body.cooldown_seconds,
            bonus_cooldown_seconds=body.bonus_cooldown_seconds,
            admin_user_id=admin.id if admin.id != 0 else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    log_admin_audit(
        db,
        action="GIVEAWAY_COOLDOWNS_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway",
        resource_id=str(giveaway_id),
        details={
            "cooldown_seconds": gw.cooldown_seconds,
            "bonus_cooldown_seconds": gw.bonus_cooldown_seconds,
        },
        ip_address=_get_client_ip(request),
    )

    stats = svc.get_giveaway_statistics(gw.id)
    return _build_detail_response(gw, stats, db)


@router.get("/{giveaway_id}/winners", response_model=AdminGiveawayWinnersResponse, summary="List giveaway winners")
def list_giveaway_winners(
    giveaway_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayWinnersResponse:
    svc = GiveawayService(db)
    gw = svc.get_giveaway(giveaway_id)
    if gw is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Giveaway not found")

    winner_rows = list(db.scalars(
        select(GiveawayWinner)
        .where(GiveawayWinner.giveaway_id == giveaway_id)
        .order_by(GiveawayWinner.won_at.asc())
    ))

    items = []
    for w in winner_rows:
        user = db.get(User, w.user_id)
        items.append(AdminGiveawayWinnerItem(
            id=w.id,
            user_id=w.user_id,
            telegram_user_id=user.telegram_user_id if user else None,
            username=user.username if user else None,
            ticket_id=w.ticket_id,
            fulfillment_status=w.fulfillment_status,
            order_id=w.order_id,
            won_at=w.won_at,
        ))

    return AdminGiveawayWinnersResponse(giveaway_id=giveaway_id, winners=items, total=len(items))


@router.get("/{giveaway_id}/tickets", response_model=AdminGiveawayTicketsResponse, summary="List all giveaway tickets with winner and claim status")
def list_giveaway_tickets(
    giveaway_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminGiveawayTicketsResponse:
    svc = GiveawayService(db)
    gw = svc.get_giveaway(giveaway_id)
    if gw is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Giveaway not found")

    ticket_rows = list(
        db.scalars(
            select(GiveawayTicket)
            .where(GiveawayTicket.giveaway_id == giveaway_id)
            .order_by(GiveawayTicket.number.asc())
        )
    )

    items = []
    winning_numbers = []
    for t in ticket_rows:
        if t.is_winner:
            winning_numbers.append(t.number)
        user = db.get(User, t.claimed_by_user_id) if t.claimed_by_user_id else None
        items.append(
            AdminGiveawayTicketItem(
                id=t.id,
                number=t.number,
                is_winner=t.is_winner,
                is_claimed=t.claimed_by_user_id is not None,
                claimed_by_user_id=t.claimed_by_user_id,
                claimed_by_username=user.username if user else None,
                claimed_by_telegram_id=user.telegram_user_id if user else None,
                claimed_at=t.claimed_at,
            )
        )

    return AdminGiveawayTicketsResponse(
        giveaway_id=giveaway_id,
        tickets=items,
        winning_ticket_numbers=winning_numbers,
        total=len(items),
    )


# ---------------------------------------------------------------------------
# Giveaway Notification Settings
# ---------------------------------------------------------------------------

class GiveawayNotificationSettingsResponse(BaseModel):
    enabled: bool
    updated_at: datetime
    updated_by: str


class GiveawayNotificationSettingsUpdateRequest(BaseModel):
    enabled: bool | None = None


@router.get(
    "/notifications/settings",
    response_model=GiveawayNotificationSettingsResponse,
    summary="Get giveaway admin notification settings",
)
def get_giveaway_notification_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> GiveawayNotificationSettingsResponse:
    """Return the current giveaway notification on/off toggle state."""
    from ..services.giveaway_notifications import GiveawayNotificationSettingsService
    svc = GiveawayNotificationSettingsService(db)
    s = svc.get_settings()
    return GiveawayNotificationSettingsResponse(
        enabled=s.enabled,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


# ---------------------------------------------------------------------------
# Giveaway Attempt Notification Settings
# ---------------------------------------------------------------------------

class GiveawayAttemptNotificationSettingsResponse(BaseModel):
    enabled: bool
    topic_thread_id: int | None
    topic_name: str
    updated_at: datetime
    updated_by: str


class GiveawayAttemptNotificationSettingsUpdateRequest(BaseModel):
    enabled: bool | None = None
    topic_thread_id: int | None = None
    topic_name: str | None = None


@router.get(
    "/attempt-notifications/settings",
    response_model=GiveawayAttemptNotificationSettingsResponse,
    summary="Get giveaway per-attempt admin notification settings",
)
def get_giveaway_attempt_notification_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> GiveawayAttemptNotificationSettingsResponse:
    """Return the current giveaway ticket-attempt notification configuration."""
    from ..services.giveaway_notifications import GiveawayAttemptNotificationSettingsService
    s = GiveawayAttemptNotificationSettingsService(db).get_settings()
    return GiveawayAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.patch(
    "/attempt-notifications/settings",
    response_model=GiveawayAttemptNotificationSettingsResponse,
    summary="Update giveaway per-attempt admin notification settings",
)
def update_giveaway_attempt_notification_settings(
    body: GiveawayAttemptNotificationSettingsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> GiveawayAttemptNotificationSettingsResponse:
    """Enable or disable per-ticket-pick admin notifications, or update the Telegram Forum Topic."""
    from ..services.giveaway_notifications import GiveawayAttemptNotificationSettingsService
    svc = GiveawayAttemptNotificationSettingsService(db)
    updated_by = admin.username or f"admin_{admin.id}"
    s = svc.update_settings(
        enabled=body.enabled,
        topic_thread_id=body.topic_thread_id,
        topic_name=body.topic_name,
        updated_by=updated_by,
    )
    log_admin_audit(
        db=db,
        action="GIVEAWAY_ATTEMPT_NOTIFICATION_SETTINGS_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway_attempt_notification_settings",
        resource_id="1",
        details={"enabled": s.enabled, "topic_thread_id": s.topic_thread_id, "topic_name": s.topic_name},
    )
    return GiveawayAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.post(
    "/attempt-notifications/sync-topic",
    response_model=GiveawayAttemptNotificationSettingsResponse,
    summary="Create or sync the Giveaway Attempts Forum Topic",
)
def sync_giveaway_attempt_notification_topic(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> GiveawayAttemptNotificationSettingsResponse:
    """Idempotently create the Giveaway Attempts Forum Topic in the support Telegram group."""
    from ..config import get_settings
    from ..support_bot import SupportTelegramClient
    from ..services.giveaway_notifications import GiveawayAttemptNotificationSettingsService
    app_settings = get_settings()
    chat_id = app_settings.effective_support_group_chat_id()
    if not chat_id:
        raise HTTPException(status_code=400, detail="No support group chat ID configured.")
    token = app_settings.support_bot_token or app_settings.telegram_bot_token
    if not token:
        raise HTTPException(status_code=400, detail="No Telegram bot token configured.")
    svc = GiveawayAttemptNotificationSettingsService(db)
    support_client = SupportTelegramClient(token)
    updated_by = admin.username or f"admin_{admin.id}"
    svc.sync_or_create_topic(support_client, chat_id, updated_by=updated_by)
    s = svc.get_settings()
    log_admin_audit(
        db=db,
        action="GIVEAWAY_ATTEMPT_NOTIFICATION_TOPIC_SYNCED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway_attempt_notification_settings",
        resource_id="1",
        details={"topic_thread_id": s.topic_thread_id, "topic_name": s.topic_name},
    )
    return GiveawayAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )

@router.patch(
    "/notifications/settings",
    response_model=GiveawayNotificationSettingsResponse,
    summary="Update giveaway admin notification settings",
)
def update_giveaway_notification_settings(
    body: GiveawayNotificationSettingsUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> GiveawayNotificationSettingsResponse:
    """Enable or disable admin giveaway event notifications.

    When disabled, all giveaway lifecycle events (CREATED, WINNER_SELECTED,
    PRIZE_DELIVERED, PRIZE_DELIVERY_FAILED, COMPLETED, CANCELLED) are silently
    skipped — no NotificationDelivery rows are created.
    """
    from ..services.giveaway_notifications import GiveawayNotificationSettingsService
    svc = GiveawayNotificationSettingsService(db)
    updated_by = admin.username or f"admin_{admin.id}"
    s = svc.update_settings(
        enabled=body.enabled,
        updated_by=updated_by,
    )
    log_admin_audit(
        db=db,
        action="GIVEAWAY_NOTIFICATION_SETTINGS_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="giveaway_notification_settings",
        resource_id="1",
        details={"enabled": s.enabled},
    )
    return GiveawayNotificationSettingsResponse(
        enabled=s.enabled,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )

