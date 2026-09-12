from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser
from ..services.admin_audit import log_admin_audit
from ..services.promotions_service import DEFAULT_PROMOTIONS_TEXT, MAX_PROMOTIONS_TEXT_LENGTH, PromotionsService

router = APIRouter(prefix="/api/v1/admin/promotions", tags=["Admin Promotions"])

# NOTE: This API manages the existing Telegram promotions TEXT BANNER only.
# There is NO PromoCode / discount-code system in this codebase.
# A discount system would require a separate domain phase (BLOCKED — REQUIRES DOMAIN REFACTOR).


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class AdminPromotionsResponse(BaseModel):
    text: str
    is_customized: bool
    max_length: int
    updated_at: datetime | None


class AdminPromotionsUpdateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_PROMOTIONS_TEXT_LENGTH)


@router.get("", response_model=AdminPromotionsResponse, summary="Get current promotions text")
def get_promotions(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminPromotionsResponse:
    """Return the active promotions banner text and whether it is customized."""
    from ..models import PromotionsSettings
    svc = PromotionsService(db)
    text = svc.get_text()
    is_customized = svc.is_customized()
    row = db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
    return AdminPromotionsResponse(
        text=text,
        is_customized=is_customized,
        max_length=MAX_PROMOTIONS_TEXT_LENGTH,
        updated_at=row.updated_at if row else None,
    )


@router.put("", response_model=AdminPromotionsResponse, summary="Update promotions text")
def update_promotions(
    body: AdminPromotionsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminPromotionsResponse:
    """Update the Telegram promotions banner text. Reuses PromotionsService.update_text()."""
    from ..models import PromotionsSettings
    svc = PromotionsService(db)
    try:
        svc.update_text(body.text, admin_user_id=admin.id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    log_admin_audit(
        db,
        action="PROMOTION_TEXT_UPDATED",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="promotions",
        resource_id="singleton",
        details={"text_length": len(body.text.strip())},
        ip_address=_get_client_ip(request),
    )

    try:
        from ..services.broadcast_draft_service import BroadcastDraftService
        bds = BroadcastDraftService(db)
        bds.on_promotion_updated(body.text)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Failed to trigger PROMOTION broadcast draft: %s", exc)

    row = db.get(PromotionsSettings, PromotionsSettings.SINGLETON_ID)
    return AdminPromotionsResponse(
        text=svc.get_text(),
        is_customized=svc.is_customized(),
        max_length=MAX_PROMOTIONS_TEXT_LENGTH,
        updated_at=row.updated_at if row else None,
    )


@router.delete("", status_code=status.HTTP_200_OK, response_model=AdminPromotionsResponse, summary="Reset promotions text to default")
def reset_promotions(
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminPromotionsResponse:
    """Reset promotions text to the canonical default. Reuses PromotionsService.reset_text()."""
    svc = PromotionsService(db)
    svc.reset_text(admin_user_id=admin.id)

    log_admin_audit(
        db,
        action="PROMOTION_TEXT_RESET",
        admin_user_id=admin.id if admin.id != 0 else None,
        resource_type="promotions",
        resource_id="singleton",
        details={"action": "reset_to_default"},
        ip_address=_get_client_ip(request),
    )

    return AdminPromotionsResponse(
        text=DEFAULT_PROMOTIONS_TEXT,
        is_customized=False,
        max_length=MAX_PROMOTIONS_TEXT_LENGTH,
        updated_at=None,
    )
