"""Admin API Router for Luck Event / Instant Prize Engine Governance.

Wallet Economy v2.7 — Phase 5 (Revision 6 Aligned).
Provides administrative lifecycle management, configuration governance, attempt auditing,
statistics, and invariant reconciliation for LuckEvent records.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin, require_admin, require_superadmin
from ..db import get_db
from ..models import AdminUser, LuckAttemptNotificationSettings, LuckEvent, LuckEventAttempt, utc_now
from ..services.admin_audit import log_admin_audit
from ..services.luck_reconciliation import LuckReconciliationService
from ..services.luck_service import (
    InvalidConfigurationError,
    InvalidLuckEventStateError,
    LuckEventNotFoundError,
    LuckEventService,
    TERMINAL_STATUSES,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/luck-events", tags=["Admin Luck Events"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _format_diff_val(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return str(val.quantize(Decimal("0.01")))
    if isinstance(val, datetime):
        dt = val if val.tzinfo is not None else val.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    if isinstance(val, (int, bool, str, dict, list)):
        return val
    return str(val)


def _compute_diff(old_dict: dict[str, Any], new_dict: dict[str, Any]) -> dict[str, Any]:
    changed: dict[str, Any] = {}
    for k, new_v in new_dict.items():
        if k in old_dict:
            old_v = old_dict[k]
            formatted_old = _format_diff_val(old_v)
            formatted_new = _format_diff_val(new_v)
            if formatted_old != formatted_new:
                changed[k] = {"old": formatted_old, "new": formatted_new}
    return changed


def _normalize_dt(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _validate_concurrency_token(expected: datetime, actual: datetime) -> None:
    norm_expected = _normalize_dt(expected)
    norm_actual = _normalize_dt(actual)
    if norm_expected != norm_actual:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent modification detected. The event was updated by another operation.",
            headers={"X-Error-Code": "LUCK_EVENT_CONCURRENT_MODIFICATION"},
        )


# ---------------------------------------------------------------------------
# Request & Response Schemas
# ---------------------------------------------------------------------------

class LuckEventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    ticket_cost: int = Field(..., gt=0)
    prize_amount: Decimal = Field(..., gt=0)
    budget_cap: Decimal = Field(..., gt=0)
    win_probability_basis_points: int = Field(..., ge=1, le=10000)
    currency: str = Field(default="EGP")
    max_winners: int | None = Field(default=None, gt=0)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    description: str | None = None
    metadata: dict[str, Any] | None = None

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if v != "EGP":
            raise ValueError("Unsupported currency. Only EGP is supported.")
        return v


class LuckEventUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_updated_at: datetime = Field(
        ...,
        description="Optimistic concurrency token matching event.updated_at",
    )
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    metadata: dict[str, Any] | None = None
    ticket_cost: int | None = Field(default=None, gt=0)
    prize_amount: Decimal | None = Field(default=None, gt=0)
    currency: str | None = None
    win_probability_basis_points: int | None = Field(default=None, ge=1, le=10000)
    budget_cap: Decimal | None = Field(default=None, gt=0)
    max_winners: int | None = Field(default=None, gt=0)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("currency")
    @classmethod
    def validate_currency_opt(cls, v: str | None) -> str | None:
        if v is not None and v != "EGP":
            raise ValueError("Unsupported currency. Only EGP is supported.")
        return v


class LuckEventAdminResponse(BaseModel):
    id: int
    name: str
    description: str | None
    status: str
    ticket_cost: int
    prize_amount: Decimal
    currency: str
    win_probability_basis_points: int
    budget_cap: Decimal
    distributed_budget: Decimal
    remaining_budget: Decimal
    max_winners: int | None
    winners_count: int
    remaining_capacity: int | None
    has_attempts: bool
    starts_at: datetime | None
    ends_at: datetime | None
    metadata: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LuckEventListResponse(BaseModel):
    items: list[LuckEventAdminResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class LuckEventAttemptAdminResponse(BaseModel):
    id: int
    attempt_id: str
    customer_id: int
    is_win: bool
    prize_credited: Decimal
    tickets_burned: int
    currency: str
    ticket_id: int
    wallet_tx_id: int | None
    rng_roll: int | None
    threshold: int | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LuckEventAttemptsListResponse(BaseModel):
    items: list[LuckEventAttemptAdminResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class LuckEventStatisticsResponse(BaseModel):
    event_id: int
    total_attempts: int
    unique_players: int
    winning_attempts: int
    losing_attempts: int
    total_tickets_burned: int
    total_prize_credited: Decimal
    actual_win_rate: float | None
    expected_win_rate: float | None
    budget_burn_rate: float
    winner_capacity_utilization: float | None


class LuckInvariantResultSchema(BaseModel):
    invariant_number: int
    name: str
    passed: bool
    details: str
    expected: Any = None
    actual: Any = None


class LuckEventReconciliationResponse(BaseModel):
    event_id: int
    is_valid: bool
    total_attempts: int
    winning_attempts: int
    losing_attempts: int
    reconciled_at: datetime
    errors: list[str]
    checks: list[LuckInvariantResultSchema]


def _build_event_response(event: LuckEvent, has_attempts: bool) -> LuckEventAdminResponse:
    remaining_budget = max(Decimal("0.00"), event.budget_cap - event.distributed_budget)
    remaining_capacity = (
        max(0, event.max_winners - event.winners_count)
        if event.max_winners is not None
        else None
    )
    return LuckEventAdminResponse(
        id=event.id,
        name=event.name,
        description=event.description,
        status=event.status,
        ticket_cost=event.ticket_cost,
        prize_amount=event.prize_amount,
        currency=event.currency,
        win_probability_basis_points=event.win_probability_basis_points,
        budget_cap=event.budget_cap,
        distributed_budget=event.distributed_budget,
        remaining_budget=remaining_budget,
        max_winners=event.max_winners,
        winners_count=event.winners_count,
        remaining_capacity=remaining_capacity,
        has_attempts=has_attempts,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        metadata=event.metadata_,
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("", response_model=LuckEventListResponse)
async def list_luck_events(
    admin: require_admin,
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=128),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> LuckEventListResponse:
    """List luck events with optional status filtering, search, and pagination."""
    query = select(LuckEvent)
    if status_filter:
        query = query.where(LuckEvent.status == status_filter.upper())
    if search:
        query = query.where(LuckEvent.name.ilike(f"%{search.strip()}%"))

    total_query = select(func.count()).select_from(query.subquery())
    total = db.scalar(total_query) or 0

    offset = (page - 1) * page_size
    events = (
        db.scalars(
            query.order_by(LuckEvent.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
        .all()
    )

    if not events:
        return LuckEventListResponse(
            items=[],
            total=total,
            page=page,
            page_size=page_size,
            total_pages=0,
        )

    # Batch check has_attempts for retrieved events (prevents N+1)
    event_ids = [e.id for e in events]
    attempts_subq = (
        db.query(LuckEventAttempt.event_id)
        .filter(LuckEventAttempt.event_id.in_(event_ids))
        .distinct()
        .all()
    )
    events_with_attempts = {row[0] for row in attempts_subq}

    items = [
        _build_event_response(e, e.id in events_with_attempts)
        for e in events
    ]
    total_pages = (total + page_size - 1) // page_size

    return LuckEventListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=LuckEventAdminResponse, status_code=status.HTTP_201_CREATED)
async def create_luck_event(
    body: LuckEventCreateRequest,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Create a new Luck Event in DRAFT status. Superadmin only."""
    if body.currency != "EGP":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unsupported currency. Only EGP is supported.",
            headers={"X-Error-Code": "UNSUPPORTED_CURRENCY"},
        )
    if body.budget_cap < body.prize_amount:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="budget_cap must be greater than or equal to prize_amount.",
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_CONFIGURATION"},
        )
    if body.starts_at and body.ends_at and body.starts_at >= body.ends_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="starts_at must be strictly before ends_at.",
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_CONFIGURATION"},
        )

    svc = LuckEventService(db)
    try:
        # Create event via domain service (flushes only)
        event = svc.create_event(
            name=body.name,
            ticket_cost=body.ticket_cost,
            prize_amount=body.prize_amount,
            budget_cap=body.budget_cap,
            win_probability_basis_points=body.win_probability_basis_points,
            currency="EGP",
            max_winners=body.max_winners,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            description=body.description,
            metadata=body.metadata,
            initial_status="DRAFT",
        )

        audit_details = {
            "name": event.name,
            "ticket_cost": event.ticket_cost,
            "prize_amount": str(event.prize_amount),
            "budget_cap": str(event.budget_cap),
            "win_probability_basis_points": event.win_probability_basis_points,
            "currency": event.currency,
            "max_winners": event.max_winners,
            "status": "DRAFT",
            "starts_at": event.starts_at.isoformat() if event.starts_at else None,
            "ends_at": event.ends_at.isoformat() if event.ends_at else None,
        }

        # Caller-managed atomic audit flush
        log_admin_audit(
            db,
            action="LUCK_EVENT_CREATED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details=audit_details,
            ip_address=_get_client_ip(request),
            commit=False,
        )

        # Single router-owned commit
        db.commit()
        return _build_event_response(event, has_attempts=False)
    except HTTPException:
        db.rollback()
        raise
    except InvalidConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_CONFIGURATION"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_create_failed admin=%s exc=%s", admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


