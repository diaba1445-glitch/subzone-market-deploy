"""app/admin/broadcast.py

Admin API endpoints for broadcasting announcement messages and photos to customers.
Supports:
  - Text-only broadcasts with HTML formatting.
  - Image attachment via direct file upload OR image URL.
  - Optional inline action button (e.g. "Shop Now" -> deep link or external URL).
  - Test / preview message delivery directly to the admin's Telegram account.
  - Delivery pacing (~25 msgs/sec) adhering to Telegram rate limits.
  - Complete audit logging of all broadcast operations.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminAuditLog, AdminUser, User
from ..services.admin_audit import log_admin_audit
from ..telegram import TelegramApiError, TelegramClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/broadcast", tags=["Admin Broadcast"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class BroadcastJsonRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    image_url: str | None = None
    button_text: str | None = Field(None, max_length=64)
    button_url: str | None = None


class BroadcastResponse(BaseModel):
    success: bool
    total_users: int
    sent: int
    failed: int
    has_image: bool


class BroadcastPreviewResponse(BaseModel):
    success: bool
    preview_sent_to: int
    has_image: bool


class BroadcastStatsResponse(BaseModel):
    total_registered_users: int
    recent_broadcasts: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _build_reply_markup(button_text: str | None, button_url: str | None) -> dict[str, Any] | None:
    if button_text and button_url:
        return {
            "inline_keyboard": [
                [{"text": button_text.strip(), "url": button_url.strip()}]
            ]
        }
    return None


def _get_admin_target_tg_id(admin: AdminUser, settings: Settings) -> int:
    if admin.telegram_user_id:
        return admin.telegram_user_id
    admin_ids = settings.admin_telegram_ids
    if isinstance(admin_ids, list) and len(admin_ids) > 0:
        return int(admin_ids[0])
    raise HTTPException(
        status_code=400,
        detail="No Telegram ID linked to your admin account or configured in ADMIN_TELEGRAM_IDS.",
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/stats", response_model=BroadcastStatsResponse, summary="Get broadcast statistics and audience size")
def get_broadcast_stats(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastStatsResponse:
    total_users = (
        db.scalar(
            select(func.count(func.distinct(User.telegram_user_id))).where(
                User.telegram_user_id.is_not(None)
            )
        )
        or 0
    )

    recent_logs = db.scalars(
        select(AdminAuditLog)
        .where(AdminAuditLog.action == "ADMIN_BROADCAST")
        .order_by(AdminAuditLog.created_at.desc())
        .limit(10)
    ).all()

    history = []
    for log in recent_logs:
        details = log.details or {}
        history.append(
            {
                "id": log.id,
                "admin_id": log.admin_user_id,
                "created_at": log.created_at.isoformat(),
                "total": details.get("total", 0),
                "sent": details.get("sent", 0),
                "failed": details.get("failed", 0),
                "has_image": details.get("has_image", False),
                "message_preview": details.get("message_preview", ""),
            }
        )

    return BroadcastStatsResponse(
        total_registered_users=total_users,
        recent_broadcasts=history,
    )


@router.post("/preview", response_model=BroadcastPreviewResponse, summary="Send test broadcast to admin Telegram")
async def preview_broadcast(
    request: Request,
    message: str = Form(...),
    image_url: str | None = Form(None),
    image: UploadFile | None = File(None),
    button_text: str | None = Form(None),
    button_url: str | None = Form(None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> BroadcastPreviewResponse:
    target_tg_id = _get_admin_target_tg_id(admin, settings)
    reply_markup = _build_reply_markup(button_text, button_url)

    tg_client = TelegramClient(settings)
    image_bytes = await image.read() if image else None
    has_image = bool(image_bytes or image_url)

    try:
        if image_bytes:
            tg_client.send_photo(target_tg_id, photo=image_bytes, caption=message, reply_markup=reply_markup)
        elif image_url:
            tg_client.send_photo(target_tg_id, photo=image_url.strip(), caption=message, reply_markup=reply_markup)
        else:
            tg_client.send_message(target_tg_id, text=message, reply_markup=reply_markup)
    except Exception as exc:
        logger.error("Failed to send broadcast preview to %s: %s", target_tg_id, exc, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail=f"Telegram API delivery failed: {exc}",
        )

    return BroadcastPreviewResponse(
        success=True,
        preview_sent_to=target_tg_id,
        has_image=has_image,
    )


@router.post("", response_model=BroadcastResponse, summary="Broadcast message/photo to all registered users")
async def send_broadcast(
    request: Request,
    message: str = Form(...),
    image_url: str | None = Form(None),
    image: UploadFile | None = File(None),
    button_text: str | None = Form(None),
    button_url: str | None = Form(None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> BroadcastResponse:
    user_ids = list(
        db.scalars(
            select(User.telegram_user_id)
            .where(User.telegram_user_id.is_not(None))
            .distinct()
        )
    )

    total = len(user_ids)
    if total == 0:
        return BroadcastResponse(success=True, total_users=0, sent=0, failed=0, has_image=False)

    image_bytes = await image.read() if image else None
    has_image = bool(image_bytes or image_url)
    reply_markup = _build_reply_markup(button_text, button_url)

    tg_client = TelegramClient(settings)
    sent_count = 0
    fail_count = 0

    for target_id in user_ids:
        try:
            if image_bytes:
                tg_client.send_photo(target_id, photo=image_bytes, caption=message, reply_markup=reply_markup)
            elif image_url:
                tg_client.send_photo(target_id, photo=image_url.strip(), caption=message, reply_markup=reply_markup)
            else:
                tg_client.send_message(target_id, text=message, reply_markup=reply_markup)
            sent_count += 1
        except TelegramApiError as exc:
            logger.warning("broadcast_delivery_failed target_id=%s exc=%s", target_id, exc)
            fail_count += 1
        except Exception as exc:
            logger.error("broadcast_unexpected_error target_id=%s exc=%s", target_id, exc, exc_info=True)
            fail_count += 1

        # Rate limiting pacing (~25 msgs/sec)
        time.sleep(0.04)

    # Log to admin audit trail
    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="ADMIN_BROADCAST",
        resource_type="broadcast",
        resource_id=None,
        details={
            "total": total,
            "sent": sent_count,
            "failed": fail_count,
            "has_image": has_image,
            "image_type": "file" if image_bytes else ("url" if image_url else "none"),
            "message_preview": message[:200],
        },
        ip_address=_get_client_ip(request),
    )

    return BroadcastResponse(
        success=True,
        total_users=total,
        sent=sent_count,
        failed=fail_count,
        has_image=has_image,
    )
