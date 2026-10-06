"""app/admin/referrals.py

Admin API endpoints for managing the Referral Program and Lucky Box chances.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import get_settings
from ..db import get_db
from ..models import AdminUser, Giveaway, Product, Referral, ReferralChance, ReferralCompetition, ReferralSettings, User
from ..services.admin_audit import log_admin_audit
from ..services.referral_competition_service import ReferralCompetitionService
from ..services.referral_service import ReferralService

router = APIRouter(prefix="/api/v1/admin/referrals", tags=["Admin Referrals"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ReferralSettingsResponse(BaseModel):
    is_enabled: bool
    tier1_enabled: bool
    tier1_reward_mode: str = "GIVEAWAY"
    tier1_giveaway_id: int | None = None
    tier1_giveaway_name: str | None = None
    tier1_reward_friend: bool = True
    tier1_wallet_amount: float = 0.0
    tier1_wallet_friend_amount: float = 0.0
    tier1_win_rate_percent: float
    tier1_daily_cap: int
    tier1_prize_text: str
    tier2_enabled: bool
    tier2_min_order_amount: float
    tier2_win_rate_percent: float
    tier2_product_id: int | None
    tier2_product_name: str | None = None
    tier2_reward_friend: bool
    anti_fraud_same_phone: bool
    updated_at: datetime
    updated_by: str


class ReferralSettingsUpdateRequest(BaseModel):
    is_enabled: bool | None = None
    tier1_enabled: bool | None = None
    tier1_reward_mode: str | None = None
    tier1_giveaway_id: int | None = None
    tier1_reward_friend: bool | None = None
    tier1_wallet_amount: float | None = Field(None, ge=0.0)
    tier1_wallet_friend_amount: float | None = Field(None, ge=0.0)
    tier1_win_rate_percent: float | None = Field(None, ge=0.0, le=100.0)
    tier1_daily_cap: int | None = Field(None, ge=1, le=100)
    tier1_prize_text: str | None = Field(None, min_length=1, max_length=500)
    tier2_enabled: bool | None = None
    tier2_min_order_amount: float | None = Field(None, ge=0.0)
    tier2_win_rate_percent: float | None = Field(None, ge=0.0, le=100.0)
    tier2_product_id: int | None = None
    tier2_reward_friend: bool | None = None
    anti_fraud_same_phone: bool | None = None


class ReferralStatsResponse(BaseModel):
    total_referrals: int
    converted_referrals: int
    rejected_referrals: int
    conversion_rate_percent: float
    total_chances_issued: int
    total_chances_claimed: int
    total_wins: int


class ReferralListItem(BaseModel):
    id: int
    referrer_id: int
    referrer_telegram_id: int | None
    referrer_name: str | None
    referee_id: int
    referee_telegram_id: int | None
    referee_name: str | None
    status: str
    qualifying_order_id: int | None
    created_at: datetime
    converted_at: datetime | None


class ReferralListResponse(BaseModel):
    items: list[ReferralListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class CreateReferralCompetitionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    target_referrals: int = Field(ge=1)
    starts_at: datetime
    ends_at: datetime
    reward_type: str = "WALLET"
    reward_config: dict[str, Any] = Field(default_factory=dict)
    announcement_mode: str = "MANUAL_DRAFT"


class ReferralCompetitionResponse(BaseModel):
    id: int
    name: str
    description: str | None
    status: str
    starts_at: datetime
    ends_at: datetime
    target_referrals: int
    reward_type: str
    reward_config: dict[str, Any]
    announcement_mode: str
    winner_user_id: int | None
    winner_display_name: str | None = None
    winner_reached_at: datetime | None
    winner_referral_count: int | None
    completed_at: datetime | None
    reward_status: str
    reward_reference: dict[str, Any] | None
    announcement_status: str
    created_at: datetime
    updated_at: datetime


class ReferralCompetitionLiveResponse(BaseModel):
    id: int
    name: str
    description: str | None
    status: str
    starts_at: str | None
    ends_at: str | None
    target_referrals: int
    total_valid_referrals: int
    leader: dict[str, Any] | None
    leaderboard: list[dict[str, Any]]
    winner: dict[str, Any] | None
    reward_type: str
    reward_config: dict[str, Any]
    reward_status: str
    reward_reference: dict[str, Any] | None
    announcement_mode: str
    announcement_status: str
    last_updated: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=ReferralSettingsResponse, summary="Get referral settings")
def get_referral_settings(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralSettingsResponse:
    svc = ReferralService(db)
    cfg = svc.get_settings()
    prod_name = None
    if cfg.tier2_product_id:
        p = db.get(Product, cfg.tier2_product_id)
        if p:
            prod_name = p.name

    gw_name = None
    if cfg.tier1_giveaway_id:
        gw = db.get(Giveaway, cfg.tier1_giveaway_id)
        if gw:
            gw_name = gw.name
    elif getattr(cfg, "tier1_reward_mode", "GIVEAWAY") == "GIVEAWAY":
        gw_name = "Global (Any Active Giveaway)"

    return ReferralSettingsResponse(
        is_enabled=cfg.is_enabled,
        tier1_enabled=cfg.tier1_enabled,
        tier1_reward_mode=getattr(cfg, "tier1_reward_mode", "GIVEAWAY"),
        tier1_giveaway_id=cfg.tier1_giveaway_id,
        tier1_giveaway_name=gw_name,
        tier1_reward_friend=getattr(cfg, "tier1_reward_friend", True),
        tier1_wallet_amount=float(getattr(cfg, "tier1_wallet_amount", Decimal("0.00")) or Decimal("0.00")),
        tier1_wallet_friend_amount=float(getattr(cfg, "tier1_wallet_friend_amount", Decimal("0.00")) or Decimal("0.00")),
        tier1_win_rate_percent=float(cfg.tier1_win_rate_percent),
        tier1_daily_cap=cfg.tier1_daily_cap,
        tier1_prize_text=cfg.tier1_prize_text,
        tier2_enabled=cfg.tier2_enabled,
        tier2_min_order_amount=float(cfg.tier2_min_order_amount),
        tier2_win_rate_percent=float(cfg.tier2_win_rate_percent),
        tier2_product_id=cfg.tier2_product_id,
        tier2_product_name=prod_name,
        tier2_reward_friend=cfg.tier2_reward_friend,
        anti_fraud_same_phone=cfg.anti_fraud_same_phone,
        updated_at=cfg.updated_at,
        updated_by=cfg.updated_by,
    )


@router.put("/settings", response_model=ReferralSettingsResponse, summary="Update referral settings")
def update_referral_settings(
    body: ReferralSettingsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralSettingsResponse:
    svc = ReferralService(db)
    cfg = svc.get_settings()

    updates = {}
    if body.is_enabled is not None:
        updates["is_enabled"] = body.is_enabled
    if body.tier1_enabled is not None:
        updates["tier1_enabled"] = body.tier1_enabled
    if body.tier1_reward_mode is not None:
        if body.tier1_reward_mode not in {"GIVEAWAY", "LUCKY_BOX", "WALLET"}:
            raise HTTPException(status_code=400, detail="Invalid tier1_reward_mode. Must be GIVEAWAY, LUCKY_BOX, or WALLET")
        updates["tier1_reward_mode"] = body.tier1_reward_mode
    if body.tier1_wallet_amount is not None:
        updates["tier1_wallet_amount"] = Decimal(str(body.tier1_wallet_amount))
    if body.tier1_wallet_friend_amount is not None:
        updates["tier1_wallet_friend_amount"] = Decimal(str(body.tier1_wallet_friend_amount))
    if "tier1_giveaway_id" in body.model_fields_set:
        if body.tier1_giveaway_id is not None and body.tier1_giveaway_id > 0:
            gw = db.get(Giveaway, body.tier1_giveaway_id)
            if not gw:
                raise HTTPException(status_code=400, detail="Specified giveaway_id not found")
            updates["tier1_giveaway_id"] = body.tier1_giveaway_id
        else:
            updates["tier1_giveaway_id"] = None
    if body.tier1_reward_friend is not None:
        updates["tier1_reward_friend"] = body.tier1_reward_friend
    if body.tier1_win_rate_percent is not None:
        updates["tier1_win_rate_percent"] = Decimal(str(body.tier1_win_rate_percent))
    if body.tier1_daily_cap is not None:
        updates["tier1_daily_cap"] = body.tier1_daily_cap
    if body.tier1_prize_text is not None:
        updates["tier1_prize_text"] = body.tier1_prize_text
    if body.tier2_enabled is not None:
        updates["tier2_enabled"] = body.tier2_enabled
    if body.tier2_min_order_amount is not None:
        updates["tier2_min_order_amount"] = Decimal(str(body.tier2_min_order_amount))
    if body.tier2_win_rate_percent is not None:
        updates["tier2_win_rate_percent"] = Decimal(str(body.tier2_win_rate_percent))
    if body.tier2_product_id is not None:
        if body.tier2_product_id > 0:
            p = db.get(Product, body.tier2_product_id)
            if not p:
                raise HTTPException(status_code=400, detail="Specified product_id not found")
            updates["tier2_product_id"] = body.tier2_product_id
        else:
            updates["tier2_product_id"] = None
    if body.tier2_reward_friend is not None:
        updates["tier2_reward_friend"] = body.tier2_reward_friend
    if body.anti_fraud_same_phone is not None:
        updates["anti_fraud_same_phone"] = body.anti_fraud_same_phone

    effective_mode = updates.get("tier1_reward_mode", getattr(cfg, "tier1_reward_mode", "GIVEAWAY"))
    effective_wallet_amt = updates.get("tier1_wallet_amount", getattr(cfg, "tier1_wallet_amount", Decimal("0.00")))
    effective_friend_amt = updates.get("tier1_wallet_friend_amount", getattr(cfg, "tier1_wallet_friend_amount", Decimal("0.00")))
    effective_reward_friend = updates.get("tier1_reward_friend", getattr(cfg, "tier1_reward_friend", True))

    if effective_mode == "WALLET":
        if effective_wallet_amt is None or Decimal(str(effective_wallet_amt)) <= Decimal("0.00"):
            raise HTTPException(status_code=400, detail="In WALLET mode, tier1_wallet_amount must be greater than 0")
        if effective_reward_friend and (effective_friend_amt is None or Decimal(str(effective_friend_amt)) <= Decimal("0.00")):
            raise HTTPException(status_code=400, detail="In WALLET mode with friend reward enabled, tier1_wallet_friend_amount must be greater than 0")

    updates["updated_by"] = admin.username

    svc.update_settings(**updates)

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="REFERRAL_SETTINGS_UPDATED",
        resource_type="referral_settings",
        resource_id=str(cfg.id),
        details={"updated_fields": list(updates.keys())},
        ip_address=_get_client_ip(request),
    )

    return get_referral_settings(db=db, admin=admin)


@router.get("/stats", response_model=ReferralStatsResponse, summary="Get referral program stats")
def get_referral_stats(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralStatsResponse:
    svc = ReferralService(db)
    stats = svc.get_admin_stats()
    return ReferralStatsResponse(**stats)


@router.get("/list", response_model=ReferralListResponse, summary="List referrals")
def list_referrals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralListResponse:
    query = select(Referral)
    if status:
        query = query.where(Referral.status == status.upper())

    total = db.scalar(select(func.count(Referral.id))) or 0
    query = query.order_by(Referral.created_at.desc()).offset((page - 1) * page_size).limit(page_size)

    rows = db.scalars(query).all()
    items = []
    for r in rows:
        referrer = db.get(User, r.referrer_id)
        referee = db.get(User, r.referee_id)
        items.append(
            ReferralListItem(
                id=r.id,
                referrer_id=r.referrer_id,
                referrer_telegram_id=referrer.telegram_user_id if referrer else None,
                referrer_name=referrer.first_name if referrer else None,
                referee_id=r.referee_id,
                referee_telegram_id=referee.telegram_user_id if referee else None,
                referee_name=referee.first_name if referee else None,
                status=r.status,
                qualifying_order_id=r.qualifying_order_id,
                created_at=r.created_at,
                converted_at=r.converted_at,
            )
        )

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return ReferralListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# ---------------------------------------------------------------------------
# Competition Endpoints
# ---------------------------------------------------------------------------


def _enrich_comp_response(comp: ReferralCompetition, db: Session) -> ReferralCompetitionResponse:
    winner_name = None
    if comp.winner_user_id:
        w = db.get(User, comp.winner_user_id)
        if w:
            winner_name = f"@{w.username}" if w.username else (w.first_name or f"User #{w.telegram_user_id or w.id}")

    return ReferralCompetitionResponse(
        id=comp.id,
        name=comp.name,
        description=comp.description,
        status=comp.status,
        starts_at=comp.starts_at,
        ends_at=comp.ends_at,
        target_referrals=comp.target_referrals,
        reward_type=comp.reward_type,
        reward_config=comp.reward_config or {},
        announcement_mode=comp.announcement_mode,
        winner_user_id=comp.winner_user_id,
        winner_display_name=winner_name,
        winner_reached_at=comp.winner_reached_at,
        winner_referral_count=comp.winner_referral_count,
        completed_at=comp.completed_at,
        reward_status=comp.reward_status,
        reward_reference=comp.reward_reference,
        announcement_status=comp.announcement_status,
        created_at=comp.created_at,
        updated_at=comp.updated_at,
    )


@router.get("/competitions", response_model=list[ReferralCompetitionResponse], summary="List referral sprint competitions")
def list_referral_competitions(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[ReferralCompetitionResponse]:
    svc = ReferralCompetitionService(db, settings=get_settings())
    comps = svc.list_competitions()
    return [_enrich_comp_response(c, db) for c in comps]


@router.get("/competitions/current", response_model=ReferralCompetitionResponse | None, summary="Get current active or scheduled competition")
def get_current_referral_competition(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionResponse | None:
    svc = ReferralCompetitionService(db, settings=get_settings())
    comp = svc.get_active_or_current_competition()
    if not comp:
        return None
    return _enrich_comp_response(comp, db)


@router.post("/competitions", response_model=ReferralCompetitionResponse, status_code=status.HTTP_201_CREATED, summary="Create a new referral competition")
def create_referral_competition(
    body: CreateReferralCompetitionRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionResponse:
    svc = ReferralCompetitionService(db, settings=get_settings())
    try:
        comp = svc.create_competition(
            name=body.name,
            target_referrals=body.target_referrals,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            description=body.description,
            reward_type=body.reward_type,
            reward_config=body.reward_config,
            announcement_mode=body.announcement_mode,
            created_by=admin.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    log_admin_audit(
        db=db,
        action="REFERRAL_COMPETITION_CREATED",
        admin_user_id=admin.id,
        resource_type="referral_competition",
        resource_id=str(comp.id),
        details={"name": comp.name, "target": comp.target_referrals},
        ip_address=_get_client_ip(request),
    )
    return _enrich_comp_response(comp, db)


@router.get("/competitions/{competition_id}", response_model=ReferralCompetitionResponse, summary="Get competition details")
def get_referral_competition(
    competition_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionResponse:
    comp = db.get(ReferralCompetition, competition_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Referral competition not found")
    svc = ReferralCompetitionService(db, settings=get_settings())
    svc.sync_competition_status(comp)
    return _enrich_comp_response(comp, db)


@router.get("/competitions/{competition_id}/live", response_model=ReferralCompetitionLiveResponse, summary="Get authoritative live competition operations dashboard")
def get_referral_competition_live(
    competition_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionLiveResponse:
    svc = ReferralCompetitionService(db, settings=get_settings())
    try:
        data = svc.get_live_dashboard(competition_id)
        return ReferralCompetitionLiveResponse(**data)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/competitions/{competition_id}/leaderboard", summary="Get competition live leaderboard")
def get_referral_competition_leaderboard(
    competition_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[dict[str, Any]]:
    comp = db.get(ReferralCompetition, competition_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Referral competition not found")
    svc = ReferralCompetitionService(db, settings=get_settings())
    return svc.get_leaderboard(comp, limit=limit)


@router.post("/competitions/{competition_id}/cancel", response_model=ReferralCompetitionResponse, summary="Cancel competition")
def cancel_referral_competition(
    competition_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionResponse:
    svc = ReferralCompetitionService(db, settings=get_settings())
    try:
        comp = svc.cancel_competition(competition_id, admin_user_id=admin.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _enrich_comp_response(comp, db)


@router.post("/competitions/{competition_id}/retry-reward", response_model=ReferralCompetitionResponse, summary="Retry competition winner reward distribution")
def retry_referral_competition_reward(
    competition_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> ReferralCompetitionResponse:
    svc = ReferralCompetitionService(db, settings=get_settings())
    try:
        comp = svc.retry_winner_reward(competition_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Reward retry failed: {exc}")
    return _enrich_comp_response(comp, db)
