"""app/admin/campaigns.py

Admin REST API router for Promotional Campaigns & Weighted Raffle Engine.
Provides campaign management, rules/prizes configuration, participant ledger audit,
simulation sandbox, fair CSPRNG draw execution, and manual winner claim tracking.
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
from ..config import Settings, get_settings
from ..db import get_db
from ..models import (
    AdminUser,
    Campaign,
    CampaignDraw,
    CampaignDrawSnapshot,
    CampaignEntry,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    NotificationDelivery,
    Product,
    User,
)
from ..services.admin_audit import log_admin_audit
from ..services.campaign_service import (
    CampaignService,
    CampaignServiceError,
    NOTIFICATION_TYPE_CAMPAIGN_WINNER,
)
from ..state_machine import (
    CampaignRuleType,
    CampaignStatus,
    InvalidTransition,
    PrizeType,
    WinnerClaimStatus,
)

router = APIRouter(prefix="/api/v1/admin/campaigns", tags=["Admin Campaigns"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Request & Response Schemas
# ---------------------------------------------------------------------------

class CampaignRuleIn(BaseModel):
    rule_type: str
    tickets_awarded: int = Field(..., ge=1)
    min_order_amount: Decimal | None = Field(default=None, ge=0)
    max_tickets_per_user: int | None = Field(default=None, ge=1)


class CampaignPrizeIn(BaseModel):
    rank: int = Field(default=1, ge=1)
    prize_type: str = "PRODUCT"  # "PRODUCT" or "CUSTOM"
    product_id: int | None = None
    prize_title: str | None = None
    prize_description: str | None = None
    prize_image_url: str | None = None
    winner_count: int = Field(default=1, ge=1)


class CampaignCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    description: str | None = None
    banner_image_url: str | None = None
    starts_at: datetime
    ends_at: datetime
    allow_multiple_wins_per_user: bool = False
    auto_draw_on_end: bool = False
    winner_broadcast_enabled: bool = False
    rules: list[CampaignRuleIn] = Field(..., min_length=1)
    prizes: list[CampaignPrizeIn] = Field(..., min_length=1)


class CampaignUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None
    banner_image_url: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    allow_multiple_wins_per_user: bool | None = None
    auto_draw_on_end: bool | None = None
    winner_broadcast_enabled: bool | None = None
    rules: list[CampaignRuleIn] | None = None
    prizes: list[CampaignPrizeIn] | None = None


class CampaignDrawRequest(BaseModel):
    model_config = {"extra": "forbid"}


class CampaignSimulateRequest(BaseModel):
    iterations: int = Field(default=1000, ge=100, le=10000)


class WinnerClaimUpdateRequest(BaseModel):
    status: str
    admin_notes: str | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("")
def list_campaigns(
    status_filter: str | None = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """List promotional campaigns with pagination and status filter."""
    camp_svc = CampaignService(db)
    items, total = camp_svc.list_campaigns(status=status_filter, page=page, page_size=page_size)

    results: list[dict[str, Any]] = []
    for c in items:
        stats = camp_svc.get_campaign_stats(c.id)
        results.append({
            "id": c.id,
            "title": c.title,
            "description": c.description,
            "banner_image_url": c.banner_image_url,
            "status": c.status,
            "starts_at": c.starts_at,
            "ends_at": c.ends_at,
            "allow_multiple_wins_per_user": c.allow_multiple_wins_per_user,
            "auto_draw_on_end": c.auto_draw_on_end,
            "winner_broadcast_enabled": c.winner_broadcast_enabled,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
            "stats": stats,
            "prizes_count": len(c.prizes),
            "rules_count": len(c.rules),
        })

    return {
        "items": results,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_campaign(
    body: CampaignCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Create a new campaign with rules and prizes."""
    camp_svc = CampaignService(db, settings)
    try:
        campaign = camp_svc.create_campaign(
            title=body.title,
            description=body.description,
            banner_image_url=body.banner_image_url,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            allow_multiple_wins_per_user=body.allow_multiple_wins_per_user,
            auto_draw_on_end=body.auto_draw_on_end,
            winner_broadcast_enabled=body.winner_broadcast_enabled,
            rules=[r.model_dump() for r in body.rules],
            prizes=[p.model_dump() for p in body.prizes],
        )
        log_admin_audit(
            db,
            action="CREATE_CAMPAIGN",
            admin_user_id=admin.id,
            resource_type="campaign",
            resource_id=str(campaign.id),
            details={
                "title": campaign.title,
                "status": campaign.status,
                "winner_broadcast_enabled": campaign.winner_broadcast_enabled,
            },
            ip_address=_get_client_ip(request),
        )
        return {"ok": True, "campaign_id": campaign.id, "status": campaign.status}
    except CampaignServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{campaign_id}")