@router.get("/{id}", response_model=LuckEventAdminResponse)
async def get_luck_event(
    id: int,
    admin: require_admin,
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """View details of a luck event."""
    event = db.get(LuckEvent, id)
    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Luck event with ID {id} not found.",
            headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
        )

    has_attempts = (
        db.scalar(
            select(func.count(LuckEventAttempt.id))
            .where(LuckEventAttempt.event_id == id)
            .limit(1)
        )
        or 0
    ) > 0

    return _build_event_response(event, has_attempts)


@router.patch("/{id}", response_model=LuckEventAdminResponse)
async def update_luck_event_configuration(
    id: int,
    body: LuckEventUpdateRequest,
    request: Request,
    admin: require_admin,
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Update event configuration or presentation fields with optimistic concurrency."""
    # RBAC Tier 1 (Financial) & Tier 2 (Operational/Time) check:
    financial_fields = [
        "ticket_cost",
        "prize_amount",
        "currency",
        "win_probability_basis_points",
        "budget_cap",
        "max_winners",
    ]
    time_fields = ["starts_at", "ends_at"]
    req_dict = body.model_dump(exclude_unset=True)

    has_financial_mutation = any(f in req_dict for f in financial_fields)
    has_time_mutation = any(f in req_dict for f in time_fields)

    if (has_financial_mutation or has_time_mutation) and admin.role != "superadmin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin role required to modify financial or schedule parameters.",
            headers={"X-Error-Code": "FORBIDDEN"},
        )

    svc = LuckEventService(db)
    try:
        # Acquire Rank 3 row lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # 1. Validate optimistic concurrency token under Rank 3 lock
        _validate_concurrency_token(body.expected_updated_at, event.updated_at)

        # 2. Terminal state guard
        if event.status in TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot configure event in terminal state '{event.status}'.",
                headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
            )

        # 3. Inspect attempts presence under lock
        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0

        # 4. Enforce router-only time rules
        if has_attempts and event.status in {"ACTIVE", "PAUSED"}:
            if "starts_at" in req_dict and body.starts_at != event.starts_at:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="starts_at is immutable once customer attempts exist.",
                    headers={"X-Error-Code": "IMMUTABLE_FIELD_CONFLICT"},
                )
            if "ends_at" in req_dict and body.ends_at is not None:
                now = utc_now()
                norm_new_ends = _normalize_dt(body.ends_at)
                if event.ends_at is not None:
                    norm_current_ends = _normalize_dt(event.ends_at)
                    if norm_new_ends <= norm_current_ends:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="ends_at can only be extended once customer attempts exist.",
                            headers={"X-Error-Code": "IMMUTABLE_FIELD_CONFLICT"},
                        )
                if norm_new_ends <= now:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="new ends_at must be strictly greater than current time.",
                        headers={"X-Error-Code": "LUCK_EVENT_TIME_WINDOW_EXPIRED"},
                    )

        # Snapshot before mutation
        old_snapshot = {
            "name": event.name,
            "description": event.description,
            "metadata": event.metadata_,
            "ticket_cost": event.ticket_cost,
            "prize_amount": event.prize_amount,
            "currency": event.currency,
            "win_probability_basis_points": event.win_probability_basis_points,
            "budget_cap": event.budget_cap,
            "max_winners": event.max_winners,
            "starts_at": event.starts_at,
            "ends_at": event.ends_at,
        }

        # Call domain service update_event_configuration (flushes only)
        svc.update_event_configuration(
            event_id=id,
            name=body.name,
            description=body.description,
            metadata=body.metadata,
            ticket_cost=body.ticket_cost,
            prize_amount=body.prize_amount,
            currency=body.currency,
            win_probability_basis_points=body.win_probability_basis_points,
            budget_cap=body.budget_cap,
            max_winners=body.max_winners,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
        )

        new_snapshot = {
            "name": event.name,
            "description": event.description,
            "metadata": event.metadata_,
            "ticket_cost": event.ticket_cost,
            "prize_amount": event.prize_amount,
            "currency": event.currency,
            "win_probability_basis_points": event.win_probability_basis_points,
            "budget_cap": event.budget_cap,
            "max_winners": event.max_winners,
            "starts_at": event.starts_at,
            "ends_at": event.ends_at,
        }

        diff = _compute_diff(old_snapshot, new_snapshot)
        if diff:
            log_admin_audit(
                db,
                action="LUCK_EVENT_UPDATED",
                admin_user_id=admin.id,
                resource_type="luck_event",
                resource_id=str(event.id),
                details={"changed_fields": diff},
                ip_address=_get_client_ip(request),
                commit=False,
            )
            db.commit()
        else:
            db.commit()

        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except InvalidConfigurationError as exc:
        db.rollback()
        err_msg = str(exc)
        if "immutable" in err_msg.lower() or "cannot be modified after attempts" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=err_msg,
                headers={"X-Error-Code": "IMMUTABLE_FIELD_CONFLICT"},
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=err_msg,
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_CONFIGURATION"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_patch_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update luck event configuration.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


# ---------------------------------------------------------------------------
# Lifecycle Endpoints (Delegating directly to LuckEventService)
# ---------------------------------------------------------------------------

@router.post("/{id}/activate", response_model=LuckEventAdminResponse)
async def activate_luck_event(
    id: int,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Activate a luck event. Superadmin only."""
    svc = LuckEventService(db)
    try:
        # Rank 3 lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # Same-state idempotency: if already ACTIVE, return HTTP 200 without duplicate audit
        if event.status == "ACTIVE":
            has_attempts = (
                db.scalar(
                    select(func.count(LuckEventAttempt.id))
                    .where(LuckEventAttempt.event_id == id)
                    .limit(1)
                )
                or 0
            ) > 0
            return _build_event_response(event, has_attempts)

        # Preconditions
        if event.currency != "EGP":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Only EGP luck events can be activated.",
                headers={"X-Error-Code": "UNSUPPORTED_CURRENCY"},
            )

        now = utc_now()
        if event.ends_at and now >= _normalize_dt(event.ends_at):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot activate an event whose time window has expired.",
                headers={"X-Error-Code": "LUCK_EVENT_TIME_WINDOW_EXPIRED"},
            )
        if event.starts_at and event.ends_at and event.starts_at >= event.ends_at:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="starts_at must be strictly before ends_at.",
                headers={"X-Error-Code": "INVALID_LUCK_EVENT_CONFIGURATION"},
            )

        # Reconciliation gate under Rank 3 lock in same transaction
        recon_report = LuckReconciliationService(db).reconcile_event(id)
        if not recon_report.is_valid:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Event fails invariant reconciliation and cannot be activated.",
                headers={"X-Error-Code": "RECONCILIATION_FAILED"},
            )

        old_status = event.status
        svc.update_status(id, "ACTIVE")

        log_admin_audit(
            db,
            action="LUCK_EVENT_ACTIVATED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details={
                "old_status": old_status,
                "new_status": "ACTIVE",
                "reconciliation_checked": True,
            },
            ip_address=_get_client_ip(request),
            commit=False,
        )

        db.commit()

        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0
        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_activate_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to activate luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


