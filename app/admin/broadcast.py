"""app/admin/broadcast.py

Admin API endpoints for broadcasting announcement messages and photos to customers.
Supports:
  - Text-only broadcasts with HTML formatting.
  - Image attachment via direct file upload OR image URL.
  - Video attachment (MP4) via direct file upload OR public HTTPS URL (mutually exclusive with image).
  - Optional inline action button (e.g. "Shop Now" -> deep link or external URL).
  - Test / preview message delivery directly to the admin's Telegram account.
  - Delivery pacing (~25 msgs/sec) adhering to Telegram rate limits.
  - Complete audit logging of all broadcast operations.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..security import extract_client_ip as _get_client_ip
from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminAuditLog, AdminUser, BroadcastDraft, BroadcastPreset, NewUserWelcomeConfig, Product, User
from ..services.admin_audit import log_admin_audit
from ..services.broadcast_draft_service import BroadcastDraftService
from ..services.welcome_service import WelcomeService
from ..telegram import TelegramApiError, TelegramClient, build_miniapp_or_url_button, get_bot_username

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/broadcast", tags=["Admin Broadcast"])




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
    has_video: bool = False


class BroadcastPreviewResponse(BaseModel):
    success: bool
    preview_sent_to: int
    has_image: bool
    has_video: bool = False
    warning: str | None = None


class BroadcastStatsResponse(BaseModel):
    total_registered_users: int
    recent_broadcasts: list[dict[str, Any]]


class BroadcastButtonDestination(BaseModel):
    id: str
    label_ar: str
    label_en: str
    url: str
    description: str


class BroadcastDestinationsResponse(BaseModel):
    bot_username: str
    miniapp_url: str | None
    support_url: str | None
    destinations: list[BroadcastButtonDestination]


class BroadcastPresetResponse(BaseModel):
    id: int
    event_type: str
    name: str
    template_text: str
    button_text_template: str
    is_enabled: bool
    auto_broadcast: bool = False
    created_at: datetime
    updated_at: datetime


class BroadcastPresetUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    template_text: str | None = None
    button_text_template: str | None = None
    is_enabled: bool | None = None
    auto_broadcast: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def parse_raw_json_string(cls, data: Any) -> Any:
        if isinstance(data, str):
            try:
                parsed = json.loads(data)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return data


class BroadcastDraftResponse(BaseModel):
    id: int
    event_type: str
    product_id: int | None
    product_name: str | None = None
    status: str
    message_text: str
    image_url: str | None
    button_text: str | None
    button_url: str | None
    snapshot_data: dict[str, Any]
    sent_stats: dict[str, Any] | None
    live_parity: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None
    reviewed_by: int | None


class BroadcastDraftUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message_text: str | None = None
    image_url: str | None = None
    button_text: str | None = None
    button_url: str | None = None

    @model_validator(mode="before")
    @classmethod
    def parse_raw_json_string(cls, data: Any) -> Any:
        if isinstance(data, str):
            try:
                parsed = json.loads(data)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return data


class BroadcastDraftsCountResponse(BaseModel):
    pending_count: int


class BroadcastDraftsListResponse(BaseModel):
    items: list[BroadcastDraftResponse]
    total: int
    page: int
    page_size: int


class NewUserWelcomeConfigResponse(BaseModel):
    id: int
    is_enabled: bool
    message_text: str
    image_url: str | None
    button_text: str | None
    button_url: str | None
    created_at: datetime
    updated_at: datetime
    updated_by: str


class NewUserWelcomeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    is_enabled: bool | None = None
    message_text: str | None = None
    image_url: str | None = None
    clear_image: bool = False
    button_text: str | None = None
    button_url: str | None = None
    clear_button: bool = False


class NewUserWelcomeTestResponse(BaseModel):
    success: bool
    test_sent_to: int
    has_image: bool
    warning: str | None = None



# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _build_reply_markup(
    button_text: str | None,
    button_url: str | None,
    settings: Settings | None = None,
) -> dict[str, Any] | None:
    if not (button_text and button_url):
        return None

    clean_text = button_text.strip()
    clean_url = button_url.strip()
    if not clean_text or not clean_url:
        return None

    miniapp_base = settings.get_effective_miniapp_url() if settings is not None else None
    button_obj = build_miniapp_or_url_button(clean_text, clean_url, miniapp_base)
    return {
        "inline_keyboard": [
            [button_obj]
        ]
    }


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


MAX_MEDIA_CAPTION_CHARS = 1024  # Telegram caption limit for photo/video messages
MAX_VIDEO_URL_CHARS = 500
_HTML_TAG_RE = re.compile(r"<[^>]+>")


async def _prepare_video_payload(
    *,
    video: UploadFile | None,
    video_url: str | None,
    has_image: bool,
    message: str,
    settings: Settings,
) -> bytes | str | None:
    """Validate the optional broadcast video and return its payload (bytes or HTTPS URL).

    Server-side enforcement (never trust the UI):
      - video and image are mutually exclusive,
      - file upload XOR URL,
      - MP4 only (content-type/extension and ISO-BMFF ``ftyp`` signature),
      - size bounded by ``broadcast_video_max_bytes`` (read is capped, never unbounded),
      - URL must be public HTTPS (Telegram fetches it itself),
      - caption (message without HTML tags) must fit Telegram's 1024-char limit.
    """
    clean_url = (video_url or "").strip()
    if video is None and not clean_url:
        return None

    if video is not None and clean_url:
        raise HTTPException(status_code=400, detail="Provide either a video file or a video URL, not both.")
    if has_image:
        raise HTTPException(status_code=400, detail="A broadcast can contain a photo or a video, not both.")
    if len(_HTML_TAG_RE.sub("", message)) > MAX_MEDIA_CAPTION_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Message is too long for a video caption (max {MAX_MEDIA_CAPTION_CHARS} characters).",
        )

    if clean_url:
        if not clean_url.lower().startswith("https://") or len(clean_url) > MAX_VIDEO_URL_CHARS:
            raise HTTPException(
                status_code=400,
                detail="Video URL must be a public https:// link to an MP4 file.",
            )
        return clean_url

    max_bytes = settings.broadcast_video_max_bytes
    content = await video.read(max_bytes + 1)  # type: ignore[union-attr]
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Video exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded video file is empty.")
    content_type = (video.content_type or "").lower()  # type: ignore[union-attr]
    filename = (video.filename or "").lower()  # type: ignore[union-attr]
    if not (content_type == "video/mp4" or filename.endswith(".mp4")) or content[4:8] != b"ftyp":
        raise HTTPException(status_code=400, detail="Unsupported video format. Only MP4 videos are allowed.")
    return content


def _extract_video_file_id(result: Any) -> str | None:
    """Return the Telegram file_id from a sendVideo result, if present."""
    if isinstance(result, dict):
        video_obj = result.get("video")
        if isinstance(video_obj, dict):
            file_id = video_obj.get("file_id")
            if isinstance(file_id, str) and file_id:
                return file_id
    return None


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
        .where(AdminAuditLog.action.in_(["ADMIN_BROADCAST", "AUTO_BROADCAST_SENT"]))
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
                "has_video": details.get("has_video", False),
                "message_preview": details.get("message_preview", ""),
            }
        )

    return BroadcastStatsResponse(
        total_registered_users=total_users,
        recent_broadcasts=history,
    )


@router.get("/destinations", response_model=BroadcastDestinationsResponse, summary="Get standard Telegram bot navigation button destinations")
def get_broadcast_button_destinations(
    settings: Settings = Depends(get_settings),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDestinationsResponse:
    bot_username = get_bot_username(settings)
    miniapp_url = settings.get_effective_miniapp_url()
    support_handle = (settings.support_username or "").strip().lstrip("@")
    support_url = f"https://t.me/{support_handle}" if support_handle else ""
    base_tg = f"https://t.me/{bot_username}" if bot_username else "https://t.me"

    destinations = [
        BroadcastButtonDestination(
            id="store",
            label_ar="🛍️ فتح المتجر",
            label_en="🛍️ Open Store",
            url=miniapp_url or f"{base_tg}?start=store",
            description="Opens the main store catalog / Mini App",
        ),
        BroadcastButtonDestination(
            id="orders",
            label_ar="📦 متابعة طلباتي",
            label_en="📦 My Orders",
            url=f"{miniapp_url}/orders" if miniapp_url else f"{base_tg}?start=orders",
            description="Opens customer order history and active orders",
        ),
        BroadcastButtonDestination(
            id="wallet",
            label_ar="💳 شحن المحفظة",
            label_en="💳 Wallet & Top-up",
            url=f"{miniapp_url}/wallet" if miniapp_url else f"{base_tg}?start=wallet",
            description="Opens customer wallet balance and deposit flow",
        ),
        BroadcastButtonDestination(
            id="luck",
            label_ar="🎡 ساحة الحظ",
            label_en="🎡 Luck Arena",
            url=f"{miniapp_url}/luck" if miniapp_url else f"{base_tg}?start=luck",
            description="Opens luck wheel and spin arena",
        ),
        BroadcastButtonDestination(
            id="giveaways",
            label_ar="🎁 السحوبات والجوائز",
            label_en="🎁 Giveaways",
            url=f"{miniapp_url}/giveaways" if miniapp_url else f"{base_tg}?start=giveaways",
            description="Opens active giveaways and prize draws",
        ),
        BroadcastButtonDestination(
            id="offers",
            label_ar="🔥 العروض والتخفيضات",
            label_en="🔥 Special Offers",
            url=f"{miniapp_url}/campaigns" if miniapp_url else f"{base_tg}?start=offers",
            description="Opens active promotional offers and discounts",
        ),
        BroadcastButtonDestination(
            id="redeem",
            label_ar="🎟️ استرداد كود الخصم",
            label_en="🎟️ Redeem Promo Code",
            url=f"{miniapp_url}/account?tab=rewards&action=redeem" if miniapp_url else f"{base_tg}?start=redeem",
            description="Opens coupon and voucher code redemption",
        ),
        BroadcastButtonDestination(
            id="referral",
            label_ar="👥 دعوة الأصدقاء",
            label_en="👥 Invite Friends",
            url=f"{miniapp_url}/account?tab=referral" if miniapp_url else f"{base_tg}?start=referral",
            description="Opens referral link sharing hub",
        ),
        BroadcastButtonDestination(
            id="tickets",
            label_ar="🎫 تذاكر الدعم الفني",
            label_en="🎫 Support Tickets",
            url=f"{miniapp_url}/tickets" if miniapp_url else f"{base_tg}?start=tickets",
            description="Opens support tickets management",
        ),
        BroadcastButtonDestination(
            id="account",
            label_ar="👤 تفاصيل الحساب",
            label_en="👤 Account Profile",
            url=f"{miniapp_url}/account?tab=account" if miniapp_url else f"{base_tg}?start=account",
            description="Opens customer profile and loyalty tier",
        ),
        BroadcastButtonDestination(
            id="support",
            label_ar="💬 الدعم الفني المباشر",
            label_en="💬 Customer Support",
            url=support_url or base_tg,
            description="Direct link to customer support agent",
        ),
    ]
    return BroadcastDestinationsResponse(
        bot_username=bot_username,
        miniapp_url=miniapp_url,
        support_url=support_url,
        destinations=destinations,
    )


@router.post("/preview", response_model=BroadcastPreviewResponse, summary="Send test broadcast to admin Telegram")
async def preview_broadcast(
    request: Request,
    message: str = Form(...),
    image_url: str | None = Form(None),
    image: UploadFile | None = File(None),
    video_url: str | None = Form(None),
    video: UploadFile | None = File(None),
    button_text: str | None = Form(None),
    button_url: str | None = Form(None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> BroadcastPreviewResponse:
    target_tg_id = _get_admin_target_tg_id(admin, settings)
    reply_markup = _build_reply_markup(button_text, button_url, settings=settings)

    tg_client = TelegramClient(settings)
    image_bytes = await image.read() if image else None
    warning: str | None = None
    has_image = bool(image_bytes or image_url)
    video_payload = await _prepare_video_payload(
        video=video,
        video_url=video_url,
        has_image=has_image,
        message=message,
        settings=settings,
    )

    try:
        if video_payload:
            # No text fallback for video: a broken video must be reported, not silently dropped.
            await asyncio.to_thread(
                tg_client.send_video, target_tg_id, video=video_payload, caption=message, reply_markup=reply_markup
            )
        elif image_bytes:
            await asyncio.to_thread(tg_client.send_photo, target_tg_id, photo=image_bytes, caption=message, reply_markup=reply_markup)
        elif image_url:
            try:
                await asyncio.to_thread(tg_client.send_photo, target_tg_id, photo=image_url.strip(), caption=message, reply_markup=reply_markup)
            except Exception as photo_exc:
                err_text = str(photo_exc)
                if "failed to get HTTP URL content" in err_text or "404" in err_text or "not found" in err_text.lower():
                    logger.warning("Broadcast preview photo failed (%s), falling back to text preview", photo_exc)
                    warning = "Attached image could not be loaded (HTTP 404 / unreachable). Sent text-only preview to your Telegram bot. Please check or re-upload the image."
                    has_image = False
                    await asyncio.to_thread(tg_client.send_message, target_tg_id, text=message, reply_markup=reply_markup)
                else:
                    raise
        else:
            await asyncio.to_thread(tg_client.send_message, target_tg_id, text=message, reply_markup=reply_markup)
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
        has_video=bool(video_payload),
        warning=warning,
    )


async def _deliver_broadcast_paced(
    user_ids: list[int],
    message: str,
    photo_payload: bytes | str | None,
    reply_markup: dict | None,
    tg_client: TelegramClient,
    pacing_seconds: float = 0.04,
    db: Session | None = None,
    video_payload: bytes | str | None = None,
) -> tuple[int, int]:
    """Execute broadcast delivery across target recipients without blocking the asyncio event loop.

    Key Invariants:
      1. Offloads blocking synchronous Telegram socket calls to thread pool via asyncio.to_thread.
      2. Uses non-blocking asyncio.sleep for rate-limit pacing (~25 msgs/sec).
      3. Sequential pacing prevents unbounded concurrent task explosions against Telegram API.
      4. Tracks sent_count and fail_count accurately, catching TelegramApiError per recipient.
    """
    sent_count = 0
    fail_count = 0
    photo_fallback_text = False

    for target_id in user_ids:
        try:
            if video_payload:
                await asyncio.to_thread(
                    tg_client.send_video,
                    target_id,
                    video=video_payload,
                    caption=message,
                    reply_markup=reply_markup,
                )
            elif photo_payload and not photo_fallback_text:
                try:
                    await asyncio.to_thread(
                        tg_client.send_photo,
                        target_id,
                        photo=photo_payload,
                        caption=message,
                        reply_markup=reply_markup,
                    )
                except Exception as photo_err:
                    err_str = str(photo_err)
                    if "failed to get HTTP URL content" in err_str or "404" in err_str or "not found" in err_str.lower():
                        logger.warning(
                            "Broadcast photo delivery failed for target %s, falling back to text: %s",
                            target_id,
                            photo_err,
                        )
                        photo_fallback_text = True
                        await asyncio.to_thread(
                            tg_client.send_message,
                            target_id,
                            text=message,
                            reply_markup=reply_markup,
                        )
                    else:
                        raise
            else:
                await asyncio.to_thread(
                    tg_client.send_message,
                    target_id,
                    text=message,
                    reply_markup=reply_markup,
                )
            sent_count += 1
        except TelegramApiError as exc:
            err_str = str(exc).lower()
            if db is not None and ("blocked" in err_str or "deactivated" in err_str):
                try:
                    db.execute(
                        update(User)
                        .where(User.telegram_user_id == target_id)
                        .values(is_bot_blocked=True, blocked_at=datetime.now(UTC))
                    )
                    db.commit()
                except Exception as db_exc:
                    logger.warning("broadcast_update_blocked_user_failed target_id=%s exc=%s", target_id, db_exc)
                    db.rollback()
            logger.warning("broadcast_delivery_failed target_id=%s exc=%s", target_id, exc)
            fail_count += 1
        except Exception as exc:
            logger.error("broadcast_unexpected_error target_id=%s exc=%s", target_id, exc, exc_info=True)
            fail_count += 1

        # Non-blocking rate-limiting pacing (~25 msgs/sec)
        await asyncio.sleep(pacing_seconds)

    return sent_count, fail_count


@router.post("", response_model=BroadcastResponse, summary="Broadcast message/photo to all registered users")
async def send_broadcast(
    request: Request,
    message: str = Form(...),
    image_url: str | None = Form(None),
    image: UploadFile | None = File(None),
    video_url: str | None = Form(None),
    video: UploadFile | None = File(None),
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
    reply_markup = _build_reply_markup(button_text, button_url, settings=settings)
    video_payload = await _prepare_video_payload(
        video=video,
        video_url=video_url,
        has_image=has_image,
        message=message,
        settings=settings,
    )

    tg_client = TelegramClient(settings)
    photo_payload = image_bytes or (image_url.strip() if image_url else None)

    preflight_sent = 0
    if video_payload:
        # Preflight: deliver the video to the admin first. A rejected/unreachable/oversized video
        # aborts before ANY customer is messaged. On success Telegram returns a reusable file_id,
        # so a file is uploaded once instead of once per customer.
        admin_tg_id = _get_admin_target_tg_id(admin, settings)
        try:
            preflight_result = await asyncio.to_thread(
                tg_client.send_video, admin_tg_id, video=video_payload, caption=message, reply_markup=reply_markup
            )
        except Exception as exc:
            logger.error("Broadcast video preflight failed: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=502,
                detail=f"Video could not be delivered, broadcast aborted (no customers were messaged): {exc}",
            )
        file_id = _extract_video_file_id(preflight_result)
        if file_id:
            video_payload = file_id
        if admin_tg_id in user_ids:
            user_ids = [uid for uid in user_ids if uid != admin_tg_id]
            preflight_sent = 1

    sent_count, fail_count = await _deliver_broadcast_paced(
        user_ids=user_ids,
        message=message,
        photo_payload=photo_payload,
        reply_markup=reply_markup,
        tg_client=tg_client,
        db=db,
        video_payload=video_payload,
    )
    sent_count += preflight_sent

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
            "has_video": bool(video_payload),
            "video_type": ("url" if video_url and video_url.strip() else "file") if video_payload else "none",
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
        has_video=bool(video_payload),
    )


# ---------------------------------------------------------------------------
# Presets & Drafts Helpers & Endpoints
# ---------------------------------------------------------------------------


def _enrich_draft(draft: BroadcastDraft, db: Session) -> BroadcastDraftResponse:
    prod_name = None
    live_parity = None
    if draft.product_id:
        prod = db.get(Product, draft.product_id)
        if prod:
            prod_name = prod.display_name
            live_price = str(prod.customer_price)
            draft_price = draft.snapshot_data.get("new_price") or draft.snapshot_data.get("current_price")
            matches = (live_price == str(draft_price))

            svc = BroadcastDraftService(db)
            live_stock = svc._get_product_available_quantity(prod)

            live_parity = {
                "product_found": True,
                "is_active": prod.is_active,
                "store_visible": prod.store_visible,
                "availability": prod.availability,
                "live_price": live_price,
                "draft_price": draft_price,
                "live_stock": live_stock,
                "matches_live": matches and prod.is_active and prod.store_visible,
            }
        else:
            live_parity = {"product_found": False, "matches_live": False}
    elif draft.snapshot_data and draft.snapshot_data.get("product_name"):
        prod_name = draft.snapshot_data["product_name"]

    return BroadcastDraftResponse(
        id=draft.id,
        event_type=draft.event_type,
        product_id=draft.product_id,
        product_name=prod_name,
        status=draft.status,
        message_text=draft.message_text,
        image_url=draft.image_url,
        button_text=draft.button_text,
        button_url=draft.button_url,
        snapshot_data=draft.snapshot_data or {},
        sent_stats=draft.sent_stats,
        live_parity=live_parity,
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        reviewed_at=draft.reviewed_at,
        reviewed_by=draft.reviewed_by,
    )


# ---------------------------------------------------------------------------
# Preset Endpoints
# ---------------------------------------------------------------------------


@router.get("/presets", response_model=list[BroadcastPresetResponse], summary="List all broadcast preset templates")
def get_broadcast_presets(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[BroadcastPresetResponse]:
    svc = BroadcastDraftService(db)
    presets = svc.get_or_create_default_presets()
    return [BroadcastPresetResponse.model_validate(p, from_attributes=True) for p in presets]


@router.put("/presets/{event_type}", response_model=BroadcastPresetResponse, summary="Update a broadcast preset template")
def update_broadcast_preset(
    event_type: str,
    body: BroadcastPresetUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastPresetResponse:
    svc = BroadcastDraftService(db)
    try:
        updated = svc.update_preset(
            event_type=event_type,
            name=body.name,
            template_text=body.template_text,
            button_text_template=body.button_text_template,
            is_enabled=body.is_enabled,
            auto_broadcast=body.auto_broadcast,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="BROADCAST_PRESET_UPDATED",
        resource_type="broadcast_preset",
        resource_id=event_type,
        details={
            "event_type": event_type,
            "is_enabled": updated.is_enabled,
            "auto_broadcast": updated.auto_broadcast,
        },
        ip_address=_get_client_ip(request),
    )
    return BroadcastPresetResponse.model_validate(updated, from_attributes=True)


@router.post("/presets/{event_type}/reset", response_model=BroadcastPresetResponse, summary="Reset preset to default template")
def reset_broadcast_preset(
    event_type: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastPresetResponse:
    svc = BroadcastDraftService(db)
    try:
        reset = svc.reset_preset(event_type)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="BROADCAST_PRESET_RESET",
        resource_type="broadcast_preset",
        resource_id=event_type,
        details={"event_type": event_type},
        ip_address=_get_client_ip(request),
    )
    return BroadcastPresetResponse.model_validate(reset, from_attributes=True)


# ---------------------------------------------------------------------------
# Draft Endpoints
# ---------------------------------------------------------------------------


@router.get("/drafts/count", response_model=BroadcastDraftsCountResponse, summary="Get pending broadcast draft count")
def get_pending_drafts_count(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftsCountResponse:
    count = db.scalar(
        select(func.count(BroadcastDraft.id)).where(BroadcastDraft.status == "PENDING_APPROVAL")
    ) or 0
    return BroadcastDraftsCountResponse(pending_count=count)


@router.get("/drafts", response_model=BroadcastDraftsListResponse, summary="List broadcast drafts")
def list_broadcast_drafts(
    status: str | None = Query(default=None, description="Filter by status, e.g. PENDING_APPROVAL, SENT"),
    event_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftsListResponse:
    query = select(BroadcastDraft)
    if status:
        query = query.where(BroadcastDraft.status == status)
    if event_type:
        query = query.where(BroadcastDraft.event_type == event_type)

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    offset = (page - 1) * page_size
    drafts = list(
        db.scalars(
            query.order_by(BroadcastDraft.created_at.desc()).offset(offset).limit(page_size)
        )
    )

    svc = BroadcastDraftService(db)
    svc.get_or_create_default_presets()

    # Automatically refresh pending drafts generated before stock support was added
    has_refreshed = False
    for d in drafts:
        if d.status == "PENDING_APPROVAL" and d.product_id:
            snap = d.snapshot_data or {}
            if not snap.get("is_manually_edited"):
                if "Available:" not in d.message_text and "{available_stock}" not in d.message_text:
                    try:
                        svc.refresh_draft(d.id)
                        has_refreshed = True
                    except Exception as exc:
                        logger.warning("broadcast_draft_auto_refresh_failed draft_id=%s exc=%s", d.id, exc)
    if has_refreshed:
        db.commit()

    return BroadcastDraftsListResponse(
        items=[_enrich_draft(d, db) for d in drafts],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/drafts/{draft_id}", response_model=BroadcastDraftResponse, summary="Get broadcast draft details")
def get_broadcast_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftResponse:
    draft = db.get(BroadcastDraft, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Broadcast draft not found")
    return _enrich_draft(draft, db)


@router.patch("/drafts/{draft_id}", response_model=BroadcastDraftResponse, summary="Edit broadcast draft copy or buttons")
def update_broadcast_draft(
    draft_id: int,
    body: BroadcastDraftUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftResponse:
    draft = db.get(BroadcastDraft, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Broadcast draft not found")
    if draft.status not in ("PENDING_APPROVAL", "APPROVED"):
        raise HTTPException(status_code=400, detail=f"Cannot edit draft with status {draft.status}")

    if body.message_text is not None:
        draft.message_text = body.message_text
        snap = dict(draft.snapshot_data or {})
        snap["is_manually_edited"] = True
        draft.snapshot_data = snap
    if body.image_url is not None:
        draft.image_url = body.image_url.strip() if body.image_url.strip() else None
    if body.button_text is not None:
        draft.button_text = body.button_text.strip() if body.button_text.strip() else None
    if body.button_url is not None:
        draft.button_url = body.button_url.strip() if body.button_url.strip() else None

    draft.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(draft)

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="BROADCAST_DRAFT_UPDATED",
        resource_type="broadcast_draft",
        resource_id=str(draft.id),
        details={"draft_id": draft.id},
        ip_address=_get_client_ip(request),
    )
    return _enrich_draft(draft, db)


@router.post("/drafts/{draft_id}/refresh", response_model=BroadcastDraftResponse, summary="Re-sync draft against latest product state")
def refresh_broadcast_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftResponse:
    svc = BroadcastDraftService(db)
    try:
        updated = svc.refresh_draft(draft_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return _enrich_draft(updated, db)


@router.post("/drafts/refresh-all", summary="Re-sync all pending drafts against latest product catalog state")
def refresh_all_pending_drafts(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, int]:
    svc = BroadcastDraftService(db)
    pending_drafts = list(
        db.scalars(
            select(BroadcastDraft).where(
                BroadcastDraft.status == "PENDING_APPROVAL",
                BroadcastDraft.product_id.is_not(None),
            )
        )
    )
    count = 0
    for d in pending_drafts:
        try:
            svc.refresh_draft(d.id)
            count += 1
        except Exception as exc:
            logger.warning("Failed to refresh draft %s: %s", d.id, exc)
    return {"refreshed_count": count}


@router.post("/drafts/{draft_id}/preview", response_model=BroadcastPreviewResponse, summary="Send test preview of draft to admin Telegram")
async def preview_broadcast_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> BroadcastPreviewResponse:
    draft = db.get(BroadcastDraft, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Broadcast draft not found")

    target_tg_id = _get_admin_target_tg_id(admin, settings)
    reply_markup = _build_reply_markup(draft.button_text, draft.button_url, settings=settings)
    tg_client = TelegramClient(settings)

    # If draft has no image attached, automatically link it from the product
    image_url_to_send = draft.image_url.strip() if draft.image_url else None
    if not image_url_to_send and draft.product_id:
        product = db.get(Product, draft.product_id)
        if product and product.broadcast_image_url:
            image_url_to_send = product.broadcast_image_url.strip()
            draft.image_url = image_url_to_send
            db.commit()

    warning: str | None = None
    has_image = bool(image_url_to_send)

    try:
        if image_url_to_send:
            try:
                tg_client.send_photo(target_tg_id, photo=image_url_to_send, caption=draft.message_text, reply_markup=reply_markup)
            except Exception as photo_exc:
                err_text = str(photo_exc)
                if "failed to get HTTP URL content" in err_text or "404" in err_text or "not found" in err_text.lower():
                    logger.warning("Draft image delivery failed (%s), falling back to text preview for admin %s", photo_exc, target_tg_id)
                    warning = "Attached image could not be loaded (HTTP 404 / unreachable). Sent text-only preview to your Telegram bot. Please re-upload or update the image."
                    has_image = False
                    tg_client.send_message(target_tg_id, text=draft.message_text, reply_markup=reply_markup)
                else:
                    raise
        else:
            tg_client.send_message(target_tg_id, text=draft.message_text, reply_markup=reply_markup)
    except Exception as exc:
        logger.error("Failed to send draft preview to %s: %s", target_tg_id, exc, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail=f"Telegram API delivery failed: {exc}",
        )

    return BroadcastPreviewResponse(
        success=True,
        preview_sent_to=target_tg_id,
        has_image=has_image,
        warning=warning,
    )


@router.post("/drafts/{draft_id}/approve", response_model=BroadcastResponse, summary="Approve and broadcast draft to all users")
def approve_and_broadcast_draft(
    draft_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> BroadcastResponse:
    svc = BroadcastDraftService(db, settings=settings)
    try:
        result = svc.approve_and_send(draft_id, admin_user=admin, client_ip=_get_client_ip(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return BroadcastResponse(
        success=result["success"],
        total_users=result["total"],
        sent=result["sent"],
        failed=result["failed"],
        has_image=False,
    )


@router.post("/drafts/{draft_id}/dismiss", response_model=BroadcastDraftResponse, summary="Dismiss draft without sending")
def dismiss_broadcast_draft(
    draft_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> BroadcastDraftResponse:
    draft = db.get(BroadcastDraft, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="Broadcast draft not found")
    if draft.status not in ("PENDING_APPROVAL", "APPROVED"):
        raise HTTPException(status_code=400, detail=f"Cannot dismiss draft with status {draft.status}")

    draft.status = "DISMISSED"
    draft.reviewed_at = datetime.now(UTC)
    draft.reviewed_by = admin.id
    draft.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(draft)

    log_admin_audit(
        db,
        admin_user_id=admin.id,
        action="BROADCAST_DRAFT_DISMISSED",
        resource_type="broadcast_draft",
        resource_id=str(draft.id),
        details={"draft_id": draft.id, "event_type": draft.event_type},
        ip_address=_get_client_ip(request),
    )
    return _enrich_draft(draft, db)


# ---------------------------------------------------------------------------
# New User Welcome Endpoints
# ---------------------------------------------------------------------------


@router.get("/welcome", response_model=NewUserWelcomeConfigResponse, summary="Get New User Welcome message configuration")
def get_new_user_welcome_config(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> NewUserWelcomeConfigResponse:
    """Retrieve current New User Welcome configuration (singleton)."""
    svc = WelcomeService(db)
    cfg = svc.get_config()
    return NewUserWelcomeConfigResponse(
        id=cfg.id,
        is_enabled=cfg.is_enabled,
        message_text=cfg.message_text,
        image_url=cfg.image_url,
        button_text=cfg.button_text,
        button_url=cfg.button_url,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
        updated_by=cfg.updated_by,
    )


@router.put("/welcome", response_model=NewUserWelcomeConfigResponse, summary="Update New User Welcome message configuration")
def update_new_user_welcome_config(
    body: NewUserWelcomeUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> NewUserWelcomeConfigResponse:
    """Update welcome toggle, message HTML, image reference, or optional button."""
    svc = WelcomeService(db)
    try:
        cfg = svc.update_config(
            is_enabled=body.is_enabled,
            message_text=body.message_text,
            image_url=body.image_url,
            clear_image=body.clear_image,
            button_text=body.button_text,
            button_url=body.button_url,
            clear_button=body.clear_button,
            admin_user=admin,
            client_ip=_get_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    return NewUserWelcomeConfigResponse(
        id=cfg.id,
        is_enabled=cfg.is_enabled,
        message_text=cfg.message_text,
        image_url=cfg.image_url,
        button_text=cfg.button_text,
        button_url=cfg.button_url,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
        updated_by=cfg.updated_by,
    )


@router.post("/welcome/test", response_model=NewUserWelcomeTestResponse, summary="Send test welcome message to admin Telegram")
def send_new_user_welcome_test(
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> NewUserWelcomeTestResponse:
    """Dispatch exact configured welcome message to Admin Telegram account without affecting customer records."""
    target_tg_id = _get_admin_target_tg_id(admin, settings)
    svc = WelcomeService(db)
    try:
        res = svc.send_test(target_telegram_user_id=target_tg_id, settings=settings)
        return NewUserWelcomeTestResponse(
            success=True,
            test_sent_to=target_tg_id,
            has_image=res.get("has_image", False),
            warning=res.get("warning"),
        )
    except Exception as exc:
        logger.error("welcome_test_delivery_failed: target=%s exc=%s", target_tg_id, exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Failed to deliver test message to Telegram: {exc}")


@router.post("/welcome/reset", response_model=NewUserWelcomeConfigResponse, summary="Reset New User Welcome message to canonical default")
def reset_new_user_welcome_config(
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> NewUserWelcomeConfigResponse:
    """Reset welcome message and image back to canonical defaults."""
    svc = WelcomeService(db)
    cfg = svc.reset_config(admin_user=admin, client_ip=_get_client_ip(request))
    return NewUserWelcomeConfigResponse(
        id=cfg.id,
        is_enabled=cfg.is_enabled,
        message_text=cfg.message_text,
        image_url=cfg.image_url,
        button_text=cfg.button_text,
        button_url=cfg.button_url,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
        updated_by=cfg.updated_by,
    )