def get_campaign(
    campaign_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Get single campaign details including rules, prizes, and draw record."""
    camp_svc = CampaignService(db)
    camp = camp_svc.get_campaign(campaign_id)
    if not camp:
        raise HTTPException(status_code=404, detail="Campaign not found")

    stats = camp_svc.get_campaign_stats(campaign_id)

    rules_data = [
        {
            "id": r.id,
            "rule_type": r.rule_type,
            "tickets_awarded": r.tickets_awarded,
            "min_order_amount": float(r.min_order_amount) if r.min_order_amount else None,
            "max_tickets_per_user": r.max_tickets_per_user,
            "is_active": r.is_active,
        }
        for r in sorted(camp.rules, key=lambda x: x.id)
    ]

    prizes_data = [
        {
            "id": p.id,
            "rank": p.rank,
            "prize_type": p.prize_type,
            "product_id": p.product_id,
            "prize_title": p.prize_title,
            "prize_description": p.prize_description,
            "prize_image_url": p.prize_image_url,
            "winner_count": p.winner_count,
        }
        for p in sorted(camp.prizes, key=lambda x: (x.rank, x.id))
    ]

    draw_data = None
    if camp.draw:
        draw_data = {
            "id": camp.draw.id,
            "status": camp.draw.status,
            "total_tickets": camp.draw.total_tickets,
            "total_participants": camp.draw.total_participants,
            "commit_hash": camp.draw.commit_hash,
            "revealed_secret": camp.draw.revealed_secret,
            "algorithm_version": camp.draw.algorithm_version,
            "drawn_at": camp.draw.drawn_at,
            "triggered_by": camp.draw.triggered_by,
        }

    return {
        "id": camp.id,
        "title": camp.title,
        "description": camp.description,
        "banner_image_url": camp.banner_image_url,
        "status": camp.status,
        "starts_at": camp.starts_at,
        "ends_at": camp.ends_at,
        "allow_multiple_wins_per_user": camp.allow_multiple_wins_per_user,
        "auto_draw_on_end": camp.auto_draw_on_end,
        "winner_broadcast_enabled": camp.winner_broadcast_enabled,
        "created_at": camp.created_at,
        "updated_at": camp.updated_at,
        "rules": rules_data,
        "prizes": prizes_data,
        "draw": draw_data,
        "stats": stats,
    }


@router.put("/{campaign_id}")
def update_campaign(
    campaign_id: int,
    body: CampaignUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Update draft or scheduled campaign."""
    camp_svc = CampaignService(db, settings)
    try:
        camp = camp_svc.update_campaign(
            campaign_id=campaign_id,
            title=body.title,
            description=body.description,
            banner_image_url=body.banner_image_url,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            allow_multiple_wins_per_user=body.allow_multiple_wins_per_user,
            auto_draw_on_end=body.auto_draw_on_end,
            winner_broadcast_enabled=body.winner_broadcast_enabled,
            rules=[r.model_dump() for r in body.rules] if body.rules is not None else None,
            prizes=[p.model_dump() for p in body.prizes] if body.prizes is not None else None,
        )
        log_admin_audit(
            db,
            action="UPDATE_CAMPAIGN",
            admin_user_id=admin.id,
            resource_type="campaign",
            resource_id=str(campaign_id),
            details={
                "title": camp.title,
                "status": camp.status,
                "winner_broadcast_enabled": camp.winner_broadcast_enabled,
            },
            ip_address=_get_client_ip(request),
        )
        return {"ok": True, "campaign_id": camp.id, "status": camp.status}
    except CampaignServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{campaign_id}/activate")
def activate_campaign(
    campaign_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Activate a draft or scheduled campaign."""
    camp_svc = CampaignService(db)
    try:
        camp = camp_svc.activate_campaign(campaign_id)
        log_admin_audit(
            db,
            action="ACTIVATE_CAMPAIGN",
            admin_user_id=admin.id,
            resource_type="campaign",
            resource_id=str(campaign_id),
            details={"status": camp.status},
            ip_address=_get_client_ip(request),
        )
        return {"ok": True, "status": camp.status}
    except (CampaignServiceError, InvalidTransition) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{campaign_id}/cancel")
def cancel_campaign(
    campaign_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Cancel an active or scheduled campaign."""
    camp_svc = CampaignService(db)
    try:
        camp = camp_svc.cancel_campaign(campaign_id)
        log_admin_audit(
            db,
            action="CANCEL_CAMPAIGN",
            admin_user_id=admin.id,
            resource_type="campaign",
            resource_id=str(campaign_id),
            details={"status": camp.status},
            ip_address=_get_client_ip(request),
        )
        return {"ok": True, "status": camp.status}
    except (CampaignServiceError, InvalidTransition) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{campaign_id}/stats")
def get_campaign_stats(
    campaign_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Retrieve real-time KPIs and ticket distribution statistics."""
    camp_svc = CampaignService(db)
    return camp_svc.get_campaign_stats(campaign_id)


@router.get("/{campaign_id}/participants")
def list_campaign_participants(
    campaign_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """List participants and their accumulated ticket share."""
    stmt = (
        select(CampaignParticipant, User)
        .join(User, CampaignParticipant.user_id == User.id)
        .where(CampaignParticipant.campaign_id == campaign_id)
        .order_by(CampaignParticipant.total_tickets.desc())
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    total_campaign_tickets = db.scalar(
        select(func.coalesce(func.sum(CampaignParticipant.total_tickets), 0)).where(
            CampaignParticipant.campaign_id == campaign_id
        )
    ) or 0

    offset = (page - 1) * page_size
    rows = db.execute(stmt.offset(offset).limit(page_size)).all()

    items: list[dict[str, Any]] = []
    for part, user in rows:
        win_prob = 0.0
        if total_campaign_tickets > 0:
            win_prob = round((part.total_tickets / total_campaign_tickets) * 100.0, 2)
        items.append({
            "participant_id": part.id,
            "user_id": user.id,
            "telegram_user_id": user.telegram_user_id,
            "username": user.username,
            "first_name": user.first_name,
            "total_tickets": part.total_tickets,
            "win_probability_percent": win_prob,
            "updated_at": part.updated_at,
        })

    return {
        "items": items,
        "total": total,
        "total_campaign_tickets": total_campaign_tickets,
        "page": page,
        "page_size": page_size,
    }


@router.get("/{campaign_id}/participants/{user_id}/entries")
def list_participant_entries(
    campaign_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[dict[str, Any]]:
    """Inspect the immutable ticket ledger entries for an individual user."""
    entries = list(
        db.scalars(
            select(CampaignEntry)
            .where(
                CampaignEntry.campaign_id == campaign_id,
                CampaignEntry.user_id == user_id,
            )
            .order_by(CampaignEntry.created_at.desc())
        )
    )
    return [
        {
            "id": e.id,
            "rule_id": e.rule_id,
            "tickets_count": e.tickets_count,
            "source_type": e.source_type,
            "source_id": e.source_id,
            "reason": e.reason,
            "status": e.status,
            "created_at": e.created_at,
            "voided_at": e.voided_at,
            "void_reason": e.void_reason,
        }
        for e in entries
    ]


@router.post("/{campaign_id}/simulate")
def simulate_campaign_draw(
    campaign_id: int,
    body: CampaignSimulateRequest,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Run a risk-free Monte Carlo simulation of winner probabilities without persisting."""
    camp_svc = CampaignService(db)
    try:
        return camp_svc.simulate_draw(campaign_id, iterations=body.iterations)
    except CampaignServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{campaign_id}/draw")
def execute_campaign_draw(
    campaign_id: int,
    request: Request,
    body: CampaignDrawRequest | None = None,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Execute the auditable weighted CSPRNG draw and select winners.

    Determines winners on the backend before returning results.
    Frontend Draw Arena uses the returned result for visual reveal suspense.

    Idempotency / crash-recovery behaviour:
    - If the campaign is in DRAWN state (already completed), returns 400.
    - If the campaign is in DRAWING state (Stage 1 committed, Stage 2 not yet done),
      skips Stage 1 and resumes Stage 2 using the existing CampaignDraw row.
    - Otherwise (ENDED/ACTIVE), runs the full Stage 1 + Stage 2 sequence.
    """
    camp_svc = CampaignService(db, settings)
    try:
        campaign = db.get(Campaign, campaign_id)
        if not campaign:
            raise HTTPException(status_code=404, detail=f"Campaign {campaign_id} not found.")

        # Resume path: Stage 1 has already committed but Stage 2 has not completed.
        if campaign.status == CampaignStatus.DRAWING.value:
            existing_draw = db.scalar(
                select(CampaignDraw).where(CampaignDraw.campaign_id == campaign_id)
            )
            if existing_draw and existing_draw.status == "DRAWING":
                draw_result = camp_svc.execute_draw_stage2(existing_draw.id)
                log_admin_audit(
                    db,
                    action="EXECUTE_CAMPAIGN_DRAW_STAGE2_RETRY",
                    admin_user_id=admin.id,
                    resource_type="campaign_draw",
                    resource_id=str(draw_result["draw_id"]),
                    details={
                        "campaign_id": campaign_id,
                        "commit_hash": draw_result["commit_hash"],
                        "total_winners": len(draw_result["winners"]),
                        "resumed": True,
                    },
                    ip_address=_get_client_ip(request),
                )
                return draw_result

        # Normal path: Stage 1 + Stage 2
        stage1_result = camp_svc.execute_draw(
            campaign_id=campaign_id,
            triggered_by=f"ADMIN:{admin.id}",
        )
        # Stage 2: winner selection and secret reveal
        draw_result = camp_svc.execute_draw_stage2(stage1_result["draw_id"])

        log_admin_audit(
            db,
            action="EXECUTE_CAMPAIGN_DRAW",
            admin_user_id=admin.id,
            resource_type="campaign_draw",
            resource_id=str(draw_result["draw_id"]),
            details={
                "campaign_id": campaign_id,
                "commit_hash": draw_result["commit_hash"],
                "total_winners": len(draw_result["winners"]),
            },
            ip_address=_get_client_ip(request),
        )
        return draw_result
    except (CampaignServiceError, InvalidTransition) as exc:
        raise HTTPException(status_code=400, detail=str(exc))




@router.get("/{campaign_id}/winners")
def list_campaign_winners(
    campaign_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[dict[str, Any]]:
    """List all winners for a campaign with prize snapshot, claim, and notification statuses."""
    winners = list(
        db.scalars(
            select(CampaignWinner)
            .where(CampaignWinner.campaign_id == campaign_id)
            .order_by(CampaignWinner.id.asc())
        )
    )

    results: list[dict[str, Any]] = []
    for w in winners:
        user = db.get(User, w.user_id)
        prize = db.get(CampaignPrize, w.prize_id) if w.prize_id else None

        # Check notification delivery status
        idem_key = f"campaign:{campaign_id}:winner:{w.id}"
        delivery = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == idem_key
            )
        )

        results.append({
            "id": w.id,
            "campaign_id": w.campaign_id,
            "draw_id": w.draw_id,
            "user_id": w.user_id,
            "username": user.username if user else None,
            "telegram_user_id": user.telegram_user_id if user else None,
            "first_name": user.first_name if user else None,
            "prize_id": w.prize_id,
            "prize_type": prize.prize_type if prize else "CUSTOM",
            "prize_title": prize.prize_title if prize else "Prize",
            "prize_image_url": prize.prize_image_url if prize else None,
            "winning_ticket_number": w.winning_ticket_number,
            "claim_reference": w.claim_reference,
            "fulfillment_status": w.fulfillment_status,
            "admin_notes": w.admin_notes,
            "notified_at": w.notified_at,
            "claimed_at": w.claimed_at,
            "created_at": w.created_at,
            "notification_status": delivery.status if delivery else ("SENT" if w.notified_at else "NONE"),
        })

    return results


@router.put("/winners/{winner_id}/claim-status")
def update_winner_claim_status(
    winner_id: int,
    body: WinnerClaimUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Update manual winner claim lifecycle status (PENDING_CLAIM -> CONTACTED -> CLAIMED | CANCELLED)."""
    camp_svc = CampaignService(db)
    try:
        updated = camp_svc.update_winner_claim(
            winner_id=winner_id,
            target_status=body.status,
            admin_notes=body.admin_notes,
        )
        log_admin_audit(
            db,
            action="UPDATE_WINNER_CLAIM",
            admin_user_id=admin.id,
            resource_type="campaign_winner",
            resource_id=str(winner_id),
            details={"status": updated.fulfillment_status, "admin_notes": updated.admin_notes},
            ip_address=_get_client_ip(request),
        )
        return {
            "ok": True,
            "winner_id": updated.id,
            "fulfillment_status": updated.fulfillment_status,
            "claimed_at": updated.claimed_at,
            "admin_notes": updated.admin_notes,
        }
    except CampaignServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