@router.post("/{id}/pause", response_model=LuckEventAdminResponse)
async def pause_luck_event(
    id: int,
    request: Request,
    admin: require_admin,
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Pause an active luck event. Emergency brake — available to any active admin."""
    svc = LuckEventService(db)
    try:
        # Rank 3 lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # Same-state idempotency: if already PAUSED, return HTTP 200 without duplicate audit
        if event.status == "PAUSED":
            has_attempts = (
                db.scalar(
                    select(func.count(LuckEventAttempt.id))
                    .where(LuckEventAttempt.event_id == id)
                    .limit(1)
                )
                or 0
            ) > 0
            return _build_event_response(event, has_attempts)

        old_status = event.status
        svc.update_status(id, "PAUSED")

        log_admin_audit(
            db,
            action="LUCK_EVENT_PAUSED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details={"old_status": old_status, "new_status": "PAUSED"},
            ip_address=_get_client_ip(request),
            commit=False,
        )

        db.commit()

        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0
        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_pause_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to pause luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


@router.post("/{id}/resume", response_model=LuckEventAdminResponse)
async def resume_luck_event(
    id: int,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Resume a paused luck event. Superadmin only."""
    svc = LuckEventService(db)
    try:
        # Rank 3 lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # Same-state idempotency: if already ACTIVE, return HTTP 200 without duplicate audit
        if event.status == "ACTIVE":
            has_attempts = (
                db.scalar(
                    select(func.count(LuckEventAttempt.id))
                    .where(LuckEventAttempt.event_id == id)
                    .limit(1)
                )
                or 0
            ) > 0
            return _build_event_response(event, has_attempts)

        # Resume time check: now < ends_at required
        now = utc_now()
        if event.ends_at and now >= _normalize_dt(event.ends_at):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot resume an event whose time window has expired.",
                headers={"X-Error-Code": "LUCK_EVENT_TIME_WINDOW_EXPIRED"},
            )

        # Reconciliation gate under Rank 3 lock in same transaction
        recon_report = LuckReconciliationService(db).reconcile_event(id)
        if not recon_report.is_valid:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Event fails invariant reconciliation and cannot be resumed.",
                headers={"X-Error-Code": "RECONCILIATION_FAILED"},
            )

        old_status = event.status
        svc.update_status(id, "ACTIVE")

        log_admin_audit(
            db,
            action="LUCK_EVENT_RESUMED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details={
                "old_status": old_status,
                "new_status": "ACTIVE",
                "reconciliation_checked": True,
            },
            ip_address=_get_client_ip(request),
            commit=False,
        )

        db.commit()

        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0
        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_resume_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to resume luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


@router.post("/{id}/complete", response_model=LuckEventAdminResponse)
async def complete_luck_event(
    id: int,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Manually complete a luck event. Superadmin only."""
    svc = LuckEventService(db)
    try:
        # Rank 3 lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # Same-state idempotency: if already COMPLETED, return HTTP 200 without duplicate audit
        if event.status == "COMPLETED":
            has_attempts = (
                db.scalar(
                    select(func.count(LuckEventAttempt.id))
                    .where(LuckEventAttempt.event_id == id)
                    .limit(1)
                )
                or 0
            ) > 0
            return _build_event_response(event, has_attempts)

        old_status = event.status
        svc.update_status(id, "COMPLETED")

        log_admin_audit(
            db,
            action="LUCK_EVENT_COMPLETED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details={"old_status": old_status, "new_status": "COMPLETED"},
            ip_address=_get_client_ip(request),
            commit=False,
        )

        db.commit()

        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0
        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_complete_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


@router.post("/{id}/archive", response_model=LuckEventAdminResponse)
async def archive_luck_event(
    id: int,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> LuckEventAdminResponse:
    """Archive a luck event (terminal tombstone). Superadmin only."""
    svc = LuckEventService(db)
    try:
        # Rank 3 lock
        event = svc.get_event_for_update(id)
        if not event:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Luck event with ID {id} not found.",
                headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
            )

        # Same-state idempotency: if already ARCHIVED, return HTTP 200 without duplicate audit
        if event.status == "ARCHIVED":
            has_attempts = (
                db.scalar(
                    select(func.count(LuckEventAttempt.id))
                    .where(LuckEventAttempt.event_id == id)
                    .limit(1)
                )
                or 0
            ) > 0
            return _build_event_response(event, has_attempts)

        old_status = event.status
        svc.update_status(id, "ARCHIVED")

        # Archive does not block on reconciliation; record audit fact that reconciliation was bypassed
        audit_details = {
            "old_status": old_status,
            "new_status": "ARCHIVED",
            "reconciliation_bypassed": True,
        }

        log_admin_audit(
            db,
            action="LUCK_EVENT_ARCHIVED",
            admin_user_id=admin.id,
            resource_type="luck_event",
            resource_id=str(event.id),
            details=audit_details,
            ip_address=_get_client_ip(request),
            commit=False,
        )

        db.commit()

        has_attempts = (
            db.scalar(
                select(func.count(LuckEventAttempt.id))
                .where(LuckEventAttempt.event_id == id)
                .limit(1)
            )
            or 0
        ) > 0
        return _build_event_response(event, has_attempts)
    except HTTPException:
        db.rollback()
        raise
    except InvalidLuckEventStateError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "INVALID_LUCK_EVENT_STATE"},
        )
    except Exception as exc:
        db.rollback()
        logger.error("luck_event_archive_failed id=%s admin=%s exc=%s", id, admin.id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to archive luck event.",
            headers={"X-Error-Code": "INTERNAL_ERROR"},
        )


# ---------------------------------------------------------------------------
# Diagnostics, Attempts & Statistics
# ---------------------------------------------------------------------------

@router.get("/{id}/attempts", response_model=LuckEventAttemptsListResponse)
async def list_luck_event_attempts(
    id: int,
    admin: require_admin,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    is_win: bool | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> LuckEventAttemptsListResponse:
    """List attempts for an event with pagination and RNG role-based masking."""
    event = db.get(LuckEvent, id)
    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Luck event with ID {id} not found.",
            headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
        )

    query = select(LuckEventAttempt).where(LuckEventAttempt.event_id == id)
    if is_win is not None:
        query = query.where(LuckEventAttempt.is_win == is_win)
    if customer_id is not None:
        query = query.where(LuckEventAttempt.customer_id == customer_id)

    total_query = select(func.count()).select_from(query.subquery())
    total = db.scalar(total_query) or 0

    offset = (page - 1) * page_size
    attempts = (
        db.scalars(
            query.order_by(LuckEventAttempt.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
        .all()
    )

    is_superadmin = admin.role == "superadmin"

    items = [
        LuckEventAttemptAdminResponse(
            id=a.id,
            attempt_id=a.attempt_id,
            customer_id=a.customer_id,
            is_win=a.is_win,
            prize_credited=a.prize_credited,
            tickets_burned=a.tickets_burned,
            currency=a.currency,
            ticket_id=a.ticket_id,
            wallet_tx_id=a.wallet_tx_id,
            rng_roll=a.rng_roll if is_superadmin else None,
            threshold=a.threshold if is_superadmin else None,
            created_at=a.created_at,
        )
        for a in attempts
    ]

    total_pages = (total + page_size - 1) // page_size if total > 0 else 0

    return LuckEventAttemptsListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{id}/statistics", response_model=LuckEventStatisticsResponse)
async def get_luck_event_statistics(
    id: int,
    admin: require_admin,
    db: Session = Depends(get_db),
) -> LuckEventStatisticsResponse:
    """Retrieve aggregate performance statistics for an event in a single round-trip."""
    event = db.get(LuckEvent, id)
    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Luck event with ID {id} not found.",
            headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
        )

    # Single aggregate SQL query across attempts (Zero N+1)
    stat_row = db.execute(
        select(
            func.count(LuckEventAttempt.id).label("total_attempts"),
            func.count(distinct(LuckEventAttempt.customer_id)).label("unique_players"),
            func.count(case((LuckEventAttempt.is_win.is_(True), 1))).label("winning_attempts"),
            func.count(case((LuckEventAttempt.is_win.is_(False), 1))).label("losing_attempts"),
            func.coalesce(func.sum(LuckEventAttempt.tickets_burned), 0).label("total_tickets_burned"),
            func.coalesce(func.sum(LuckEventAttempt.prize_credited), Decimal("0.00")).label("total_prize_credited"),
            func.coalesce(func.sum(LuckEventAttempt.probability_bps_snapshot), 0).label("sum_prob_bps_snapshot"),
        ).where(LuckEventAttempt.event_id == id)
    ).one()

    total_attempts = stat_row.total_attempts or 0
    unique_players = stat_row.unique_players or 0
    winning_attempts = stat_row.winning_attempts or 0
    losing_attempts = stat_row.losing_attempts or 0
    total_tickets_burned = stat_row.total_tickets_burned or 0
    total_prize_credited = Decimal(stat_row.total_prize_credited or 0)
    sum_prob_bps_snapshot = stat_row.sum_prob_bps_snapshot or 0

    if total_attempts == 0:
        actual_win_rate = None
        expected_win_rate = None
    else:
        actual_win_rate = round((winning_attempts / total_attempts) * 100.0, 4)
        expected_win_rate = round((sum_prob_bps_snapshot / total_attempts) / 100.0, 4)

    # Utilization metrics based on current event state
    budget_burn_rate = (
        round(float(event.distributed_budget / event.budget_cap * 100), 2)
        if event.budget_cap > 0
        else 0.0
    )
    winner_capacity_utilization = (
        round(float(event.winners_count / event.max_winners * 100), 2)
        if event.max_winners is not None and event.max_winners > 0
        else None
    )

    return LuckEventStatisticsResponse(
        event_id=event.id,
        total_attempts=total_attempts,
        unique_players=unique_players,
        winning_attempts=winning_attempts,
        losing_attempts=losing_attempts,
        total_tickets_burned=total_tickets_burned,
        total_prize_credited=total_prize_credited,
        actual_win_rate=actual_win_rate,
        expected_win_rate=expected_win_rate,
        budget_burn_rate=budget_burn_rate,
        winner_capacity_utilization=winner_capacity_utilization,
    )


@router.get("/{id}/reconciliation", response_model=LuckEventReconciliationResponse)
async def get_luck_event_reconciliation(
    id: int,
    admin: require_admin,
    db: Session = Depends(get_db),
) -> LuckEventReconciliationResponse:
    """Diagnostic read-only reconciliation report for an event. No lock acquired."""
    event = db.get(LuckEvent, id)
    if not event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Luck event with ID {id} not found.",
            headers={"X-Error-Code": "LUCK_EVENT_NOT_FOUND"},
        )

    report = LuckReconciliationService(db).reconcile_event(id)
    return LuckEventReconciliationResponse(
        event_id=report.event_id,
        is_valid=report.is_valid,
        total_attempts=report.total_attempts,
        winning_attempts=report.winning_attempts,
        losing_attempts=report.losing_attempts,
        reconciled_at=report.reconciled_at,
        errors=report.errors,
        checks=[
            LuckInvariantResultSchema(
                invariant_number=c.invariant_number,
                name=c.name,
                passed=c.passed,
                details=c.details,
                expected=str(c.expected) if c.expected is not None else None,
                actual=str(c.actual) if c.actual is not None else None,
            )
            for c in report.checks
        ],
    )


# ---------------------------------------------------------------------------
# Luck Event Attempt Notification Settings
# ---------------------------------------------------------------------------

class LuckAttemptNotificationSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    enabled: bool
    topic_thread_id: int | None
    topic_name: str
    updated_at: datetime
    updated_by: str


class LuckAttemptNotificationSettingsUpdateRequest(BaseModel):
    enabled: bool | None = None
    topic_thread_id: int | None = None
    topic_name: str | None = None


@router.get(
    "/attempt-notifications/settings",
    response_model=LuckAttemptNotificationSettingsResponse,
    summary="Get luck event per-attempt admin notification settings",
)
def get_luck_attempt_notification_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> LuckAttemptNotificationSettingsResponse:
    """Return the current luck event attempt notification configuration."""
    from ..services.luck_notifications import LuckAttemptNotificationSettingsService
    s = LuckAttemptNotificationSettingsService(db).get_settings()
    return LuckAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.patch(
    "/attempt-notifications/settings",
    response_model=LuckAttemptNotificationSettingsResponse,
    summary="Update luck event per-attempt admin notification settings",
)
def update_luck_attempt_notification_settings(
    body: LuckAttemptNotificationSettingsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> LuckAttemptNotificationSettingsResponse:
    """Enable or disable per-play admin notifications, or update the Telegram Forum Topic."""
    from ..services.luck_notifications import LuckAttemptNotificationSettingsService
    svc = LuckAttemptNotificationSettingsService(db)
    updated_by = admin.username or f"admin_{admin.id}"
    s = svc.update_settings(
        enabled=body.enabled,
        topic_thread_id=body.topic_thread_id,
        topic_name=body.topic_name,
        updated_by=updated_by,
    )
    log_admin_audit(
        db=db,
        action="LUCK_ATTEMPT_NOTIFICATION_SETTINGS_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="luck_attempt_notification_settings",
        resource_id="1",
        details={"enabled": s.enabled, "topic_thread_id": s.topic_thread_id, "topic_name": s.topic_name},
    )
    return LuckAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )


@router.post(
    "/attempt-notifications/sync-topic",
    response_model=LuckAttemptNotificationSettingsResponse,
    summary="Create or sync the Luck Event Attempts Forum Topic",
)
def sync_luck_attempt_notification_topic(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> LuckAttemptNotificationSettingsResponse:
    """Idempotently create the Luck Event Attempts Forum Topic in the support Telegram group."""
    from ..config import get_settings as _get_settings
    from ..support_bot import SupportTelegramClient
    from ..services.luck_notifications import LuckAttemptNotificationSettingsService
    app_settings = _get_settings()
    chat_id = app_settings.effective_support_group_chat_id()
    if not chat_id:
        raise HTTPException(status_code=400, detail="No support group chat ID configured.")
    token = app_settings.support_bot_token or app_settings.telegram_bot_token
    if not token:
        raise HTTPException(status_code=400, detail="No Telegram bot token configured.")
    svc = LuckAttemptNotificationSettingsService(db)
    support_client = SupportTelegramClient(token)
    updated_by = admin.username or f"admin_{admin.id}"
    svc.sync_or_create_topic(support_client, chat_id, updated_by=updated_by)
    s = svc.get_settings()
    log_admin_audit(
        db=db,
        action="LUCK_ATTEMPT_NOTIFICATION_TOPIC_SYNCED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="luck_attempt_notification_settings",
        resource_id="1",
        details={"topic_thread_id": s.topic_thread_id, "topic_name": s.topic_name},
    )
    return LuckAttemptNotificationSettingsResponse(
        enabled=s.enabled,
        topic_thread_id=s.topic_thread_id,
        topic_name=s.topic_name,
        updated_at=s.updated_at,
        updated_by=s.updated_by,
    )
